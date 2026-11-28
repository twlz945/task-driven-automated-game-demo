"""字符网格、宽字符模型、逐格 diff 渲染、Windows 控制台封装。

本模块只用标准库:ctypes / os / sys / shutil / unicodedata / functools。

设计要点:
- 网格坐标以"显示列"为单位,一个东亚宽字符占两个格子:左格存字符本身,
  右格存空串 ``""`` 表示"延伸格"。任何写入都不会把宽字符拆成两半。
- 渲染时与上一帧逐格比对,只把变化的格子拼成 ANSI 序列,因此局部滚动
  和光标移动只会产生很少的字节。
"""

from __future__ import annotations

import atexit
import ctypes
import os
import shutil
import sys
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

# --------------------------------------------------------------------------
# 颜色
# --------------------------------------------------------------------------


class C:
    """16 色常量。``DEFAULT`` 表示不改变终端默认色。"""

    DEFAULT = -1
    BLACK = 0
    RED = 1
    GREEN = 2
    YELLOW = 3
    BLUE = 4
    MAGENTA = 5
    CYAN = 6
    WHITE = 7
    BRIGHT_BLACK = 8
    BRIGHT_RED = 9
    BRIGHT_GREEN = 10
    BRIGHT_YELLOW = 11
    BRIGHT_BLUE = 12
    BRIGHT_MAGENTA = 13
    BRIGHT_CYAN = 14
    BRIGHT_WHITE = 15

    NAMES = {
        -1: "default", 0: "black", 1: "red", 2: "green", 3: "yellow",
        4: "blue", 5: "magenta", 6: "cyan", 7: "white",
        8: "bright_black", 9: "bright_red", 10: "bright_green",
        11: "bright_yellow", 12: "bright_blue", 13: "bright_magenta",
        14: "bright_cyan", 15: "bright_white",
    }


def _sgr(style: "Style") -> str:
    parts = ["0"]
    if style.bold:
        parts.append("1")
    if style.dim:
        parts.append("2")
    if style.underline:
        parts.append("4")
    if style.reverse:
        parts.append("7")
    fg = style.fg
    if fg >= 0:
        parts.append(str(30 + fg) if fg < 8 else str(90 + fg - 8))
    bg = style.bg
    if bg >= 0:
        parts.append(str(40 + bg) if bg < 8 else str(100 + bg - 8))
    return "\x1b[" + ";".join(parts) + "m"


@dataclass(frozen=True, slots=True)
class Style:
    """一个格子可用的全部样式(16 色 + 四个属性)。"""

    fg: int = C.DEFAULT
    bg: int = C.DEFAULT
    bold: bool = False
    dim: bool = False
    underline: bool = False
    reverse: bool = False

    def sgr(self) -> str:
        return _sgr_cache(self)

    def replace(self, **kw) -> "Style":
        data = {
            "fg": self.fg, "bg": self.bg, "bold": self.bold,
            "dim": self.dim, "underline": self.underline, "reverse": self.reverse,
        }
        data.update(kw)
        return Style(**data)


@lru_cache(maxsize=2048)
def _sgr_cache(style: Style) -> str:
    return _sgr(style)


PLAIN = Style()
DIM = Style(dim=True)
BOLD = Style(bold=True)


# --------------------------------------------------------------------------
# 宽度
# --------------------------------------------------------------------------

_ZERO_WIDTH = (
    set(range(0x200B, 0x2010))      # 零宽空格/连接符等
    | {0x200C, 0x200D, 0x2060, 0xFEFF}
    | set(range(0xFE00, 0xFE10))    # 变体选择符
)


@lru_cache(maxsize=8192)
def cw(ch: str) -> int:
    """单个字符(可以是组合序列)的显示宽度:0 / 1 / 2。"""
    if not ch:
        return 0
    c = ch[0]
    o = ord(c)
    if o in _ZERO_WIDTH:
        return 0
    if o < 32 or 0x7F <= o < 0xA0:
        return 0
    if unicodedata.combining(c):
        return 0
    if unicodedata.east_asian_width(c) in ("W", "F"):
        return 2
    return 1


def str_width(s: str) -> int:
    total = 0
    for c in s:
        total += cw(c)
    return total


def clip(s: str, max_cells: int, ellipsis: bool = False) -> str:
    """把字符串裁到最多 ``max_cells`` 显示列。"""
    if max_cells <= 0:
        return ""
    if str_width(s) <= max_cells:
        return s
    limit = max_cells - 1 if ellipsis else max_cells
    out: list[str] = []
    w = 0
    for c in s:
        cwid = cw(c)
        if w + cwid > limit:
            break
        out.append(c)
        w += cwid
    if ellipsis:
        out.append("…")
    return "".join(out)


# --------------------------------------------------------------------------
# 网格
# --------------------------------------------------------------------------


