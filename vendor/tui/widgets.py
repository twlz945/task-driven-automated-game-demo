"""滚动文本:线程安全的行缓冲 + 带滚动条与贴底跟随的 ScrollView。"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from .layout import Ctx, Element, Rect, current_frame
from .screen import DIM, PLAIN, C, Screen, Style


class LineBuffer:
    """增长的多行文本,带环形上限;可从任意线程 append。

    读操作(``snapshot``/``__getitem__``)与写操作共用一把锁,所以后台线程
    持续追加时主线程渲染不会看到撕裂的列表。
    """

    __slots__ = ("_lines", "_lock", "_version", "max_lines")

    def __init__(self, max_lines: int = 10000, lines=None):
        self.max_lines = max(1, int(max_lines))
        self._lines: list[str] = list(lines or [])
        self._lock = threading.Lock()
        self._version = 0
        self._trim()

    def _trim(self) -> None:
        extra = len(self._lines) - self.max_lines
        if extra > 0:
            del self._lines[:extra]

    # -- 写 ---------------------------------------------------------------
    def append(self, line: str) -> None:
        with self._lock:
            self._lines.append(str(line).replace("\r", "").replace("\n", " "))
            self._trim()
            self._version += 1

    def extend(self, lines) -> None:
        new = [str(x).replace("\r", "").replace("\n", " ") for x in lines]
        if not new:
            return
        with self._lock:
            self._lines.extend(new)
            self._trim()
            self._version += 1

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
            self._version += 1

    # -- 读 ---------------------------------------------------------------
    def __len__(self) -> int:
        with self._lock:
            return len(self._lines)

    def __getitem__(self, i: int) -> str:
        with self._lock:
            return self._lines[i]

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def snapshot(self, start: int, stop: int) -> list[str]:
        with self._lock:
            return self._lines[max(0, start):max(0, stop)]

    def last(self, n: int) -> list[str]:
        with self._lock:
            return self._lines[-n:] if n > 0 else []


@dataclass
class ScrollState:
    """滚动位置。``follow=True`` 表示"内容增长时贴底"。"""

    offset: int = 0
    follow: bool = True
    version: int = -1
    view_h: int = 0


class ScrollView(Element):
    """只读的滚动文本区。

    键位(获得焦点时):↑/↓ 一行,PgUp/PgDn 一屏,Home/End 首尾。
    右侧滚动条只在内容超过视口时出现,出现时正文让出一列。
    """

    def __init__(
        self,
        lines: LineBuffer,
        state: ScrollState,
        *,
        size=None,
        style: Style = PLAIN,
        bar_style: Style = Style(fg=C.BRIGHT_BLACK),
        thumb_style: Style = Style(fg=C.BRIGHT_CYAN),
        focus_id: str | None = None,
        empty_text: str = "(空)",
    ):
        super().__init__(size, focus_id)
        self.lines = lines
        self.state = state
        self.style = style
        self.bar_style = bar_style
        self.thumb_style = thumb_style
        self.empty_text = empty_text

    # -- 内部 -------------------------------------------------------------
    @staticmethod
    def _max_offset(n: int, h: int) -> int:
        return max(0, n - max(1, h))

    def _clamp(self, n: int, h: int) -> None:
        self.state.offset = max(0, min(self.state.offset,
                                       self._max_offset(n, h)))

    def sync(self) -> int:
        """对齐内容变化与视口,返回总行数。"""
        n = len(self.lines)
        h = max(1, self.state.view_h)
        if self.state.version != self.lines.version:
            self.state.version = self.lines.version
            if self.state.follow:
                self.state.offset = self._max_offset(n, h)
        self._clamp(n, h)
        return n

    # -- 绘制 -------------------------------------------------------------
    def paint(self, screen: Screen, ctx: Ctx) -> None:
        rect = self.rect
        if rect.empty:
            return
        self.state.view_h = rect.h
        n = self.sync()
        h, w = rect.h, rect.w
        has_bar = n > h and w >= 3
        text_w = w - 2 if has_bar else w
        offset = self.state.offset

        if n == 0:
            screen.write(rect.x, rect.y, self.empty_text, PLAIN,
                         max_w=text_w)
        else:
            rows = self.lines.snapshot(offset, offset + h)
            for i, line in enumerate(rows):
                screen.write(rect.x, rect.y + i, line, self.style,
                             max_w=text_w)

        if has_bar:
            self._paint_bar(screen, rect, n)

    def _paint_bar(self, screen: Screen, rect: Rect, n: int) -> None:
        h = rect.h
        x = rect.right - 1
        for i in range(h):
            screen.put(x, rect.y + i, "│", self.bar_style)
        thumb = max(1, round(h * h / n))
        span = h - thumb
        max_offset = max(1, n - h)
        pos = 0 if span <= 0 else round(
            self.state.offset * span / max_offset)
        for i in range(thumb):
            y = rect.y + pos + i
            if rect.y <= y < rect.bottom:
                screen.put(x, y, "┃", self.thumb_style)

    # -- 按键 -------------------------------------------------------------
    def on_key(self, ev) -> bool:
        name = ev.name
        n = len(self.lines)
        h = max(1, self.state.view_h)
        step = max(1, h - 1)
        if name == "up":
            self.state.offset -= 1
            self.state.follow = False
        elif name == "down":
            self.state.offset += 1
            if self.state.offset >= self._max_offset(n, h):
                self.state.follow = True
        elif name == "pgup":
            self.state.offset -= step
            self.state.follow = False
        elif name == "pgdn":
            self.state.offset += step
            if self.state.offset >= self._max_offset(n, h):
                self.state.follow = True
        elif name == "home":
            self.state.offset = 0
            self.state.follow = False
        elif name == "end":
            self.state.offset = self._max_offset(n, h)
            self.state.follow = True
        else:
            return False
        self._clamp(n, h)
        return True


@dataclass
class ListState:
    """可选择列表的位置:``index`` 是选中项,``offset`` 是视口首行。"""

    index: int = 0
    offset: int = 0
    view_h: int = 0

    def clamp(self, n: int, h: int | None = None) -> None:
        n = max(0, n)
        h = max(1, self.view_h if h is None else h)
        self.index = 0 if n == 0 else max(0, min(self.index, n - 1))
        self.offset = max(0, min(self.offset, max(0, n - h)))

    def follow(self, n: int, h: int | None = None) -> None:
        """调整 offset,让当前选择留在视口里,再整体夹紧。"""
        h = max(1, self.view_h if h is None else h)
        if self.index < self.offset:
            self.offset = self.index
        elif self.index >= self.offset + h:
            self.offset = self.index - h + 1
        self.clamp(n, h)

    def move(self, delta: int, n: int, h: int | None = None) -> None:
        if n <= 0:
            self.index = 0
            self.offset = 0
            return
        self.index = max(0, min(self.index + delta, n - 1))
        self.follow(n, h)


class ListBox(Element):
    """可选择的一列文本,支持方向键/翻页/Home/End/回车。

    ``items`` 的每一项是 ``str`` 或 ``(str, Style)``;选中行整行反色(默认)
    或使用 ``selected_style``。只能在获得焦点时按键,行为与 ScrollView 一致。
    """

    def __init__(
        self,
        items,
        state: ListState,
        *,
        size=None,
        style: Style = PLAIN,
        selected_style: Style = Style(reverse=True),
        focus_id: str | None = None,
        empty_text: str = "(空)",
        on_enter=None,
    ):
        super().__init__(size, focus_id)
        self.items = list(items)
        self.state = state
        self.style = style
        self.selected_style = selected_style
        self.empty_text = empty_text
        self.on_enter = on_enter

    # -- 数据 -------------------------------------------------------------
    @property
    def selected(self):
        if not self.items:
            return None
        self.state.clamp(len(self.items))
        return self.items[self.state.index]

    @staticmethod
    def _render(item, default):
        if isinstance(item, str):
            return item, default
        text, st = item
        return text, (st or default)

    # -- 绘制 -------------------------------------------------------------
    def paint(self, screen: Screen, ctx: Ctx) -> None:
        rect = self.rect
        if rect.empty:
            return
        n = len(self.items)
        self.state.view_h = rect.h
        self.state.clamp(n, rect.h)
        if n == 0:
            screen.write(rect.x, rect.y, self.empty_text, DIM, max_w=rect.w)
            return
        for i in range(rect.h):
            idx = self.state.offset + i
            if idx >= n:
                break
            text, st = self._render(self.items[idx], self.style)
            y = rect.y + i
            if idx == self.state.index:
                screen.fill(Rect(rect.x, y, rect.w, 1), " ", self.selected_style)
                screen.write(rect.x, y, text, self.selected_style,
                             max_w=rect.w)
            else:
                screen.write(rect.x, y, text, st or self.style, max_w=rect.w)

    # -- 按键 -------------------------------------------------------------
    def on_key(self, ev) -> bool:
        n = len(self.items)
        if n == 0:
            return False
        h = max(1, self.state.view_h)
        name = ev.name
        if name == "up":
            self.state.move(-1, n, h)
        elif name == "down":
            self.state.move(1, n, h)
        elif name == "pgup":
            self.state.move(-max(1, h - 1), n, h)
        elif name == "pgdn":
            self.state.move(max(1, h - 1), n, h)
        elif name == "home":
            self.state.index = 0
            self.state.follow(n, h)
        elif name == "end":
            self.state.index = n - 1
            self.state.follow(n, h)
        elif name == "enter":
            if self.on_enter is None:
                return False
            self.state.clamp(n, h)
            self.on_enter(self.state.index, self.items[self.state.index])
            return True
        else:
            return False
        return True


def listbox(items, state: ListState, **kw) -> ListBox:
    el = ListBox(items, state, **kw)
    current_frame().add(el)
    return el


# --------------------------------------------------------------------------
# 进度条
# --------------------------------------------------------------------------

_EIGHTHS = "▏▎▍▌▋▊▉█"


def bar_cells(ratio: float, width: int, fill: str = "█",
              track: str = "░") -> str:
    """按比例生成 ``width`` 列的进度条文本(0 列返回空串)。"""
    width = max(0, int(width))
    if width == 0:
        return ""
    r = max(0.0, min(1.0, float(ratio)))
    filled = int(round(r * width))
    return fill * filled + track * (width - filled)


class Bar(Element):
    """单行进度条。每帧重建即可,不需要额外状态。"""

    def __init__(
        self,
        ratio: float = 0.0,
        *,
        size=None,
        style: Style = Style(fg=C.BRIGHT_GREEN),
        track_style: Style = Style(fg=C.BRIGHT_BLACK),
        fill: str = "█",
        track: str = "░",
    ):
        super().__init__(size)
        self.ratio = ratio
        self.style = style
        self.track_style = track_style
        self.fill = fill
        self.track = track

    def paint(self, screen: Screen, ctx: Ctx) -> None:
        rect = self.rect
        if rect.empty:
            return
        r = max(0.0, min(1.0, float(self.ratio)))
        filled = int(round(r * rect.w))
        if filled:
            screen.write(rect.x, rect.y, self.fill * filled, self.style,
                         max_w=filled)
        if filled < rect.w:
            screen.write(rect.x + filled, rect.y, self.track * (rect.w - filled),
                         self.track_style, max_w=rect.w - filled)


def bar(ratio: float, **kw) -> Bar:
    el = Bar(ratio, **kw)
    current_frame().add(el)
    return el


def scroll(lines: LineBuffer, state: ScrollState, **kw) -> ScrollView:
    el = ScrollView(lines, state, **kw)
    current_frame().add(el)
    return el
