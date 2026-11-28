"""应用主循环:输入线程 → 分发 → 构建一帧 → 布局 → 绘制 → 提交差异。"""

from __future__ import annotations

import queue
import sys
import time

from .input import InputThread, KeyEvent
from .layout import Ctx, Frame, Rect, frame_scope
from .screen import C, Renderer, Screen, Style, Terminal, str_width


class _Signal:
    __slots__ = ("name",)

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return "<%s>" % self.name


REDRAW = _Signal("redraw")
QUIT = _Signal("quit")

_MIN_W = 30
_MIN_H = 8


class App:
    """持有焦点、全局键表、输入队列与终端生命周期。

    ``view`` 是一个无参函数,内部用 ``with Col(...)`` 构建一帧。它每帧都会被
    调用一次,所以不要在里面做重活。
    """

    def __init__(self, view, *, tick: float = 0.1, min_size=(_MIN_W, _MIN_H),
                 on_tick=None):
        self.view = view
        self.queue: queue.Queue = queue.Queue()
        self.tick = tick
        self.min_w, self.min_h = min_size
        self.on_tick = on_tick
        self._last_tick = time.monotonic()
        self.focus_id: str | None = None
        self.term: Terminal | None = None
        self._running = False
        self._dirty = True
        self._frame: Frame | None = None
        self.keymap = {}
        self.bind("tab", lambda ev: self.focus_next(1))
        self.bind("btab", lambda ev: self.focus_next(-1))
        self.bind("ctrl+p", lambda ev: self.focus_next(-1))
        self.bind("ctrl+q", lambda ev: self.stop())
        self.bind("ctrl+c", lambda ev: self.stop())
        self._input: InputThread | None = None

    # -- 对外 -------------------------------------------------------------
    def bind(self, name: str, fn) -> None:
        """绑定全局键(在焦点控件之前处理)。``name`` 形如 'ctrl+q' / 'up' / 'f1'。"""
        self.keymap[name] = fn

    def on_event(self, ev) -> None:
        """自定义事件的默认处理:忽略。子类或赋值可覆盖。"""

    def post(self, event) -> None:
        """从任意线程投递事件,会唤醒主循环。"""
        self.queue.put(event)

    def request_redraw(self) -> None:
        self.queue.put(REDRAW)

    def stop(self) -> None:
        self._running = False
        self.queue.put(QUIT)

    @property
    def focus_order(self) -> list[str]:
        return self._frame.focus_order if self._frame else []

    def focus_next(self, step: int = 1) -> None:
        ids = self.focus_order
        if not ids:
            return
        if self.focus_id not in ids:
            self.focus_id = ids[0]
            return
        idx = ids.index(self.focus_id)
        self.focus_id = ids[(idx + step) % len(ids)]

    # -- 实时推进 ---------------------------------------------------------
    def _tick(self, now: float | None = None) -> bool:
        """到点就调用 ``on_tick(dt)`` 并标记重绘;返回本次是否触发。

        主循环每 ``tick`` 秒调用一次。``dt`` 是距上一次 tick 的真实秒数,
        方便游戏按真实时间推进;第一次触发的 ``dt`` 从 ``App`` 创建(或
        ``run`` 启动)开始算。
        """
        now = time.monotonic() if now is None else now
        dt = now - self._last_tick
        if dt + 1e-9 < self.tick:
            return False
        self._last_tick = now
        if self.on_tick is not None:
            self.on_tick(dt)
            self._dirty = True
        return True

    # -- 主循环 -----------------------------------------------------------
    def run(self) -> None:
        if not sys.stdin.isatty():
            raise RuntimeError(
                "stdin 不是控制台,无法读取按键。请在真实终端里运行,"
                "或用无头渲染(render_once / demo.py --dump)验证界面。"
            )
        term = Terminal()
        self.term = term
        term.setup()
        self._input = InputThread(self.queue)
        self._input.start()
        try:
            w, h = term.size()
            screen = Screen(w, h)
            renderer = Renderer(term.write)
            self._running = True
            self._dirty = True
            self._last_tick = time.monotonic()
            self._draw(screen, renderer)
            self._dirty = False
            while self._running:
                ev = None
                try:
                    ev = self.queue.get(timeout=self.tick)
                except queue.Empty:
                    pass
                if ev is not None:
                    if ev is QUIT:
                        break
                    if isinstance(ev, KeyEvent):
                        self._dispatch_key(ev)
                    else:
                        self.on_event(ev)
                    if not self._running:
                        break
                self._tick()
                size = term.size()
                if size != (screen.w, screen.h):
                    screen = Screen(*size)
                    self._dirty = True
                if ev is not None or self._dirty:
                    self._draw(screen, renderer)
                    self._dirty = False
        except KeyboardInterrupt:
            pass
        finally:
            term.restore()

    # -- 一帧 -------------------------------------------------------------
    def _draw(self, screen: Screen, renderer: Renderer) -> None:
        w, h = screen.w, screen.h
        screen.clear()
        if w < self.min_w or h < self.min_h:
            msg = "窗口太小 %dx%d,至少 %dx%d" % (w, h, self.min_w, self.min_h)
            x = max(0, (w - str_width(msg)) // 2)
            screen.write(x, max(0, h // 2), msg, Style(fg=C.BRIGHT_YELLOW),
                         max_w=w)
            renderer.flush(screen, None)
            return

        frame = Frame(app=self, focus=self.focus_id)
        with frame_scope(frame):
            self.view()
        if frame.focus_order:
            if self.focus_id not in frame.by_id:
                self.focus_id = frame.focus_order[0]
        else:
            self.focus_id = None
        frame.focus = self.focus_id
        frame.root.layout(Rect(0, 0, w, h))
        ctx = Ctx(screen=screen, focus=self.focus_id, app=self)
        frame.root.paint(screen, ctx)
        self._frame = frame
        renderer.flush(screen, ctx.cursor)

    # -- 分发 -------------------------------------------------------------
    def _dispatch_key(self, ev: KeyEvent) -> None:
        self._dirty = True
        handler = self.keymap.get(ev.name)
        if handler is not None:
            handler(ev)
            return
        frame = self._frame
        if frame is not None and self.focus_id:
            el = frame.by_id.get(self.focus_id)
            if el is not None and el.on_key(ev):
                return
        self.on_key_unhandled(ev)

    def on_key_unhandled(self, ev: KeyEvent) -> None:
        """焦点控件也没消费的按键,默认丢弃。"""


# --------------------------------------------------------------------------
# 无头渲染(测试与 --dump 用)
# --------------------------------------------------------------------------


def render_once(view, width: int, height: int, focus: str | None = None,
                app=None) -> tuple[Screen, Frame]:
    screen = Screen(width, height)
    screen.clear()
    frame = Frame(app=app, focus=focus)
    with frame_scope(frame):
        view()
    frame.focus = focus
    frame.root.layout(Rect(0, 0, width, height))
    ctx = Ctx(screen=screen, focus=focus, app=app)
    frame.root.paint(screen, ctx)
    return screen, frame
