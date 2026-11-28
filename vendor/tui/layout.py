"""弹性盒布局、边框/内边距、元素树与每帧构建上下文。

调用方每帧用 ``with Col(...) / with Row(...)`` 堆出一棵树,框架随后三趟走:
build(构建) → layout(切矩形) → paint(画格子)。
"""

from __future__ import annotations

from dataclasses import dataclass

from .screen import PLAIN, Screen, Style, str_width

# --------------------------------------------------------------------------
# 矩形与尺寸声明
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Rect:
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def empty(self) -> bool:
        return self.w <= 0 or self.h <= 0

    def inset(self, left: int = 0, top: int = 0, right: int = 0, bottom: int = 0) -> "Rect":
        return Rect(self.x + left, self.y + top,
                    max(0, self.w - left - right),
                    max(0, self.h - top - bottom))

    def clip(self, other: "Rect") -> "Rect":
        x0 = max(self.x, other.x)
        y0 = max(self.y, other.y)
        x1 = min(self.right, other.right)
        y1 = min(self.bottom, other.bottom)
        return Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom


@dataclass(frozen=True, slots=True)
class Fixed:
    """固定占 n 行/列。"""

    n: int


@dataclass(frozen=True, slots=True)
class Flex:
    """按权重瓜分剩余空间。"""

    weight: int = 1


class _Fill(Flex):
    """占满剩余空间。既可直接用 ``Fill``,也可写成 ``Fill()``。"""

    def __call__(self) -> Flex:
        return _Fill()


Fill = _Fill()


def allocate(total: int, specs: list, gap: int = 0) -> list[int]:
    """把 ``total`` 个格子按声明分配给若干子项。

    规则:
    - ``Fixed(n)`` 先拿 n;
    - ``Flex(w)`` 瓜分剩下的,按权重取整(最大余数法,保证总量精确);
    - 空间不足时按声明顺序截断,后面的子项拿 0。
    """
    n = len(specs)
    if n == 0:
        return []
    avail = max(0, total - gap * (n - 1))
    desired = [0] * n
    fixed_sum = 0
    flex: list[tuple[int, int]] = []

    for i, spec in enumerate(specs):
        if isinstance(spec, Fixed):
            desired[i] = max(0, spec.n)
            fixed_sum += desired[i]
        else:
            weight = getattr(spec, "weight", 1) or 1
            flex.append((i, int(weight)))

    rest = max(0, avail - fixed_sum)
    if flex and rest:
        weight_sum = sum(w for _, w in flex)
        remainders: list[tuple[float, int]] = []
        used = 0
        for i, weight in flex:
            exact = rest * weight / weight_sum
            base = int(exact)
            desired[i] = base
            used += base
            remainders.append((exact - base, i))
        leftover = rest - used
        remainders.sort(key=lambda t: (-t[0], t[1]))
        for k in range(int(leftover)):
            desired[remainders[k][1]] += 1

    out: list[int] = []
    left = avail
    for d in desired:
        take = min(d, left)
        out.append(take)
        left -= take
    return out


# --------------------------------------------------------------------------
# 边框
# --------------------------------------------------------------------------


class BorderStyle:
    __slots__ = ("tl", "tr", "bl", "br", "h", "v")

    def __init__(self, tl: str, tr: str, bl: str, br: str, h: str, v: str):
        self.tl, self.tr, self.bl, self.br = tl, tr, bl, br
        self.h, self.v = h, v


SINGLE = BorderStyle("┌", "┐", "└", "┘", "─", "│")
DOUBLE = BorderStyle("╔", "╗", "╚", "╝", "═", "║")
ROUND = BorderStyle("╭", "╮", "╰", "╯", "─", "│")
BLOCK = BorderStyle("▛", "▜", "▙", "▟", "▀", "▌")
ASCII = BorderStyle("+", "+", "+", "+", "-", "|")


