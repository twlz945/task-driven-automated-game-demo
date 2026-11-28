"""《格雷风工厂》的模拟核心:仓库、任务、调度器、代理、机器、电力与物流。

设计原则来自手写草稿本:

* 玩家只下任务,不搬货;调度器把任务分派给机器上的代理。
* 被动代理按设定持续进料/出料;主动代理只在有任务需要它产出时才动手,
  等价于草稿里"配方递归"的自动合成。
* 并行数限制调度器同时盯着的任务数。
* 传送带 / 管道把"代理直连"之后的吞吐问题变成可建设的数字。

这里不导入 tui,也不读写终端,方便无头测试与自动游玩。
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import data
from .data import (
    HAND_RECIPES,
    ITEMS,
    MACHINES,
    MACHINE_RECIPES,
    MACHINE_LIST,
    NAME,
    OBJECTIVES,
    RECIPES,
    UPGRADES,
    item_name,
    tech_condition,
)

SAVE_VERSION = 1
START_HOUR = 8


class SaveError(Exception):
    """存档损坏、版本不符或字段非法。"""


# --------------------------------------------------------------------------
# 运行时对象
# --------------------------------------------------------------------------

@dataclass
class Job:
    recipe_id: str
    time_left: float
    total: float
    task_id: int | None = None
    waiting: bool = False

    @property
    def recipe(self):
        return RECIPES[self.recipe_id]

    def progress(self) -> float:
        if self.total <= 0:
            return 0.0
        return max(0.0, min(1.0, 1.0 - self.time_left / self.total))


@dataclass
class Machine:
    uid: int
    type_id: str
    mode: str = "off"                 # off / passive / active
    recipe_id: str | None = None
    job: Job | None = None
    blocked: str = ""

    @property
    def type(self):
        return MACHINES[self.type_id]

    @property
    def name(self) -> str:
        return self.type.name


@dataclass
class Task:
    id: int
    recipe_id: str
    remaining: int
    total: int
    repeat: bool = False
    assigned: bool = False
    status: str = "排队"
    progress: float = 0.0             # 仅采集任务用
    blocked: str = ""
    created: float = 0.0
    done: bool = False

    @property
    def recipe(self):
        return RECIPES[self.recipe_id]

    @property
    def title(self) -> str:
        r = self.recipe
        if r.kind == "hand":
            return "采集 " + item_name(r.out_item)
        return r.name


# --------------------------------------------------------------------------
# 游戏状态
# --------------------------------------------------------------------------

class Game:
    def __init__(self):
        self.time = 0.0
        self.warehouse: dict[str, int] = defaultdict(int)
        self.produced: Counter = Counter()
        self.machines: list[Machine] = []
        self.tasks: list[Task] = []
        self.next_uid = 1
        self.next_task_id = 1
        self.upgrades = {"conveyor": 0, "pipe": 0, "desk": 0, "group": 0}
        self.techs: list[str] = ["stone"]
        self.objectives_done: list[str] = []
        self.stats = {"tasks": 0, "crafted": 0, "gathered": 0,
                      "built": 0, "tasks_cancelled": 0}
        self.victory = False
        self.events: list[str] = []

        self.water = 0.0
        self.steam = 0.0
        self.pump_acc = 0.0
        self.boiler_acc = 0.0
        self.item_credit = 0.0
        self.fluid_credit = 0.0
        self.item_used = 0.0
        self.fluid_used = 0.0
        self.item_rate = 0.0
        self.fluid_rate = 0.0
        self._last_fuel_warn = -999.0
        self._last_water_warn = -999.0

        self.power_capacity = 0.0
        self.power_supply = 0.0
        self.power_used = 0.0

        self._log("你接手了一座空厂区。玩家只下任务,不搬货。")
        self._log("提示:F3 派任务,F2 建造,空格暂停,F1 帮助。")

    # -- 时钟与日志 -------------------------------------------------------
    def clock_text(self) -> str:
        seconds = self.time
        days = int(seconds // 86400)
        hour = START_HOUR + (seconds % 86400) / 3600.0
        return "D%d %02d:%02d" % (days + 1, int(hour) % 24,
                                 int((hour % 1) * 60))

    def _log(self, text: str) -> None:
        self.events.append("[%s] %s" % (self.clock_text(), text))
        if len(self.events) > 300:
            del self.events[:-200]

    def pop_events(self) -> list[str]:
        out = self.events
        self.events = []
        return out

    # -- 派生数值 ---------------------------------------------------------
    @property
    def slots(self) -> int:
        return 2 + self.upgrades.get("desk", 0)

    @property
    def item_cap(self) -> float:
        return 4.0 + 3.0 * self.upgrades.get("conveyor", 0)

    @property
    def fluid_cap(self) -> float:
        return 6.0 + 2.0 * self.upgrades.get("pipe", 0)

    @property
    def group_limit(self) -> int:
        return 3 if self.upgrades.get("group", 0) else 1

    def built_count(self, type_id: str) -> int:
        return sum(1 for m in self.machines if m.type_id == type_id)

    def machine(self, uid: int) -> Machine | None:
        for m in self.machines:
            if m.uid == uid:
                return m
        return None

    def task(self, tid: int) -> Task | None:
        for t in self.tasks:
            if t.id == tid:
                return t
        return None

    def unlocked_recipes(self):
        """当前建造出来的机器能做的配方 + 手采。"""
        ids: list[str] = []
        seen = set()
        for mid in HAND_RECIPES.values():
            if mid not in seen:
                seen.add(mid)
                ids.append(mid)
        for m in self.machines:
            for rid in MACHINE_RECIPES[m.type_id]:
                r = RECIPES[rid]
                if r.tech not in self.techs or rid in seen:
                    continue
                seen.add(rid)
                ids.append(rid)
        return [RECIPES[i] for i in ids]

    def recipes_for(self, machine: Machine):
        return [RECIPES[r] for r in MACHINE_RECIPES[machine.type_id]
                if RECIPES[r].tech in self.techs]

    def can_build(self, kind: str, ident: str) -> tuple[bool, str]:
        if kind == "machine":
            mt = MACHINES.get(ident)
            if mt is None:
                return False, "没有这种机器"
            if mt.tech not in self.techs:
                return False, "需要科技:" + data.TECH_NAME[mt.tech]
            cost = mt.cost
            name = mt.name
        elif kind == "upgrade":
            up = UPGRADES.get(ident)
            if up is None:
                return False, "没有这种设施"
            if up.tech not in self.techs:
                return False, "需要科技:" + data.TECH_NAME[up.tech]
            if self.upgrades.get(ident, 0) >= up.max_count:
                return False, "已达上限"
            cost = up.cost
            name = up.name
        else:
            return False, "未知类别"
        missing = []
        for item, qty in cost.items():
            if self.warehouse.get(item, 0) < qty:
                missing.append("%s %d/%d" % (item_name(item),
                                             self.warehouse.get(item, 0), qty))
        if missing:
            return False, "缺 " + "、".join(missing)
        return True, name

    def build(self, kind: str, ident: str) -> tuple[bool, str]:
        ok, name_or_reason = self.can_build(kind, ident)
        if not ok:
            return False, name_or_reason
        if kind == "machine":
            mt = MACHINES[ident]
            for item, qty in mt.cost.items():
                self.warehouse[item] -= qty
            m = Machine(self.next_uid, ident)
            self.next_uid += 1
            self.machines.append(m)
            self.stats["built"] += 1
            self._log("建造完成:%s" % mt.name)
            return True, "建造 %s" % mt.name
        up = UPGRADES[ident]
        for item, qty in up.cost.items():
            self.warehouse[item] -= qty
        self.upgrades[ident] = self.upgrades.get(ident, 0) + 1
        self.stats["built"] += 1
        self._log("设施完成:%s(第 %d 个)" % (up.name, self.upgrades[ident]))
        return True, "建造 %s" % up.name

    # -- 任务 -------------------------------------------------------------
    def add_task(self, recipe_id: str, qty: int, repeat: bool = False):
        r = RECIPES.get(recipe_id)
        if r is None:
            return None, "没有这个配方"
        qty = int(qty)
        if qty <= 0:
            return None, "数量必须大于 0"
        if r.tech not in self.techs:
            return None, "配方尚未解锁"
        if r.kind != "hand" and not any(
                r.id in MACHINE_RECIPES[m.type_id] for m in self.machines):
            return None, "还没有能做「%s」的机器" % r.name
        t = Task(self.next_task_id, recipe_id, qty, qty, repeat=repeat,
                 created=self.time)
        self.next_task_id += 1
        self.tasks.append(t)
        self._log("派任务:%s ×%d%s" % (t.title, qty, " (重复)" if repeat else ""))
        return t, "任务已派发"

    def cancel_task(self, tid: int) -> bool:
        t = self.task(tid)
        if t is None or t.done:
            return False
        for m in self.machines:
            if m.job is not None and m.job.task_id == tid:
                self._abort_job(m)
        t.done = True
        self.tasks.remove(t)
        self.stats["tasks_cancelled"] += 1
        self._log("取消任务:%s" % t.title)
        return True

    def set_agent(self, uid: int, mode: str,
                  recipe_id: str | None = None) -> tuple[bool, str]:
        m = self.machine(uid)
        if m is None:
            return False, "没有这台机器"
        if mode == "off":
            m.mode = "off"
            m.recipe_id = None
            m.blocked = ""
            self._log("%s:代理关闭" % m.name)
            return True, "已关闭代理"
        if mode not in ("passive", "active"):
            return False, "未知代理类型"
        if recipe_id is None:
            return False, "先选一个配方"
        if recipe_id not in MACHINE_RECIPES[m.type_id]:
            return False, "这台机器不会做这个配方"
        if RECIPES[recipe_id].tech not in self.techs:
            return False, "配方尚未解锁"
        m.mode = mode
        m.recipe_id = recipe_id
        m.blocked = ""
        label = "被动代理" if mode == "passive" else "主动代理"
        self._log("%s:设为%s「%s」" % (m.name, label, RECIPES[recipe_id].name))
        return True, label + ":" + RECIPES[recipe_id].name

    # -- 每步推进 ---------------------------------------------------------
    def step(self, dt: float = 1.0) -> None:
        dt = float(dt)
        if dt <= 0:
            return
        dt = min(dt, 30.0)
        self.time += dt
        self.item_used = 0.0
        self.fluid_used = 0.0
        self.item_credit = min(self.item_cap * 3.0,
                               self.item_credit + self.item_cap * dt)
        self.fluid_credit = min(self.fluid_cap * 3.0,
                                self.fluid_credit + self.fluid_cap * dt)
        self._check_techs()
        self.power_capacity = self._power_capacity(dt)
        self._retry_waiting_outputs()
        self._dispatch(dt)
        self._auto_agents(dt)
        self._utilities(dt)
        self._advance_jobs(dt)
        self._advance_hand(dt)
        self._refresh_task_status()
        self._check_techs()
        self._check_objectives()
        self._check_victory()
        self.item_rate = 0.85 * self.item_rate + 0.15 * (self.item_used / dt)
        self.fluid_rate = 0.85 * self.fluid_rate + 0.15 * (self.fluid_used / dt)

    # -- 科技 / 目标 ------------------------------------------------------
    def _check_techs(self) -> None:
        for tech in data.TECHS:
            if tech.id in self.techs:
                continue
            if tech_condition(tech.id, self):
                self.techs.append(tech.id)
                self._log("科技解锁:%s" % tech.name)

    def _check_objectives(self) -> None:
        for obj in OBJECTIVES:
            if obj.id in self.objectives_done:
                continue
            try:
                ok = bool(obj.check(self))
            except Exception:
                ok = False
            if ok:
                self.objectives_done.append(obj.id)
                self._log("目标达成:%s" % obj.text)

    def _check_victory(self) -> None:
        if not self.victory and self.produced.get("power_tool", 0) >= 1:
            self.victory = True
            self._log("电动工具完成。你做出了第一台 LV 机器 —— 这一局通了。")

    def next_objectives(self, n: int = 3):
        out = []
        for obj in OBJECTIVES:
            if obj.id not in self.objectives_done:
                out.append(obj)
                if len(out) >= n:
                    break
        return out

    # -- 物流 / 电力 ------------------------------------------------------
    def _power_capacity(self, dt: float) -> float:
        engines = self.built_count("steam_engine")
        if engines <= 0:
            return 0.0
        if dt <= 0:
            return engines * 8.0
        usable = min(engines, self.steam / dt)
        return usable * 8.0

    def _spend_items(self, n: int) -> bool:
        if n <= 0:
            return True
        if self.item_credit + 1e-9 < n:
            return False
        self.item_credit -= n
        self.item_used += n
        return True

    def _spend_fluid(self, n: float) -> bool:
        if n <= 0:
            return True
        if self.fluid_credit + 1e-9 < n:
            return False
        self.fluid_credit -= n
        self.fluid_used += n
        return True

    def _has_inputs(self, recipe) -> bool:
        return all(self.warehouse.get(i, 0) >= q
                   for i, q in recipe.inputs.items())

    def _missing_text(self, recipe) -> str:
        parts = []
        for item, qty in recipe.inputs.items():
            have = self.warehouse.get(item, 0)
            if have < qty:
                parts.append("%s×%d" % (item_name(item), qty - have))
        return "缺 " + "、".join(parts) if parts else "缺料"

    def _missing_short(self, recipe) -> str:
        names = [item_name(item) for item, qty in recipe.inputs.items()
                 if self.warehouse.get(item, 0) < qty]
        return "缺 " + "/".join(names) if names else "缺料"

    def _effective(self, item: str) -> int:
        n = self.warehouse.get(item, 0)
        for m in self.machines:
            if m.job is not None:
                n += RECIPES[m.job.recipe_id].outputs.get(item, 0)
        return n

    # -- 调度 -------------------------------------------------------------
    def _slots_used(self) -> int:
        return sum(1 for t in self.tasks if not t.done and t.assigned)

    def slots_used(self) -> int:
        return self._slots_used()

    def _idle_by_type(self, types) -> list[Machine]:
        return [m for m in self.machines
                if m.type_id in types and m.job is None]

    def _machines_for(self, recipe) -> list[Machine]:
        return [m for m in self.machines
                if recipe.id in MACHINE_RECIPES[m.type_id]]

    def _dispatch(self, dt: float) -> None:
        used = self._slots_used()
        for t in list(self.tasks):
            if t.done:
                continue
            r = t.recipe
            if r.kind == "hand":
                if not t.assigned and used < self.slots:
                    t.assigned = True
                    used += 1
                continue
            if t.assigned:
                self._fill_task(t)
            elif used < self.slots:
                before = t.assigned
                self._fill_task(t)
                if t.assigned and not before:
                    used += 1

    def _fill_task(self, t: Task) -> None:
        r = t.recipe
        out_qty = r.out_qty
        need_batches = max(1, math.ceil(max(1, t.remaining) / out_qty))
        target = 1
        if self.upgrades.get("group", 0):
            target = min(self.group_limit, need_batches)
        running = [m for m in self.machines
                   if m.job is not None and m.job.task_id == t.id]
        if len(running) >= target:
            t.status = "执行"
            return
        candidates = [m for m in self._machines_for(r) if m.job is None]
        if not candidates:
            if not running:
                t.status = "等待机器"
                t.blocked = "等待机器"
            return
        started = 0
        reason = ""
        for m in candidates:
            if len(running) + started >= target:
                break
            ok, why = self._start_job(m, r, t.id)
            if ok:
                started += 1
            else:
                reason = why
                break
        if started or running:
            t.assigned = True
            t.status = "执行"
            t.blocked = ""
            if not running:
                self._log("开始:%s ×%d → %s" % (t.title, t.total, m.name))
        elif not t.assigned:
            if reason == "缺料":
                t.status = self._missing_text(r)
                t.blocked = t.status
            else:
                t.status = reason or "等待材料"
                t.blocked = reason
        else:
            if reason == "缺料":
                t.blocked = self._missing_text(r)
            elif reason:
                t.blocked = reason

    def _start_job(self, m: Machine, recipe, task_id: int | None):
        if m.job is not None:
            return False, "忙"
        if not self._has_inputs(recipe):
            m.blocked = self._missing_short(recipe)
            return False, "缺料"
        cost = sum(recipe.inputs.values())
        if not self._spend_items(cost):
            m.blocked = "物流拥堵"
            return False, "物流拥堵"
        mt = m.type
        if mt.power > 0:
            if self.power_used + mt.power > self.power_capacity + 1e-9:
                m.blocked = "缺电"
                # 不预留,退回物品吞吐额度
                self.item_credit = min(self.item_cap * 3.0,
                                       self.item_credit + cost)
                return False, "缺电"
        for item, qty in recipe.inputs.items():
            self.warehouse[item] -= qty
        total = recipe.time / max(0.1, mt.speed)
        m.job = Job(recipe.id, total, total, task_id=task_id)
        m.blocked = ""
        self.power_used += mt.power
        return True, ""

    def _retry_waiting_outputs(self) -> None:
        for m in self.machines:
            job = m.job
            if job is not None and job.waiting:
                self._deliver(m, job)

    def _advance_jobs(self, dt: float) -> None:
        factor = 1.0
        if self.power_used > 0:
            factor = min(1.0, self.power_supply / self.power_used) \
                if self.power_supply > 0 else 0.0
        for m in list(self.machines):
            job = m.job
            if job is None or job.waiting:
                continue
            if factor <= 0:
                m.blocked = "缺电"
                continue
            if m.blocked == "缺电":
                m.blocked = ""
            if job.total > 0:
                job.time_left -= dt * factor
            if job.time_left <= 1e-9:
                if not self._deliver(m, job):
                    job.waiting = True
                    job.time_left = 0.0
                    m.blocked = "物流拥堵"

    def _deliver(self, m: Machine, job: Job) -> bool:
        r = job.recipe
        cost = sum(r.outputs.values())
        if not self._spend_items(cost):
            m.blocked = "物流拥堵"
            return False
        for item, qty in r.outputs.items():
            self.warehouse[item] += qty
            self.produced[item] += qty
        self.stats["crafted"] += 1
        mt = m.type
        self.power_used = max(0.0, self.power_used - mt.power)
        m.job = None
        m.blocked = ""
        if job.task_id is not None:
            t = self.task(job.task_id)
            if t is not None and not t.done:
                t.remaining -= r.out_qty
                if t.remaining <= 0:
                    if t.repeat:
                        t.remaining = t.total
                    else:
                        self._finish_task(t)
        return True

    def _finish_task(self, t: Task) -> None:
        for m in self.machines:
            if m.job is not None and m.job.task_id == t.id:
                self._abort_job(m)
        t.done = True
        if t in self.tasks:
            self.tasks.remove(t)
        self.stats["tasks"] += 1
        self._log("任务完成:%s ×%d" % (t.title, t.total))

    def _abort_job(self, m: Machine) -> None:
        job = m.job
        if job is None:
            return
        r = RECIPES[job.recipe_id]
        for item, qty in r.inputs.items():
            self.warehouse[item] += qty
        self.power_used = max(0.0, self.power_used - m.type.power)
        m.job = None
        m.blocked = ""

    # -- 手采 -------------------------------------------------------------
    def _advance_hand(self, dt: float) -> None:
        for t in list(self.tasks):
            if t.done or not t.assigned or t.recipe.kind != "hand":
                continue
            t.progress += dt
            guard = 0
            while t.progress >= t.recipe.time and guard < 20:
                guard += 1
                if not self._spend_items(1):
                    break
                t.progress -= t.recipe.time
                item = t.recipe.out_item
                self.warehouse[item] += 1
                self.produced[item] += 1
                self.stats["gathered"] += 1
                t.remaining -= 1
                if t.remaining <= 0:
                    if t.repeat:
                        t.remaining = t.total
                        continue
                    else:
                        self._finish_task(t)
                    break

    # -- 代理 -------------------------------------------------------------
    def _auto_agents(self, dt: float) -> None:
        if not any(m.mode != "off" for m in self.machines):
            return
        demand = self._demand()
        for m in self.machines:
            if m.job is not None or m.mode == "off" or not m.recipe_id:
                continue
            r = RECIPES.get(m.recipe_id)
            if r is None or r.kind == "hand":
                continue
            if m.mode == "active":
                out = r.out_item
                if demand.get(out, 0) <= 0:
                    m.blocked = ""
                    continue
                if self._effective(out) >= demand[out]:
                    m.blocked = ""
                    continue
            ok, why = self._start_job(m, r, None)
            if not ok and not m.blocked:
                m.blocked = why

    def _demand(self) -> dict[str, int]:
        demand: dict[str, int] = defaultdict(int)
        running = {m.job.task_id for m in self.machines
                   if m.job is not None and m.job.task_id is not None}
        for t in self.tasks:
            if t.done or t.id in running:
                continue
            for item, qty in t.recipe.inputs.items():
                demand[item] += qty
        active = [m for m in self.machines
                  if m.mode == "active" and m.recipe_id]
        for _ in range(4):
            added = False
            for m in active:
                r = RECIPES[m.recipe_id]
                out = r.out_item
                if demand.get(out, 0) <= 0:
                    continue
                batches = min(4, max(1, math.ceil(demand[out] / r.out_qty)))
                for item, qty in r.inputs.items():
                    demand[item] += qty * batches
                    added = True
            if not added:
                break
        return demand

    # -- 公共设施 ---------------------------------------------------------
    def _utilities(self, dt: float) -> None:
        pumps = self.built_count("pump")
        boilers = self.built_count("boiler")
        engines = self.built_count("steam_engine")

        if pumps:
            self.pump_acc += pumps * dt / 2.0
            while self.pump_acc >= 1.0:
                if self.water + 3.0 > 200.0:
                    self.pump_acc = min(self.pump_acc, 1.0)
                    break
                if not self._spend_fluid(3.0):
                    self.pump_acc = min(self.pump_acc, 1.0)
                    break
                self.water += 3.0
                self.pump_acc -= 1.0

        if boilers:
            self.boiler_acc += boilers * dt / 4.0
            while self.boiler_acc >= 1.0:
                if (self.water < 4.0 or self.steam + 8.0 > 200.0
                        or self.warehouse.get("coke", 0) < 1
                        or not self._spend_fluid(12.0)):
                    self.boiler_acc = min(self.boiler_acc, 1.0)
                    break
                self.water -= 4.0
                self.steam += 8.0
                self.warehouse["coke"] -= 1
                self.boiler_acc -= 1.0

        if boilers and self.warehouse.get("coke", 0) < 1 and self.steam < 8:
            if self.time - self._last_fuel_warn > 30:
                self._last_fuel_warn = self.time
                self._log("锅炉没有焦煤了:采煤 → 焦炉 → 焦煤。")
        if boilers and pumps == 0 and self.water < 4:
            if self.time - self._last_water_warn > 30:
                self._last_water_warn = self.time
                self._log("锅炉没有水了:先建造水泵。")

        supply = 0.0
        if engines and self.power_used > 0:
            needed = min(engines, math.ceil(self.power_used / 8.0))
            steam_need = needed * dt
            if steam_need > 0:
                used = min(self.steam, steam_need)
                used = min(used, self.fluid_credit)
                if used > 0:
                    self.steam -= used
                    self.fluid_credit -= used
                    self.fluid_used += used
                supply = needed * 8.0 * (used / steam_need)
        self.power_supply = supply

    # -- 状态刷新 ---------------------------------------------------------
    def _refresh_task_status(self) -> None:
        for t in self.tasks:
            if t.done:
                continue
            if t.recipe.kind == "hand":
                t.status = "采集" if t.assigned else "排队"
                continue
            assigned_jobs = [m for m in self.machines
                             if m.job is not None and m.job.task_id == t.id]
            if assigned_jobs:
                if any(m.job.waiting for m in assigned_jobs):
                    t.status = "物流拥堵"
                elif all(m.blocked == "缺电" for m in assigned_jobs):
                    t.status = "缺电"
                else:
                    t.status = "执行"
                t.blocked = ""
            elif t.assigned:
                t.status = t.blocked or "等待材料"
        for m in self.machines:
            if m.job is None and m.mode == "off":
                m.blocked = ""

    def task_progress(self, t: Task) -> tuple[float, str]:
        r = t.recipe
        if r.kind == "hand":
            ratio = 0.0
            if t.recipe.time > 0:
                ratio = min(1.0, t.progress / t.recipe.time)
            return ratio, "%d/%d" % (t.total - t.remaining, t.total)
        jobs = [m.job for m in self.machines
                if m.job is not None and m.job.task_id == t.id]
        if jobs:
            ratio = sum(j.progress() for j in jobs) / len(jobs)
        else:
            ratio = 0.0
        return ratio, "%d/%d" % (max(0, t.total - t.remaining), t.total)

    # -- 存档 -------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": SAVE_VERSION,
            "time": self.time,
            "warehouse": dict(self.warehouse),
            "produced": dict(self.produced),
            "machines": [
                {
                    "uid": m.uid, "type": m.type_id, "mode": m.mode,
                    "recipe": m.recipe_id,
                    "job": None if m.job is None else {
                        "recipe": m.job.recipe_id,
                        "time_left": m.job.time_left,
                        "total": m.job.total,
                        "task_id": m.job.task_id,
                        "waiting": m.job.waiting,
                    },
                }
                for m in self.machines
            ],
            "tasks": [
                {
                    "id": t.id, "recipe": t.recipe_id,
                    "remaining": t.remaining, "total": t.total,
                    "repeat": t.repeat, "assigned": t.assigned,
                    "status": t.status, "progress": t.progress,
                    "blocked": t.blocked, "created": t.created,
                }
                for t in self.tasks
            ],
            "next_uid": self.next_uid,
            "next_task_id": self.next_task_id,
            "upgrades": dict(self.upgrades),
            "techs": list(self.techs),
            "objectives_done": list(self.objectives_done),
            "stats": dict(self.stats),
            "victory": self.victory,
            "water": self.water,
            "steam": self.steam,
            "pump_acc": self.pump_acc,
            "boiler_acc": self.boiler_acc,
            "item_credit": self.item_credit,
            "fluid_credit": self.fluid_credit,
        }

    @classmethod
    def from_dict(cls, data_dict: dict) -> "Game":
        if not isinstance(data_dict, dict):
            raise SaveError("存档不是 JSON 对象")
        if data_dict.get("version") != SAVE_VERSION:
            raise SaveError("存档版本不匹配")
        g = cls.__new__(cls)
        try:
            g.time = float(data_dict.get("time", 0.0))
            g.warehouse = defaultdict(int)
            for k, v in dict(data_dict.get("warehouse", {})).items():
                if k not in ITEMS:
                    raise SaveError("未知物品:" + k)
                g.warehouse[k] = int(v)
            g.produced = Counter({k: int(v) for k, v in
                                  dict(data_dict.get("produced", {})).items()})
            g.machines = []
            for row in data_dict.get("machines", []):
                type_id = row["type"]
                if type_id not in MACHINES:
                    raise SaveError("未知机器:" + str(type_id))
                m = Machine(int(row["uid"]), type_id,
                            str(row.get("mode", "off")),
                            row.get("recipe"))
                if m.mode not in ("off", "passive", "active"):
                    m.mode = "off"
                if (m.recipe_id
                        and (m.recipe_id not in RECIPES
                             or m.recipe_id not in MACHINE_RECIPES[type_id])):
                    m.recipe_id = None
                    m.mode = "off"
                job = row.get("job")
                if job:
                    rid = job["recipe"]
                    if rid not in RECIPES:
                        raise SaveError("未知配方:" + str(rid))
                    m.job = Job(rid, float(job.get("time_left", 0.0)),
                                float(job.get("total", 0.0)),
                                job.get("task_id"),
                                bool(job.get("waiting", False)))
                g.machines.append(m)
            g.tasks = []
            for row in data_dict.get("tasks", []):
                rid = row["recipe"]
                if rid not in RECIPES:
                    raise SaveError("未知任务配方:" + str(rid))
                g.tasks.append(Task(
                    int(row["id"]), rid, int(row["remaining"]),
                    int(row["total"]), bool(row.get("repeat", False)),
                    bool(row.get("assigned", False)),
                    str(row.get("status", "排队")),
                    float(row.get("progress", 0.0)),
                    str(row.get("blocked", "")),
                    float(row.get("created", 0.0)),
                ))
            g.next_uid = int(data_dict.get("next_uid",
                                           max([m.uid for m in g.machines] or [0]) + 1))
            g.next_task_id = int(data_dict.get("next_task_id",
                                               max([t.id for t in g.tasks] or [0]) + 1))
            g.upgrades = {"conveyor": 0, "pipe": 0, "desk": 0, "group": 0}
            for k, v in dict(data_dict.get("upgrades", {})).items():
                if k in g.upgrades:
                    g.upgrades[k] = int(v)
            g.techs = [x for x in data_dict.get("techs", ["stone"])
                       if x in data.TECH_NAME] or ["stone"]
            g.objectives_done = [x for x in data_dict.get("objectives_done", [])
                                 if x in data.OBJECTIVE_BY_ID]
            g.stats = {"tasks": 0, "crafted": 0, "gathered": 0,
                       "built": 0, "tasks_cancelled": 0}
            for k, v in dict(data_dict.get("stats", {})).items():
                if k in g.stats:
                    g.stats[k] = int(v)
            g.victory = bool(data_dict.get("victory", False))
            g.water = float(data_dict.get("water", 0.0))
            g.steam = float(data_dict.get("steam", 0.0))
            g.pump_acc = float(data_dict.get("pump_acc", 0.0))
            g.boiler_acc = float(data_dict.get("boiler_acc", 0.0))
            g.item_credit = float(data_dict.get("item_credit", 0.0))
            g.fluid_credit = float(data_dict.get("fluid_credit", 0.0))
            g.item_used = 0.0
            g.fluid_used = 0.0
            g.item_rate = 0.0
            g.fluid_rate = 0.0
            g._last_fuel_warn = -999.0
            g._last_water_warn = -999.0
            g.power_capacity = 0.0
            g.power_supply = 0.0
            g.power_used = sum(m.type.power for m in g.machines
                               if m.job is not None)
            g.events = []
        except SaveError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise SaveError("存档字段损坏:%s" % exc) from exc
        return g

    def save(self, path: str) -> None:
        write_save(self, path)


# --------------------------------------------------------------------------
# 存档文件
# --------------------------------------------------------------------------

def write_save(game: Game, path: str) -> None:
    """原子写:先写临时文件再替换,避免半截存档。"""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".save-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(game.to_dict(), fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_save(path: str) -> Game:
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return Game.from_dict(raw)
