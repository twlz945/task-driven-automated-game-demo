"""终端界面:面板、弹窗、键位与实时循环。

界面本身是 tui 的立即模式视图:每帧重建一棵很小的元素树,真正的状态
(选择、滚动、日志)放在 UI 对象里。所有绘制都经过 tui 的 Screen,
因此中英文混排、宽字符裁剪和逐格 diff 都由库负责。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import tui

from . import data
from .sim import Game, Machine, SaveError, Task, load_save, write_save

# --------------------------------------------------------------------------
# 样式
# --------------------------------------------------------------------------

HEADER = tui.Style(fg=tui.C.BRIGHT_WHITE, bg=tui.C.BLUE, bold=True)
PAUSED = tui.Style(fg=tui.C.BRIGHT_WHITE, bg=tui.C.RED, bold=True)
FOOTER = tui.Style(fg=tui.C.BRIGHT_WHITE, bg=tui.C.BRIGHT_BLACK)
TITLE = tui.Style(fg=tui.C.BRIGHT_CYAN, bold=True)
BORDER = tui.Style(fg=tui.C.BRIGHT_BLACK)
FOCUS_BORDER = tui.Style(fg=tui.C.BRIGHT_CYAN, bold=True)
DIM = tui.Style(fg=tui.C.BRIGHT_BLACK)
GOOD = tui.Style(fg=tui.C.BRIGHT_GREEN)
WARN = tui.Style(fg=tui.C.BRIGHT_YELLOW)
BAD = tui.Style(fg=tui.C.BRIGHT_RED)
ACCENT = tui.Style(fg=tui.C.BRIGHT_CYAN)
VALUE = tui.Style(fg=tui.C.BRIGHT_WHITE)
SEL = tui.Style(fg=tui.C.BRIGHT_WHITE, bg=tui.C.BLUE)
MODAL_BG = tui.Style(bg=tui.C.BLACK)
MODAL_BORDER = tui.Style(fg=tui.C.BRIGHT_YELLOW, bold=True)

STATUS_STYLE = {
    "执行": GOOD,
    "采集": ACCENT,
    "排队": DIM,
    "缺料": WARN,
    "缺电": BAD,
    "物流拥堵": tui.Style(fg=tui.C.BRIGHT_MAGENTA),
    "等待机器": DIM,
    "等待材料": WARN,
}


def status_style(status: str):
    return STATUS_STYLE.get(status, WARN)


def on_sel(style: tui.Style) -> tui.Style:
    """选中行:保留原前景色,补上选中背景。"""
    return style.replace(bg=tui.C.BLUE)


def sel_parts(parts):
    return [(text, on_sel(style)) for text, style in parts]


def pad(text: str, cells: int) -> str:
    width = tui.str_width(text)
    return text + " " * max(0, cells - width)


def wrap_text(text: str, width: int) -> list[str]:
    if width <= 0:
        return [""]
    out: list[str] = []
    line = ""
    used = 0
    for ch in text:
        w = tui.cw(ch)
        if used + w > width and line:
            out.append(line)
            line, used = "", 0
        line += ch
        used += w
    out.append(line)
    return out


# --------------------------------------------------------------------------
# 弹窗数据
# --------------------------------------------------------------------------

@dataclass
class MenuItem:
    text: str
    detail: str = ""
    style: tui.Style | None = None
    action: str = ""
    enabled: bool = True


@dataclass
class Modal:
    kind: str                       # menu / text
    title: str
    items: list[MenuItem] = field(default_factory=list)
    lines: list[tuple[str, tui.Style]] = field(default_factory=list)
    hint: str = ""
    state: tui.ListState = field(default_factory=tui.ListState)
    scroll: int = 0
    page: int = 0

    def current(self) -> MenuItem | None:
        if not self.items:
            return None
        self.state.clamp(len(self.items))
        return self.items[self.state.index]


# --------------------------------------------------------------------------
# 面板基类
# --------------------------------------------------------------------------

class Panel(tui.Element):
    def __init__(self, ui: "UI", *, size=None, focus_id=None, title=""):
        super().__init__(size, focus_id)
        self.ui = ui
        self.title = title

    def paint(self, screen, ctx):
        rect = self.rect
        if rect.empty:
            return
        focused = ctx.focus == self.focus_id
        style = FOCUS_BORDER if focused else BORDER
        tui.draw_border(screen, rect, tui.ROUND, style)
        if self.title:
            label = " %s " % self.title
            screen.write_parts(rect.x + 2, rect.y, [(label, TITLE)],
                               max_w=max(0, rect.w - 4))
        inner = tui.Rect(rect.x + 2, rect.y + 1,
                         max(0, rect.w - 3), max(0, rect.h - 2))
        if inner.w > 0 and inner.h > 0:
            self.paint_body(screen, inner, focused)

    def paint_body(self, screen, inner, focused):
        raise NotImplementedError

    def on_key(self, ev) -> bool:
        return False


class HeaderBar(tui.Element):
    def __init__(self, ui: "UI", *, size=None):
        super().__init__(size)
        self.ui = ui

    def paint(self, screen, ctx):
        rect = self.rect
        if rect.empty:
            return
        g = self.ui.g
        screen.fill(rect, " ", HEADER)
        paused = self.ui.is_paused()
        era = data.TECH_ERA.get(g.techs[-1], "?") if g.techs else "?"
        parts = [
            (" 格雷风工厂 ", HEADER),
            (" %s " % g.clock_text(), HEADER),
            (" 暂停 " if paused else " 运行 ", PAUSED if paused else HEADER),
            (" %s时代 " % era, HEADER),
            (" 电 %.0f/%.0fkW " % (g.power_used, g.power_capacity), HEADER),
            (" 水%d 汽%d " % (int(g.water), int(g.steam)), HEADER),
            (" 物%.1f/%.0f 流%.1f/%.0f " % (g.item_rate, g.item_cap,
                                           g.fluid_rate, g.fluid_cap), HEADER),
            (" 槽 %d/%d " % (self.ui.slots_used(), g.slots), HEADER),
        ]
        screen.write_parts(rect.x, rect.y, parts, max_w=rect.w)


class FooterBar(tui.Element):
    def __init__(self, ui: "UI", *, size=None):
        super().__init__(size)
        self.ui = ui

    def paint(self, screen, ctx):
        rect = self.rect
        if rect.empty:
            return
        screen.fill(rect, " ", FOOTER)
        hints = self.ui.footer_hint()
        screen.write_parts(rect.x, rect.y, hints, max_w=rect.w)


class WarehousePanel(Panel):
    def __init__(self, ui, **kw):
        super().__init__(ui, focus_id="warehouse", title="仓库", **kw)

    def _rows(self):
        g = self.ui.g
        rows = []
        for cat, label in (("raw", "原料"), ("material", "材料"),
                           ("tool", "工具")):
            items = [data.ITEMS[i] for i in data.ITEM_ORDER
                     if data.ITEMS[i].cat == cat
                     and g.warehouse.get(i, 0) > 0]
            if not items:
                continue
            rows.append(("HEAD", label))
            for it in items:
                rows.append(("ITEM", it.name, g.warehouse[it.id]))
        if not rows:
            rows = [("EMPTY", "仓库空空如也")]
        return rows

    def paint_body(self, screen, inner, focused):
        rows = self._rows()
        st = self.ui.wh_state
        st.view_h = inner.h
        st.offset = max(0, min(st.offset, max(0, len(rows) - inner.h)))
        for i in range(inner.h):
            idx = st.offset + i
            if idx >= len(rows):
                break
            y = inner.y + i
            row = rows[idx]
            if row[0] == "HEAD":
                screen.write(inner.x, y, row[1], TITLE)
            elif row[0] == "EMPTY":
                screen.write(inner.x, y, row[1], DIM)
                if inner.w > 8:
                    screen.write(inner.x, y + 1, "F3 派采集任务", DIM,
                                 max_w=inner.w)
            else:
                name, qty = row[1], row[2]
                text = pad(name, max(1, inner.w - 6))
                screen.write_parts(inner.x, y, [
                    (text, VALUE),
                    ("%4d" % qty, GOOD if qty > 0 else DIM),
                ], max_w=inner.w)
        if len(rows) > inner.h:
            self._scrollbar(screen, inner, len(rows), st.offset)

    def _scrollbar(self, screen, inner, n, offset):
        x = inner.right - 1
        if x >= screen.w:
            return
        thumb = max(1, round(inner.h * inner.h / n))
        span = inner.h - thumb
        pos = 0 if span <= 0 else round(offset * span / max(1, n - inner.h))
        for i in range(inner.h):
            screen.put(x, inner.y + i, "│", DIM)
        for i in range(thumb):
            screen.put(x, inner.y + pos + i, "┃", ACCENT)

    def on_key(self, ev) -> bool:
        st = self.ui.wh_state
        n = len(self._rows())
        h = max(1, st.view_h)
        if ev.name == "up":
            st.offset = max(0, st.offset - 1)
        elif ev.name == "down":
            st.offset = min(max(0, n - h), st.offset + 1)
        elif ev.name == "pgup":
            st.offset = max(0, st.offset - max(1, h - 1))
        elif ev.name == "pgdn":
            st.offset = min(max(0, n - h), st.offset + max(1, h - 1))
        elif ev.name == "home":
            st.offset = 0
        elif ev.name == "end":
            st.offset = max(0, n - h)
        else:
            return False
        return True


class GoalPanel(Panel):
    def __init__(self, ui, **kw):
        super().__init__(ui, focus_id=None, title="目标", **kw)

    def paint_body(self, screen, inner, focused):
        g = self.ui.g
        total = len(data.OBJECTIVES)
        done = len(g.objectives_done)
        screen.write(inner.x, inner.y,
                     "完成 %d/%d" % (done, total), ACCENT)
        y = inner.y + 1
        for obj in g.next_objectives(4):
            if y >= inner.bottom:
                break
            mark = "[x] " if obj.id in g.objectives_done else "[ ] "
            style = GOOD if obj.id in g.objectives_done else VALUE
            screen.write_parts(inner.x, y, [(mark, style),
                                            (obj.text, style)],
                               max_w=inner.w)
            y += 1
        if y < inner.bottom - 1:
            nxt = g.next_objectives(1)
            if nxt:
                screen.write(inner.x, y + 1, "→ " + nxt[0].hint, DIM,
                             max_w=inner.w)


class TaskPanel(Panel):
    def __init__(self, ui, **kw):
        super().__init__(ui, focus_id="tasks", title="任务队列", **kw)

    def paint_body(self, screen, inner, focused):
        g = self.ui.g
        tasks = g.tasks
        st = self.ui.task_state
        st.view_h = inner.h - 1
        st.clamp(len(tasks), max(1, inner.h - 1))
        screen.write_parts(inner.x, inner.y, [
            ("并行 %d/%d" % (g.slots_used(), g.slots), ACCENT),
            ("  调度器把任务分给代理", DIM),
        ], max_w=inner.w)
        y = inner.y + 1
        if not tasks:
            screen.write(inner.x, y, "暂无任务。F3 派任务。", DIM,
                         max_w=inner.w)
            screen.write(inner.x, y + 1, "玩家只下任务,不搬货。", DIM,
                         max_w=inner.w)
            return
        h = max(1, inner.h - 1)
        for i in range(h):
            idx = st.offset + i
            if idx >= len(tasks):
                break
            t = tasks[idx]
            selected = idx == st.index and focused
            yy = y + i
            if selected:
                screen.fill(tui.Rect(inner.x - 1, yy, inner.w + 1, 1), " ",
                            SEL)
            ratio, prog = g.task_progress(t)
            prefix = "▶ " if idx == st.index else "  "
            title = tui.clip(t.title + " ×%d" % t.total, 16)
            bar = tui.bar_cells(ratio, 8)
            status = t.status
            parts = [
                (prefix, ACCENT),
                (pad(title, 16), VALUE),
                (" ", VALUE),
                (bar, GOOD),
                (" " + pad(prog, 7), DIM),
                (status, status_style(status)),
            ]
            if t.repeat:
                parts.append((" 循环", ACCENT))
            active = sum(1 for m in g.machines
                         if m.job is not None and m.job.task_id == t.id)
            if active > 1:
                parts.append((" 组×%d" % active, ACCENT))
            if selected:
                parts = sel_parts(parts)
            screen.write_parts(inner.x, yy, parts, max_w=inner.w)

    def on_key(self, ev) -> bool:
        tasks = self.ui.g.tasks
        st = self.ui.task_state
        h = max(1, st.view_h)
        name = ev.name
        if name == "up":
            st.move(-1, len(tasks), h)
        elif name == "down":
            st.move(1, len(tasks), h)
        elif name == "pgup":
            st.move(-max(1, h - 1), len(tasks), h)
        elif name == "pgdn":
            st.move(max(1, h - 1), len(tasks), h)
        elif name == "home":
            st.index = 0
            st.follow(len(tasks), h)
        elif name == "end":
            st.index = len(tasks) - 1
            st.follow(len(tasks), h)
        elif name in ("delete", "d", "D"):
            if tasks:
                st.clamp(len(tasks), h)
                self.ui.g.cancel_task(tasks[st.index].id)
                st.clamp(len(self.ui.g.tasks), h)
        else:
            return False
        return True


class MachinePanel(Panel):
    def __init__(self, ui, **kw):
        super().__init__(ui, focus_id="machines", title="机器", **kw)

    def paint_body(self, screen, inner, focused):
        g = self.ui.g
        machines = g.machines
        st = self.ui.machine_state
        st.view_h = inner.h - 2
        st.clamp(len(machines), max(1, inner.h - 2))
        if not machines:
            screen.write(inner.x, inner.y, "还没有机器。", DIM)
            screen.write(inner.x, inner.y + 1, "F2 建造工作台开始。", DIM)
            return
        h = max(1, inner.h - 2)
        for i in range(h):
            idx = st.offset + i
            if idx >= len(machines):
                break
            m = machines[idx]
            y = inner.y + i
            selected = idx == st.index and focused
            if selected:
                screen.fill(tui.Rect(inner.x - 1, y, inner.w + 1, 1), " ",
                            SEL)
            self._paint_machine(screen, inner, y, m, idx, selected)
        # 选中机器详情
        st.clamp(len(machines), h)
        m = machines[st.index]
        detail = self.ui.machine_detail(m)
        y = inner.bottom - 1
        if y > inner.y:
            screen.write_parts(inner.x, y, [(detail[0], DIM)], max_w=inner.w)
        if len(detail) > 1 and y - 1 > inner.y:
            screen.write_parts(inner.x, y - 1, [(detail[1], DIM)],
                               max_w=inner.w)
        if len(machines) > h:
            self._scrollbar(screen, inner, len(machines), st.offset, h)

    def _paint_machine(self, screen, inner, y, m: Machine, idx, selected=False):
        mode = {"off": "", "passive": "被动", "active": "主动"}.get(m.mode, "")
        parts = [("▶ " if idx == self.ui.machine_state.index else "  ", ACCENT),
                 ("%2d " % (idx + 1), DIM),
                 (pad(tui.clip(m.name, 10), 10) + " ", VALUE)]
        if m.job is not None:
            job = m.job
            r = data.RECIPES[job.recipe_id]
            if job.waiting:
                parts.append(("物流拥堵", WARN))
            elif m.blocked == "缺电":
                parts.append(("缺电", BAD))
            else:
                pct = int(job.progress() * 100)
                parts.append(("%s %d%%" % (r.name, pct), GOOD))
        else:
            text = m.blocked or "待机"
            parts.append((text, status_style(text) if m.blocked else DIM))
        if mode:
            parts.append((" " + mode, ACCENT))
        if m.type.power:
            parts.append((" %.0fkW" % m.type.power, DIM))
        if selected:
            parts = sel_parts(parts)
        screen.write_parts(inner.x, y, parts, max_w=inner.w)

    def _scrollbar(self, screen, inner, n, offset, h):
        x = inner.right - 1
        if x >= screen.w:
            return
        thumb = max(1, round(h * h / n))
        span = h - thumb
        pos = 0 if span <= 0 else round(offset * span / max(1, n - h))
        for i in range(h):
            screen.put(x, inner.y + i, "│", DIM)
        for i in range(thumb):
            screen.put(x, inner.y + pos + i, "┃", ACCENT)

    def on_key(self, ev) -> bool:
        machines = self.ui.g.machines
        st = self.ui.machine_state
        h = max(1, st.view_h)
        name = ev.name
        if name == "up":
            st.move(-1, len(machines), h)
        elif name == "down":
            st.move(1, len(machines), h)
        elif name == "pgup":
            st.move(-max(1, h - 1), len(machines), h)
        elif name == "pgdn":
            st.move(max(1, h - 1), len(machines), h)
        elif name == "home":
            st.index = 0
            st.follow(len(machines), h)
        elif name == "end":
            st.index = len(machines) - 1
            st.follow(len(machines), h)
        elif name == "enter":
            self.ui.open_agent(self.ui.selected_machine())
        else:
            return False
        return True


class LogPanel(Panel):
    def __init__(self, ui, **kw):
        super().__init__(ui, focus_id="log", title="日志", **kw)

    def paint_body(self, screen, inner, focused):
        n = len(self.ui.log)
        st = self.ui.log_state
        st.view_h = inner.h
        if st.follow:
            st.offset = max(0, n - inner.h)
        st.offset = max(0, min(st.offset, max(0, n - inner.h)))
        if n == 0:
            screen.write(inner.x, inner.y, "(暂无日志)", DIM)
            return
        rows = self.ui.log.snapshot(st.offset, st.offset + inner.h)
        has_bar = n > inner.h and inner.w > 3
        width = inner.w - 2 if has_bar else inner.w
        for i, line in enumerate(rows):
            screen.write(inner.x, inner.y + i, line, DIM, max_w=width)
        if has_bar:
            thumb = max(1, round(inner.h * inner.h / n))
            span = inner.h - thumb
            pos = 0 if span <= 0 else round(
                st.offset * span / max(1, n - inner.h))
            for i in range(inner.h):
                screen.put(inner.right - 1, inner.y + i, "│", BORDER)
            for i in range(thumb):
                screen.put(inner.right - 1, inner.y + pos + i, "┃", ACCENT)

    def on_key(self, ev) -> bool:
        n = len(self.ui.log)
        st = self.ui.log_state
        h = max(1, st.view_h)
        name = ev.name
        if name == "up":
            st.offset -= 1
            st.follow = False
        elif name == "down":
            st.offset += 1
            if st.offset >= max(0, n - h):
                st.follow = True
        elif name == "pgup":
            st.offset -= max(1, h - 1)
            st.follow = False
        elif name == "pgdn":
            st.offset += max(1, h - 1)
            if st.offset >= max(0, n - h):
                st.follow = True
        elif name == "home":
            st.offset = 0
            st.follow = False
        elif name == "end":
            st.follow = True
        else:
            return False
        st.offset = max(0, min(st.offset, max(0, n - h)))
        return True


# --------------------------------------------------------------------------
# 弹窗层
# --------------------------------------------------------------------------

class ModalLayer(tui.Element):
    def __init__(self, ui: "UI", *, size=None):
        super().__init__(size, "modal")
        self.ui = ui

    def paint(self, screen, ctx):
        m = self.ui.modal
        if m is None:
            return
        w, h = screen.w, screen.h
        mw = min(74, max(30, w - 6))
        mh = min(24, max(10, h - 4))
        mx = max(0, (w - mw) // 2)
        my = max(0, (h - mh) // 2)
        rect = tui.Rect(mx, my, mw, mh)
        screen.fill(rect, " ", MODAL_BG)
        tui.draw_border(screen, rect, tui.DOUBLE, MODAL_BORDER)
        screen.write_parts(mx + 2, my, [(" %s " % m.title, MODAL_BORDER)],
                           max_w=mw - 4)
        screen.write(mx + 1, my + 1, "─" * max(0, mw - 2), BORDER,
                     max_w=mw - 2)
        inner = tui.Rect(mx + 2, my + 2, max(0, mw - 4), max(0, mh - 5))
        m.page = inner.h
        if m.kind == "text":
            self._paint_text(screen, m, inner)
        else:
            self._paint_menu(screen, m, inner)
        if m.hint:
            screen.write(inner.x, my + mh - 2, m.hint, DIM,
                         max_w=inner.w)

    def _menu_box(self, m: Modal) -> tui.ListBox:
        rows = [(it.text, it.style or (VALUE if it.enabled else DIM))
                for it in m.items]
        box = tui.ListBox(rows, m.state, selected_style=SEL,
                          empty_text="(没有选项)")
        return box

    def _paint_menu(self, screen, m: Modal, inner):
        box = self._menu_box(m)
        box.rect = inner
        box.paint(screen, None)
        cur = m.current()
        if cur is not None and cur.detail:
            screen.write(inner.x, inner.y + inner.h,
                         tui.clip(cur.detail, inner.w), DIM,
                         max_w=inner.w)

    def _paint_text(self, screen, m: Modal, inner):
        if not m.lines:
            return
        wrapped: list[tuple[str, tui.Style]] = []
        for text, style in m.lines:
            for piece in wrap_text(text, max(1, inner.w)) if text else [""]:
                wrapped.append((piece, style))
        m.scroll = max(0, min(m.scroll, max(0, len(wrapped) - inner.h)))
        rows = wrapped[m.scroll:m.scroll + inner.h]
        for i, (text, style) in enumerate(rows):
            screen.write(inner.x, inner.y + i, text, style, max_w=inner.w)
        if len(wrapped) > inner.h:
            thumb = max(1, round(inner.h * inner.h / len(wrapped)))
            span = inner.h - thumb
            pos = 0 if span <= 0 else round(
                m.scroll * span / max(1, len(wrapped) - inner.h))
            for i in range(inner.h):
                screen.put(inner.right - 1, inner.y + i, "│", BORDER)
            for i in range(thumb):
                screen.put(inner.right - 1, inner.y + pos + i, "┃", ACCENT)

    def on_key(self, ev) -> bool:
        m = self.ui.modal
        if m is None:
            return False
        if ev.name == "enter":
            self.ui.modal_enter()
            return True
        if m.kind == "text":
            h = max(1, m.page)
            if ev.name == "up":
                m.scroll = max(0, m.scroll - 1)
            elif ev.name == "down":
                m.scroll += 1
            elif ev.name == "pgup":
                m.scroll = max(0, m.scroll - h)
            elif ev.name == "pgdn":
                m.scroll += h
            elif ev.name in ("home", "end"):
                pass
            else:
                return False
            return True
        st = m.state
        if ev.name in ("r", "R") and m.kind == "qty":
            self.ui.toggle_repeat()
            return True
        box = self._menu_box(m)
        box.state.view_h = m.page
        return box.on_key(ev)


# --------------------------------------------------------------------------
# UI 控制器
# --------------------------------------------------------------------------

class UI:
    def __init__(self, game: Game, *, save_path: str | None = None,
                 speed: float = 1.0):
        self.g = game
        self.save_path = save_path
        self.speed = speed
        self.app: tui.App | None = None
        self.modal: Modal | None = None
        self.saved_focus: str | None = None
        self.paused = False
        self.victory_shown = False
        self.log = tui.LineBuffer(max_lines=500)
        self.log_state = tui.ScrollState()
        self.wh_state = tui.ListState()
        self.task_state = tui.ListState()
        self.machine_state = tui.ListState()
        self.qty_recipe: str | None = None
        self.qty_repeat = False
        self.agent_uid: int | None = None
        self.agent_mode = "passive"
        self._last_autosave = time.monotonic()
        self._drain()

    # -- 基础 -------------------------------------------------------------
    def is_paused(self) -> bool:
        return self.paused or self.modal is not None

    def slots_used(self) -> int:
        return self.g.slots_used()

    def selected_machine(self) -> Machine | None:
        if not self.g.machines:
            return None
        self.machine_state.clamp(len(self.g.machines))
        return self.g.machines[self.machine_state.index]

    def machine_detail(self, m: Machine) -> list[str]:
        mode = {"off": "无代理", "passive": "被动代理",
                "active": "主动代理"}.get(m.mode, m.mode)
        r = data.RECIPES.get(m.recipe_id) if m.recipe_id else None
        recipe = r.name if r else "未设配方"
        if m.type.id in ("pump", "boiler", "steam_engine"):
            return [mode, m.type.desc]
        return ["%s:%s" % (mode, recipe), "Enter 设置代理"]

    # -- 事件与日志 -------------------------------------------------------
    def _drain(self):
        events = self.g.pop_events()
        if events:
            self.log.extend(events)

    # -- 键位 -------------------------------------------------------------
    def attach(self, app: tui.App) -> None:
        self.app = app
        app.on_tick = self.on_tick
        app.bind("tab", lambda ev: None if self.modal else app.focus_next(1))
        app.bind("btab", lambda ev: None if self.modal else app.focus_next(-1))
        app.bind("ctrl+p", lambda ev: None if self.modal else app.focus_next(-1))
        app.bind("esc", lambda ev: self.close_modal())
        app.bind(" ", lambda ev: self.toggle_pause())
        app.bind("f1", lambda ev: self.guard(self.open_help))
        app.bind("f2", lambda ev: self.guard(self.open_build))
        app.bind("f3", lambda ev: self.guard(self.open_tasks))
        app.bind("f4", lambda ev: self.guard(self.open_tech))
        app.bind("f5", lambda ev: self.guard(self.open_goals))
        app.bind("f6", lambda ev: self.guard(self.save))
        app.bind("f7", lambda ev: self.guard(self.load))

    def guard(self, fn):
        if self.modal is not None:
            return
        fn()

    def toggle_pause(self):
        if self.modal is not None:
            return
        self.paused = not self.paused
        self.log.append("[系统] %s" % ("暂停" if self.paused else "继续"))

    # -- 实时 -------------------------------------------------------------
    def _too_small(self) -> bool:
        term = getattr(self.app, "term", None) if self.app else None
        if term is None:
            return False
        try:
            w, h = term.size()
        except Exception:
            return False
        return w < 100 or h < 30

    def on_tick(self, dt: float):
        if (not self.is_paused() and not self._too_small()
                and self.g is not None):
            self.g.step(min(dt * self.speed, 2.0))
        self._drain()
        if (self.g.victory and not self.victory_shown
                and self.modal is None):
            self.open_victory()
        now = time.monotonic()
        if self.save_path and now - self._last_autosave > 120:
            self._last_autosave = now
            self.save(quiet=True)

    # -- 存档 -------------------------------------------------------------
    def save(self, quiet: bool = False):
        if not self.save_path:
            return
        try:
            write_save(self.g, self.save_path)
            if not quiet:
                self.log.append("[系统] 已存档:%s" % self.save_path)
        except Exception as exc:      # 自动存档失败不能拖垮游戏
            self.log.append("[系统] 存档失败:%s" % exc)

    def load(self):
        if not self.save_path:
            return
        try:
            g = load_save(self.save_path)
        except (SaveError, OSError, ValueError) as exc:
            self.log.append("[系统] 读档失败:%s" % exc)
            return
        self.g = g
        self.victory_shown = g.victory
        self.log.clear()
        self.log_state = tui.ScrollState()
        self.task_state = tui.ListState()
        self.machine_state = tui.ListState()
        self.wh_state = tui.ListState()
        self.log.append("[系统] 已读档:%s" % self.save_path)
        self._drain()

    # -- 弹窗基础 ---------------------------------------------------------
    def open_modal(self, modal: Modal):
        self.modal = modal
        if self.app is not None:
            if self.modal is not None and self.saved_focus is None:
                self.saved_focus = self.app.focus_id
            self.app.focus_id = "modal"

    def close_modal(self):
        if self.modal is None:
            return
        self.modal = None
        if self.app is not None:
            restore = self.saved_focus
            if restore is None or restore == "modal":
                restore = "tasks"
            self.app.focus_id = restore
        self.saved_focus = None

    def open_text(self, title, lines, hint="↑↓ 滚动 · Esc 关闭"):
        self.open_modal(Modal("text", title, lines=lines, hint=hint))

    # -- 建造 -------------------------------------------------------------
    def open_build(self):
        g = self.g
        items: list[MenuItem] = []
        for mt in data.MACHINE_LIST:
            if mt.tech not in g.techs:
                continue
            ok, why = g.can_build("machine", mt.id)
            cost = " ".join("%s%d" % (data.item_name(k), v)
                            for k, v in mt.cost.items())
            detail = "%s | %s | %s" % (mt.desc, cost,
                                       "可建造" if ok else why)
            items.append(MenuItem("建造 %s  [%s]" % (mt.name, cost),
                                  detail,
                                  GOOD if ok else WARN,
                                  "build:machine:" + mt.id, ok))
        for up in data.UPGRADES.values():
            if up.tech not in g.techs:
                continue
            ok, why = g.can_build("upgrade", up.id)
            cost = " ".join("%s%d" % (data.item_name(k), v)
                            for k, v in up.cost.items())
            detail = "%s | %s | %s" % (up.desc, cost,
                                       "可建造" if ok else why)
            items.append(MenuItem("建造 %s  [%s]" % (up.name, cost),
                                  detail,
                                  GOOD if ok else WARN,
                                  "build:upgrade:" + up.id, ok))
        self.open_modal(Modal("menu", "建造", items=items,
                              hint="↑↓ 选择 · Enter 建造 · Esc 关闭"))
        self.modal.state.index = 0

    # -- 任务 -------------------------------------------------------------
    def open_tasks(self):
        g = self.g
        items: list[MenuItem] = []
        for r in g.unlocked_recipes():
            if r.kind == "hand":
                machine = "手采"
            else:
                mt = next((m for m in data.MACHINE_LIST
                           if r.id in data.MACHINE_RECIPES[m.id]), None)
                machine = mt.name if mt else "机器"
            inputs = " ".join("%s×%d" % (data.item_name(k), v)
                              for k, v in r.inputs.items()) or "无"
            outputs = " ".join("%s×%d" % (data.item_name(k), v)
                               for k, v in r.outputs.items())
            detail = "%s %.1fs · %s → %s" % (machine, r.time, inputs, outputs)
            items.append(MenuItem("%s  ·  %s" % (r.name, machine), detail,
                                  VALUE, "task:" + r.id, True))
        if not items:
            items.append(MenuItem("还没有可派发的任务", "先建一台机器。",
                                  DIM, "", False))
        self.open_modal(Modal("menu", "派任务", items=items,
                              hint="↑↓ 选择 · Enter 选数量 · Esc 关闭"))

    def open_qty(self, recipe_id: str):
        r = data.RECIPES.get(recipe_id)
        if r is None:
            return
        self.qty_recipe = recipe_id
        items = []
        for n in (1, 5, 10, 25):
            items.append(MenuItem("%d 个" % n,
                                  "产出约 %d 个%s" % (n, r.name),
                                  VALUE, "qty:%d" % n, True))
        items.append(MenuItem("重复执行:%s" % ("开" if self.qty_repeat else "关"),
                              "开启后每轮完成会自动重派,适合采集。",
                              ACCENT if self.qty_repeat else VALUE,
                              "toggle_repeat", True))
        hint = "↑↓ 选择 · Enter 确定 · R 切换重复 · Esc 返回"
        modal = Modal("qty", "派任务:" + r.name, items=items, hint=hint)
        if self.modal is not None and self.modal.kind == "qty":
            modal.state.index = min(self.modal.state.index,
                                    max(0, len(items) - 1))
        self.open_modal(modal)

    def toggle_repeat(self):
        self.qty_repeat = not self.qty_repeat
        if self.qty_recipe:
            self.open_qty(self.qty_recipe)

    def create_task(self, qty: int):
        if not self.qty_recipe:
            return
        task, msg = self.g.add_task(self.qty_recipe, qty, self.qty_repeat)
        if task is None:
            if self.modal:
                self.modal.hint = msg
            return
        self.close_modal()

    # -- 代理 -------------------------------------------------------------
    def open_agent(self, m: Machine | None):
        if m is None:
            return
        g = self.g
        if not data.MACHINE_RECIPES[m.type_id]:
            self.open_text("代理:" + m.name, [
                ("这是一台公共设施,不需要代理。", VALUE),
                ("", VALUE),
                (m.type.desc, DIM),
                ("功率 %.0f kW" % m.type.power, DIM),
            ])
            return
        self.agent_uid = m.uid
        items = [
            MenuItem("关闭代理", "删掉机器上的代理设置。", VALUE,
                     "agent:off", m.mode != "off"),
        ]
        recipe = (data.RECIPES[m.recipe_id].name
                  if m.recipe_id else "未设配方")
        items.append(MenuItem("被动代理", "按设定从仓库进料/出料,不占用任务。",
                              VALUE, "agent:passive", True))
        items.append(MenuItem("主动代理", "有任务需要时才生产,可自动补中间产物。",
                              VALUE, "agent:active", True))
        items.append(MenuItem("换配方…(当前:%s)" % recipe,
                              "这台机器能做的配方。",
                              ACCENT, "agent:recipe", True))
        self.open_modal(Modal("menu", "代理:" + m.name, items=items,
                              hint="↑↓ 选择 · Enter 确定 · Esc 关闭"))

    def open_recipe_list(self, mode: str):
        m = self.g.machine(self.agent_uid) if self.agent_uid else None
        if m is None:
            return
        self.agent_mode = mode
        items = []
        for r in self.g.recipes_for(m):
            items.append(MenuItem("%s  %.1fs" % (r.name, r.time),
                                  "%s → %s" % (
                                      " ".join("%s×%d" % (data.item_name(k), v)
                                               for k, v in r.inputs.items()) or "无",
                                      " ".join("%s×%d" % (data.item_name(k), v)
                                               for k, v in r.outputs.items())),
                                  VALUE, "set:%s:%s" % (mode, r.id), True))
        self.open_modal(Modal("menu", "配方:" + m.name, items=items,
                              hint="↑↓ 选择 · Enter 设为%s代理 · Esc 返回"
                              % ("被动" if mode == "passive" else "主动")))

    def set_agent(self, mode: str, recipe_id: str | None):
        if self.agent_uid is None:
            return
        ok, msg = self.g.set_agent(self.agent_uid, mode, recipe_id)
        if ok:
            self.close_modal()
        elif self.modal:
            self.modal.hint = msg

    # -- 科技/目标/帮助 ---------------------------------------------------
    def open_tech(self):
        g = self.g
        items = []
        for tech in data.TECHS:
            unlocked = tech.id in g.techs
            mark = "已解锁" if unlocked else "未解锁"
            items.append(MenuItem("%s · %s  [%s]" % (tech.name, tech.era, mark),
                                  tech.desc + " | " + tech.requirement,
                                  GOOD if unlocked else DIM,
                                  "", True))
        self.open_modal(Modal("menu", "科技树", items=items,
                              hint="↑↓ 浏览 · Esc 关闭"))

    def open_goals(self):
        g = self.g
        items = []
        for obj in data.OBJECTIVES:
            done = obj.id in g.objectives_done
            items.append(MenuItem(("[x] " if done else "[ ] ") + obj.text,
                                  obj.hint,
                                  GOOD if done else (VALUE if not done else DIM),
                                  "", True))
        self.open_modal(Modal("menu", "目标 %d/%d" %
                              (len(g.objectives_done), len(data.OBJECTIVES)),
                              items=items,
                              hint="↑↓ 浏览 · Esc 关闭"))

    def open_help(self):
        lines = [
            ("格雷风工厂 · 调度者", TITLE),
            ("", VALUE),
            ("你是工厂的管理者、设计者,不是搬运工。", VALUE),
            ("你只做三件事:派任务、建造、给机器设代理。", VALUE),
            ("", VALUE),
            ("按键", TITLE),
            ("Tab / Shift+Tab   切换面板", VALUE),
            ("↑↓ PgUp PgDn     面板内滚动/选择", VALUE),
            ("Del / D           取消选中的任务", VALUE),
            ("Enter             机器面板:设置代理", VALUE),
            ("F1 帮助  F2 建造  F3 任务  F4 科技  F5 目标", VALUE),
            ("F6 存档  F7 读档  空格 暂停  Ctrl+Q 退出", VALUE),
            ("", VALUE),
            ("流程", TITLE),
            ("任务 → 调度器(并行槽)→ 代理 → 机器 → 仓库。", VALUE),
            ("被动代理持续进料/出料;主动代理只在有任务需要时生产。", VALUE),
            ("物流吞吐由传送带补充,蒸汽等流体只走管道。", DIM),
            ("", VALUE),
            ("开局先采集原木和原石,建工作台,然后跟着左侧目标走。", ACCENT),
        ]
        self.open_text("帮助", lines)

    def open_victory(self):
        g = self.g
        self.victory_shown = True
        lines = [
            ("电动工具完成,LV 时代到来了。", TITLE),
            ("", VALUE),
            ("从空厂区到第一台 LV 机器,你只下了任务。", VALUE),
            ("", VALUE),
            ("游戏时间:%s" % g.clock_text(), VALUE),
            ("完成任务:%d" % g.stats["tasks"], VALUE),
            ("采集:%d 件" % g.stats["gathered"], VALUE),
            ("完成配方:%d 次" % g.stats["crafted"], VALUE),
            ("建造:%d 项" % g.stats["built"], VALUE),
            ("", VALUE),
            ("组控中心已解锁:把同配方的机器编成组,一条任务并行多台。", ACCENT),
            ("按 Enter 或 Esc 继续经营。", DIM),
        ]
        self.modal = None
        self.open_text("通关", lines, hint="Enter / Esc 关闭")

    # -- 弹窗动作 ---------------------------------------------------------
    def modal_enter(self):
        m = self.modal
        if m is None:
            return
        if m.kind == "text":
            self.close_modal()
            return
        item = m.current()
        if item is None:
            return
        if not item.enabled:
            m.hint = "条件不足:" + item.detail.split("|")[-1].strip()
            return
        act = item.action
        if not act:
            return
        if act.startswith("build:"):
            _, kind, ident = act.split(":", 2)
            ok, msg = self.g.build(kind, ident)
            if ok:
                self.close_modal()
            else:
                m.hint = msg
        elif act.startswith("task:"):
            self.open_qty(act.split(":", 1)[1])
        elif act.startswith("qty:"):
            self.create_task(int(act.split(":", 1)[1]))
        elif act == "toggle_repeat":
            self.toggle_repeat()
        elif act == "agent:off":
            self.set_agent("off", None)
        elif act in ("agent:passive", "agent:active"):
            mode = act.split(":", 1)[1]
            m2 = self.g.machine(self.agent_uid) if self.agent_uid else None
            if m2 is not None and m2.recipe_id:
                self.set_agent(mode, m2.recipe_id)
            else:
                self.open_recipe_list(mode)
        elif act == "agent:recipe":
            mode = "passive"
            m2 = self.g.machine(self.agent_uid) if self.agent_uid else None
            if m2 is not None and m2.mode in ("passive", "active"):
                mode = m2.mode
            self.open_recipe_list(mode)
        elif act.startswith("set:"):
            _, mode, rid = act.split(":", 2)
            self.set_agent(mode, rid)

    # -- 脚注 -------------------------------------------------------------
    def footer_hint(self):
        focus = self.app.focus_id if self.app else "tasks"
        left = "F1帮助  F2建造  F3任务  F4科技  F5目标  F6存档  空格暂停  Ctrl+Q退出"
        if focus == "tasks":
            extra = "  │  ↑↓ 选择 · Del 取消"
        elif focus == "machines":
            extra = "  │  ↑↓ 选择 · Enter 代理"
        elif focus == "warehouse":
            extra = "  │  ↑↓ 滚动仓库"
        elif focus == "log":
            extra = "  │  ↑↓ 滚动日志"
        else:
            extra = ""
        return [(left, FOOTER), (extra, tui.Style(fg=tui.C.BRIGHT_CYAN,
                                                   bg=tui.C.BRIGHT_BLACK))]

    # -- 视图 -------------------------------------------------------------
    def view(self):
        self._drain()
        with tui.Col():
            tui.current_frame().add(HeaderBar(self, size=tui.Fixed(1)))
            with tui.Row(size=tui.Fill(), gap=1):
                with tui.Col(size=tui.Fixed(30), gap=1):
                    tui.current_frame().add(
                        WarehousePanel(self, size=tui.Flex(3)))
                    tui.current_frame().add(
                        GoalPanel(self, size=tui.Flex(2)))
                with tui.Col(size=tui.Fill(), gap=1):
                    tui.current_frame().add(
                        TaskPanel(self, size=tui.Flex(3)))
                    tui.current_frame().add(
                        LogPanel(self, size=tui.Flex(2)))
                with tui.Col(size=tui.Fixed(38)):
                    tui.current_frame().add(
                        MachinePanel(self, size=tui.Fill()))
            tui.current_frame().add(FooterBar(self, size=tui.Fixed(1)))
            if self.modal is not None:
                tui.current_frame().add(ModalLayer(self, size=tui.Fixed(1)))