def draw_border(screen: Screen, rect: Rect, border: BorderStyle, style: Style) -> None:
    if rect.w <= 0 or rect.h <= 0:
        return
    x0, y0 = rect.x, rect.y
    x1, y1 = rect.right - 1, rect.bottom - 1
    if rect.w == 1:
        for y in range(y0, rect.bottom):
            screen.put(x0, y, border.v, style)
        return
    if rect.h == 1:
        for x in range(x0, rect.right):
            screen.put(x, y0, border.h, style)
        return
    screen.put(x0, y0, border.tl, style)
    screen.put(x1, y0, border.tr, style)
    screen.put(x0, y1, border.bl, style)
    screen.put(x1, y1, border.br, style)
    for x in range(x0 + 1, x1):
        screen.put(x, y0, border.h, style)
        screen.put(x, y1, border.h, style)
    for y in range(y0 + 1, y1):
        screen.put(x0, y, border.v, style)
        screen.put(x1, y, border.v, style)


# --------------------------------------------------------------------------
# 绘制上下文
# --------------------------------------------------------------------------


@dataclass
class Ctx:
    screen: Screen
    focus: str | None = None
    app: object | None = None
    cursor: tuple[int, int] | None = None


# --------------------------------------------------------------------------
# 元素
# --------------------------------------------------------------------------


class Element:
    size = Fill

    def __init__(self, size=None, focus_id: str | None = None):
        self.size = Fill if size is None else size
        self.focus_id = focus_id
        self.rect = Rect()

    def layout(self, rect: Rect) -> None:
        self.rect = rect

    def paint(self, screen: Screen, ctx: Ctx) -> None:  # pragma: no cover - 基类
        pass

    def on_key(self, ev) -> bool:
        return False


def _padding_tuple(padding) -> tuple[int, int, int, int]:
    """``int`` / ``(垂直, 水平)`` / ``(上, 右, 下, 左)``。"""
    if isinstance(padding, int):
        return padding, padding, padding, padding
    seq = tuple(padding)
    if len(seq) == 2:
        v, h = seq
        return h, v, h, v
    if len(seq) == 4:
        return seq[0], seq[1], seq[2], seq[3]
    raise ValueError("padding 必须是 int / 2 元组(垂直,水平) / 4 元组(上右下左)")


class Container(Element):
    """可嵌套容器:方向、边框、内边距、间距、背景。"""

    def __init__(
        self,
        direction: str = "col",
        *,
        size=None,
        border: BorderStyle | None = None,
        padding=0,
        gap: int = 0,
        border_style: Style = PLAIN,
        focus_border_style: Style | None = None,
        bg: Style | None = None,
        focus_id: str | None = None,
    ):
        super().__init__(size, focus_id)
        if direction not in ("col", "row"):
            raise ValueError("direction 只能是 'col' 或 'row'")
        self.direction = direction
        self.border = border
        self.padding = _padding_tuple(padding)
        self.gap = gap
        self.border_style = border_style
        self.focus_border_style = focus_border_style
        self.bg = bg
        self.children: list[Element] = []

    # -- with 语句 ---------------------------------------------------------
    def __enter__(self) -> "Container":
        frame = current_frame()
        frame.add(self)
        frame.stack.append(self)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        frame = current_frame()
        if frame.stack[-1] is not self:
            raise RuntimeError("容器栈不匹配:with 嵌套被破坏")
        frame.stack.pop()
        return False

    # -- 布局 --------------------------------------------------------------
    def content_rect(self) -> Rect:
        b = 1 if self.border is not None else 0
        pl, pt, pr, pb = self.padding
        return self.rect.inset(b + pl, b + pt, b + pr, b + pb)

    def layout(self, rect: Rect) -> None:
        self.rect = rect
        content = self.content_rect()
        if not self.children:
            return
        specs = [child.size for child in self.children]
        if self.direction == "col":
            sizes = allocate(content.h, specs, self.gap)
            pos = content.y
            for child, size in zip(self.children, sizes):
                child.layout(Rect(content.x, pos, content.w, size))
                pos += size + self.gap
        else:
            sizes = allocate(content.w, specs, self.gap)
            pos = content.x
            for child, size in zip(self.children, sizes):
                child.layout(Rect(pos, content.y, size, content.h))
                pos += size + self.gap

    # -- 绘制 --------------------------------------------------------------
    def paint(self, screen: Screen, ctx: Ctx) -> None:
        if self.bg is not None and not self.rect.empty:
            screen.fill(self.rect, " ", self.bg)
        if self.border is not None:
            focused = self.focus_id is not None and self.focus_id == ctx.focus
            style = self.border_style
            if focused and self.focus_border_style is not None:
                style = self.focus_border_style
            draw_border(screen, self.rect, self.border, style)
        for child in self.children:
            if not child.rect.empty:
                child.paint(screen, ctx)


