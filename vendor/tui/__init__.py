"""tui —— 纯标准库的 Windows 终端 UI 框架(立即模式)。

最小用法::

    import tui

    def view():
        with tui.Col(padding=1):
            tui.text("你好,tui", style=tui.Style(bold=True))

    tui.App(view).run()
"""

from .app import QUIT, REDRAW, App, render_once
from .editor import Editor, EditorState, editor
from .input import InputThread, KeyEvent
from .layout import (
    ASCII,
    BLOCK,
    DOUBLE,
    ROUND,
    SINGLE,
    BorderStyle,
    Col,
    Container,
    Ctx,
    Divider,
    Element,
    Fixed,
    Fill,
    Flex,
    Frame,
    Rect,
    Row,
    Text,
    allocate,
    current_frame,
    divider,
    draw_border,
    frame_scope,
    text,
)
from .screen import (
    BOLD,
    C,
    DIM,
    PLAIN,
    Renderer,
    Screen,
    Style,
    Terminal,
    clip,
    cw,
    screen_to_text,
    str_width,
)
from .widgets import (
    Bar,
    LineBuffer,
    ListBox,
    ListState,
    ScrollState,
    ScrollView,
    bar,
    bar_cells,
    listbox,
    scroll,
)

__version__ = "0.2.0"

__all__ = [
    "App", "render_once", "REDRAW", "QUIT",
    "Col", "Row", "Container", "Text", "Element", "Rect",
    "Fixed", "Flex", "Fill", "allocate", "Frame", "Ctx", "frame_scope",
    "current_frame", "text", "divider", "Divider",
    "BorderStyle", "SINGLE", "DOUBLE", "ROUND", "BLOCK", "ASCII", "draw_border",
    "Screen", "Renderer", "Terminal", "Style", "C", "PLAIN", "DIM", "BOLD",
    "cw", "str_width", "clip", "screen_to_text",
    "KeyEvent", "InputThread",
    "LineBuffer", "ScrollState", "ScrollView", "scroll",
    "ListState", "ListBox", "listbox", "Bar", "bar", "bar_cells",
    "Editor", "EditorState", "editor",
]