class Screen:
    """一个 w×h 的格子缓冲。格子是 ``(字符, 样式)`` 二元组,``""`` 表示延伸格。"""

    __slots__ = ("w", "h", "cells")

    def __init__(self, w: int, h: int):
        self.w = max(0, w)
        self.h = max(0, h)
        self.cells = [[(" ", PLAIN)] * self.w for _ in range(self.h)]

    def clear(self, style: Style = PLAIN) -> None:
        blank = (" ", style)
        self.cells = [[blank] * self.w for _ in range(self.h)]

    # -- 单格写入 ---------------------------------------------------------
    def put(self, x: int, y: int, ch: str, style: Style = PLAIN) -> None:
        if not (0 <= y < self.h and 0 <= x < self.w) or ch == "":
            return
        width = cw(ch)
        row = self.cells[y]

        if width == 0:                      # 组合字符:贴到左边那格
            bx = x - 1
            if bx > 0 and row[bx][0] == "":  # 跳过宽字符的延伸格
                bx -= 1
            if bx >= 0:
                row[bx] = (row[bx][0] + ch, row[bx][1])
            return

        if width == 2 and x + 1 >= self.w:  # 右边界放不下宽字符
            self._erase(row, x)
            row[x] = (" ", style)
            return

        self._erase(row, x)
        row[x] = (ch, style)
        if width == 2:
            row[x + 1] = ("", style)

    def _erase(self, row: list, x: int) -> None:
        """在写入 (x, y) 前,清掉被覆盖的宽字符的残留半格。"""
        cur = row[x][0]
        if cur == "":                        # 覆盖的是别人的右半
            if x > 0:
                row[x - 1] = (" ", row[x - 1][1])
        elif cw(cur) == 2:                   # 覆盖的是宽字符的左半
            if x + 1 < self.w:
                row[x + 1] = (" ", row[x + 1][1])

    # -- 批量写入 ---------------------------------------------------------
    def write(self, x: int, y: int, s: str, style: Style = PLAIN,
              max_w: int | None = None) -> int:
        """从 (x, y) 写一行,返回结束列。``\n`` 会截断。"""
        if not (0 <= y < self.h):
            return x
        limit = self.w if max_w is None else min(self.w, x + max_w)
        for ch in s:
            if ch == "\n":
                break
            width = cw(ch)
            if width == 0:
                if x <= limit:
                    self.put(x, y, ch, style)
                continue
            if x + width > limit:
                break
            self.put(x, y, ch, style)
            x += width
        return x

    def write_clip(self, x: int, y: int, s: str, style: Style = PLAIN,
                   skip: int = 0, max_w: int | None = None) -> int:
        """水平方向先丢弃 ``skip`` 列再写,用于编辑器的水平滚动。"""
        if not (0 <= y < self.h):
            return x
        limit = self.w if max_w is None else min(self.w, x + max_w)
        start = x
        col = 0
        for ch in s:
            width = cw(ch)
            if width == 0:
                if x > start:
                    self.put(x, y, ch, style)
                continue
            if col + width <= skip:
                col += width
                continue
            if col < skip:               # 宽字符被滚动缝切开,丢弃
                col += width
                continue
            if x + width > limit:
                break
            self.put(x, y, ch, style)
            x += width
            col += width
        return x

    def write_parts(self, x: int, y: int, parts, style: Style = PLAIN,
                    max_w: int | None = None) -> int:
        """写一行由 ``(文本, 样式)`` 组成的片段,返回结束列。

        与 :meth:`write` 一样,遇到行尾或 ``max_w`` 就停止;宽字符不会被拆开。
        空片段列表是合法的(只返回起点)。
        """
        end = self.w if max_w is None else min(self.w, x + max_w)
        for part in parts:
            if isinstance(part, str):
                text, st = part, style
            else:
                text, st = part
            if not text or x >= end:
                continue
            x = self.write(x, y, text, st, max_w=end - x)
        return x

    def fill(self, rect: "RectLike", ch: str = " ", style: Style = PLAIN) -> None:
        x0 = max(0, rect.x)
        y0 = max(0, rect.y)
        x1 = min(self.w, rect.x + rect.w)
        y1 = min(self.h, rect.y + rect.h)
        if x1 <= x0 or y1 <= y0:
            return
        wide = cw(ch) == 2
        for y in range(y0, y1):
            row = self.cells[y]
            if not wide:
                for x in range(x0, x1):
                    self.put(x, y, ch, style)
            else:
                x = x0
                while x < x1:
                    if x + 2 <= x1:
                        self.put(x, y, ch, style)
                        x += 2
                    else:
                        self.put(x, y, " ", style)
                        x += 1


class RectLike:
    """仅用于类型标注的占位,真正的 Rect 在 layout 模块。"""

    x: int
    y: int
    w: int
    h: int


def screen_to_text(screen: Screen) -> str:
    """把网格摊平成文本,给测试与 --dump 用。"""
    lines = []
    for row in screen.cells:
        lines.append("".join(ch for ch, _ in row if ch != ""))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 渲染器
# --------------------------------------------------------------------------


