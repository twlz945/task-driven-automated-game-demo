"""多行可编辑区域:光标移动、插入删除、垂直/水平自动滚动。

刻意不做选区、撤销、软换行 —— 那些属于"编辑器",不属于"框架"。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .layout import Ctx, Element, current_frame
from .screen import DIM, PLAIN, Screen, Style, cw


@dataclass
class EditorState:
    lines: list[str] = field(default_factory=lambda: [""])
    cx: int = 0                 # 光标在本行的字符下标
    cy: int = 0                 # 光标所在行
    sx: int = 0                 # 水平滚动(显示列)
    sy: int = 0                 # 垂直滚动(行)
    pref: int | None = None     # 上下移动时记住的目标显示列
    view_w: int = 0
    view_h: int = 0

    # -- 文本 -------------------------------------------------------------
    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @text.setter
    def text(self, value: str) -> None:
        self.lines = value.split("\n") or [""]
        self.cx = 0
        self.cy = 0
        self.sx = 0
        self.sy = 0
        self.pref = None

    def line(self) -> str:
        return self.lines[self.cy]

    def _clamp_all(self) -> None:
        if not self.lines:
            self.lines = [""]
        self.cy = max(0, min(self.cy, len(self.lines) - 1))
        self.cx = max(0, min(self.cx, len(self.lines[self.cy])))

    # -- 显示列 <-> 字符下标 ----------------------------------------------
    def disp_col(self) -> int:
        return sum(cw(c) for c in self.lines[self.cy][: self.cx])

    @staticmethod
    def idx_at(line: str, target: int) -> int:
        """把显示列换算成字符下标(落在宽字符中间时取该字符之后)。"""
        col = 0
        for i, c in enumerate(line):
            w = cw(c)
            if col + w > target:
                return i
            col += w
        return len(line)

    # -- 编辑 -------------------------------------------------------------
    def insert(self, s: str) -> None:
        if not s:
            return
        if "\n" in s:
            for i, part in enumerate(s.split("\n")):
                if i:
                    self.newline()
                if part:
                    self.insert(part)
            return
        line = self.lines[self.cy]
        self.lines[self.cy] = line[: self.cx] + s + line[self.cx:]
        self.cx += len(s)
        self.pref = None

    def newline(self) -> None:
        line = self.lines[self.cy]
        head, tail = line[: self.cx], line[self.cx:]
        self.lines[self.cy] = head
        self.lines.insert(self.cy + 1, tail)
        self.cy += 1
        self.cx = 0
        self.pref = None

    def backspace(self) -> None:
        if self.cx > 0:
            line = self.lines[self.cy]
            self.lines[self.cy] = line[: self.cx - 1] + line[self.cx:]
            self.cx -= 1
        elif self.cy > 0:
            prev = self.lines[self.cy - 1]
            cur = self.lines[self.cy]
            self.cx = len(prev)
            self.lines[self.cy - 1] = prev + cur
            del self.lines[self.cy]
            self.cy -= 1
        self.pref = None

    def delete(self) -> None:
        line = self.lines[self.cy]
        if self.cx < len(line):
            self.lines[self.cy] = line[: self.cx] + line[self.cx + 1:]
        elif self.cy + 1 < len(self.lines):
            self.lines[self.cy] = line + self.lines[self.cy + 1]
            del self.lines[self.cy + 1]
        self.pref = None

    # -- 移动 -------------------------------------------------------------
    def left(self) -> None:
        if self.cx > 0:
            self.cx -= 1
        elif self.cy > 0:
            self.cy -= 1
            self.cx = len(self.lines[self.cy])
        self.pref = None

    def right(self) -> None:
        if self.cx < len(self.lines[self.cy]):
            self.cx += 1
        elif self.cy + 1 < len(self.lines):
            self.cy += 1
            self.cx = 0
        self.pref = None

    def vertical(self, dy: int) -> None:
        col = self.pref if self.pref is not None else self.disp_col()
        ny = max(0, min(len(self.lines) - 1, self.cy + dy))
        if ny == self.cy:
            return
        self.cy = ny
        self.cx = self.idx_at(self.lines[ny], col)
        self.pref = col

    def home(self) -> None:
        self.cx = 0
        self.pref = None

    def end(self) -> None:
        self.cx = len(self.lines[self.cy])
        self.pref = None

    def page(self, direction: int) -> None:
        self.vertical(direction * max(1, self.view_h - 1))

    # -- 可见性 -----------------------------------------------------------
    def ensure_visible(self) -> None:
        n = len(self.lines)
        if self.view_h > 0:
            if self.cy < self.sy:
                self.sy = self.cy
            elif self.cy >= self.sy + self.view_h:
                self.sy = self.cy - self.view_h + 1
            self.sy = max(0, min(self.sy, max(0, n - self.view_h)))
        if self.view_w > 0:
            col = self.disp_col()
            if col < self.sx:
                self.sx = col
            elif col >= self.sx + self.view_w:
                self.sx = col - self.view_w + 1
            self.sx = max(0, self.sx)

    # -- 按键 -------------------------------------------------------------
    def handle(self, ev) -> bool:
        name = ev.name
        if ev.code == "char":
            if ev.ctrl:
                return False
            self.insert(ev.ch)
            return True
        if name == "enter":
            self.newline()
            return True
        if name == "backspace":
            self.backspace()
            return True
        if name == "delete":
            self.delete()
            return True
        if name == "left":
            self.left()
            return True
        if name == "right":
            self.right()
            return True
        if name == "up":
            self.vertical(-1)
            return True
        if name == "down":
            self.vertical(1)
            return True
        if name == "pgup":
            self.page(-1)
            return True
        if name == "pgdn":
            self.page(1)
            return True
        if name == "home":
            self.home()
            return True
        if name == "end":
            self.end()
            return True
        return False


class Editor(Element):
    """可编辑区域。获得焦点时才显示硬件光标。"""

    def __init__(
        self,
        state: EditorState,
        *,
        size=None,
        style: Style = PLAIN,
        focus_id: str | None = None,
        placeholder: str = "",
    ):
        super().__init__(size, focus_id)
        self.state = state
        self.style = style
        self.placeholder = placeholder

    def paint(self, screen: Screen, ctx: Ctx) -> None:
        rect = self.rect
        st = self.state
        if rect.empty:
            return
        st.view_w = rect.w
        st.view_h = rect.h
        st._clamp_all()
        st.ensure_visible()

        if not st.text.strip() and self.placeholder:
            screen.write(rect.x, rect.y, self.placeholder, DIM, max_w=rect.w)

        for i in range(rect.h):
            idx = st.sy + i
            if idx >= len(st.lines):
                break
            screen.write_clip(rect.x, rect.y + i, st.lines[idx], self.style,
                              skip=st.sx, max_w=rect.w)

        if self.focus_id is not None and self.focus_id == ctx.focus:
            col = st.disp_col()
            x = rect.x + col - st.sx
            y = rect.y + st.cy - st.sy
            ctx.cursor = (min(max(rect.x, x), rect.right - 1), y)

    def on_key(self, ev) -> bool:
        return self.state.handle(ev)


def editor(state: EditorState, **kw) -> Editor:
    el = Editor(state, **kw)
    current_frame().add(el)
    return el