class Text(Element):
    """静态文本,支持 ``\n`` 或多行列表,可左/中/右对齐。"""

    def __init__(
        self,
        text,
        *,
        size=None,
        style: Style = PLAIN,
        align: str = "left",
        focus_id: str | None = None,
    ):
        super().__init__(size, focus_id)
        self.text = text
        self.style = style
        self.align = align

    def lines(self) -> list[str]:
        if isinstance(self.text, str):
            return self.text.split("\n")
        return list(self.text)

    def paint(self, screen: Screen, ctx: Ctx) -> None:
        rect = self.rect
        if rect.empty:
            return
        lines = self.lines()[: rect.h]
        for i, line in enumerate(lines):
            if i >= rect.h:
                break
            width = str_width(line)
            if self.align == "right":
                x = rect.x + max(0, rect.w - width)
            elif self.align == "center":
                x = rect.x + max(0, (rect.w - width) // 2)
            else:
                x = rect.x
            screen.write(x, rect.y + i, line, self.style, max_w=rect.right - x)


def Divider(*, size=None, style: Style = PLAIN) -> Text:
    """一条占满宽度的横线(立即加入当前容器)。"""
    el = Text("─", size=size or Fixed(1), style=style)
    current_frame().add(el)
    return el


divider = Divider


# --------------------------------------------------------------------------
# 每帧构建上下文
# --------------------------------------------------------------------------

_current: "Frame | None" = None


class Frame:
    """一帧的构建状态。栈里是还没闭合的容器。"""

    def __init__(self, app=None, focus: str | None = None):
        self.root = Container("col", size=Fill)
        self.stack: list[Container] = [self.root]
        self.focus_order: list[str] = []
        self.by_id: dict[str, Element] = {}
        self.app = app
        self.focus = focus

    def add(self, el: Element) -> Element:
        self.stack[-1].children.append(el)
        fid = getattr(el, "focus_id", None)
        if fid:
            if fid in self.by_id:
                raise ValueError("重复的 focus_id: %r" % fid)
            self.by_id[fid] = el
            self.focus_order.append(fid)
        return el

    def focused(self, el: Element) -> bool:
        return el.focus_id is not None and el.focus_id == self.focus


def current_frame() -> Frame:
    if _current is None:
        raise RuntimeError("当前不在构建一帧的过程中,不能在 with 语句之外创建控件")
    return _current


class frame_scope:
    """把某个 Frame 设为"当前帧"。框架内部使用。"""

    def __init__(self, frame: Frame):
        self.frame = frame

    def __enter__(self) -> Frame:
        global _current
        self.prev = _current
        _current = self.frame
        return self.frame

    def __exit__(self, *exc) -> bool:
        global _current
        _current = self.prev
        return False


def Col(**kw) -> Container:
    return Container("col", **kw)


def Row(**kw) -> Container:
    return Container("row", **kw)


# --------------------------------------------------------------------------
# 便捷叶子控件(立即加入当前容器)
# --------------------------------------------------------------------------


def text(s, **kw) -> Text:
    el = Text(s, **kw)
    current_frame().add(el)
    return el


def divider(**kw) -> Text:
    el = Divider(**kw)
    current_frame().add(el)
    return el