class Renderer:
    """持有上一帧,逐格差异输出 ANSI。"""

    def __init__(self, write):
        self._write = write          # callable(bytes) -> None
        self._prev: list[list[tuple[str, Style]]] | None = None
        self._w = 0
        self._h = 0
        self._cursor_on = False

    def invalidate(self) -> None:
        self._prev = None

    def flush(self, screen: Screen, cursor: tuple[int, int] | None = None) -> None:
        w, h = screen.w, screen.h
        if (w, h) != (self._w, self._h):
            self._w, self._h = w, h
            self._prev = None
        prev = self._prev
        parts: list[str] = []
        cur_style: Style | None = None
        cx = cy = -99

        for y in range(h):
            row = screen.cells[y]
            if prev is not None and row == prev[y]:
                continue
            prow = prev[y] if prev is not None else None
            x = 0
            while x < w:
                cell = row[x]
                if prow is not None and cell == prow[x]:
                    x += 1
                    continue
                ch, style = cell
                if ch == "":                 # 延伸格,由左边宽字符覆盖
                    x += 1
                    continue
                if x != cx or y != cy:
                    parts.append("\x1b[%d;%dH" % (y + 1, x + 1))
                if style != cur_style:
                    parts.append(style.sgr())
                    cur_style = style
                parts.append(ch)
                width = cw(ch)
                cx, cy = x + width, y
                x += width

        if cur_style is not None:
            parts.append("\x1b[0m")

        if cursor is not None:
            px, py = cursor
            if 0 <= px < w and 0 <= py < h:
                parts.append("\x1b[%d;%dH" % (py + 1, px + 1))
                if not self._cursor_on:
                    parts.append("\x1b[?25h")
                    self._cursor_on = True
            else:
                cursor = None
        if cursor is None and self._cursor_on:
            parts.append("\x1b[?25l")
            self._cursor_on = False

        self._prev = [row[:] for row in screen.cells]
        if parts:
            self._write("".join(parts).encode("utf-8"))


# --------------------------------------------------------------------------
# Windows 控制台
# --------------------------------------------------------------------------


class _COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", ctypes.c_short), ("Top", ctypes.c_short),
        ("Right", ctypes.c_short), ("Bottom", ctypes.c_short),
    ]


class _CSBI(ctypes.Structure):
    _fields_ = [
        ("dwSize", _COORD),
        ("dwCursorPosition", _COORD),
        ("wAttributes", ctypes.c_ushort),
        ("srWindow", _SMALL_RECT),
        ("dwMaximumWindowSize", _COORD),
    ]


STD_OUTPUT_HANDLE = -11
ENABLE_PROCESSED_OUTPUT = 0x0001
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


class Terminal:
    """交替屏、隐藏光标、UTF-8 代码页、窗口尺寸查询。"""

    def __init__(self):
        self.out = sys.stdout.buffer if hasattr(sys.stdout, "buffer") else None
        self._k32 = None
        self._handle = None
        self._saved_mode = None
        self._active = False
        if os.name == "nt":
            self._k32 = ctypes.windll.kernel32
            self._handle = self._k32.GetStdHandle(STD_OUTPUT_HANDLE)

    def setup(self) -> None:
        if self._k32 is not None:
            try:
                self._k32.SetConsoleOutputCP(65001)
                self._k32.SetConsoleCP(65001)
            except Exception:
                pass
            mode = ctypes.c_uint32(0)
            if self._k32.GetConsoleMode(self._handle, ctypes.byref(mode)):
                self._saved_mode = mode.value
                self._k32.SetConsoleMode(
                    self._handle,
                    mode.value | ENABLE_PROCESSED_OUTPUT
                    | ENABLE_VIRTUAL_TERMINAL_PROCESSING,
                )
        self._active = True
        atexit.register(self.restore)   # 兜底:异常退出也把终端还原
        self.write("\x1b[?1049h\x1b[?7l\x1b[?25l\x1b[2J\x1b[H")

    def restore(self) -> None:
        if not self._active:
            return
        self.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
        if self._k32 is not None and self._saved_mode is not None:
            try:
                self._k32.SetConsoleMode(self._handle, self._saved_mode)
            except Exception:
                pass
        self._active = False

    def write(self, data) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        try:
            if self.out is not None:
                self.out.write(data)
                self.out.flush()
            else:
                sys.stdout.write(data.decode("utf-8", "replace"))
        except (ValueError, OSError):
            pass

    def size(self) -> tuple[int, int]:
        if self._k32 is not None:
            info = _CSBI()
            if self._k32.GetConsoleScreenBufferInfo(self._handle, ctypes.byref(info)):
                w = info.srWindow.Right - info.srWindow.Left + 1
                h = info.srWindow.Bottom - info.srWindow.Top + 1
                if w > 0 and h > 0:
                    return w, h
        try:
            ts = shutil.get_terminal_size((80, 24))
            return max(1, ts.columns), max(1, ts.lines)
        except Exception:
            return 80, 24
