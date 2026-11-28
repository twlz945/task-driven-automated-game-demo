"""《格雷风工厂》的静态数据:物品、配方、机器、科技、目标。

只放"世界是什么样",不放任何状态;模拟逻辑在 sim 里。所有 id 都是稳定的
英文字符串,界面把它们显示成中文。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


# --------------------------------------------------------------------------
# 物品
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Item:
    id: str
    name: str
    cat: str          # raw / material / tool / fluid
    desc: str = ""


ITEMS: dict[str, Item] = {}
_ITEM_DEFS = [
    # id, 名称, 分类, 说明
    ("wood", "原木", "raw", "森林里砍来的木头。"),
    ("stone", "原石", "raw", "石场的碎石块。"),
    ("soil", "土", "raw", "黏土坑里挖的土。"),
    ("coal", "煤", "raw", "黑色的燃料。"),
    ("copper_ore", "铜矿", "raw", "铜矿脉里挖出的矿石。"),
    ("tin_ore", "锡矿", "raw", "锡矿脉里挖出的矿石。"),
    ("iron_ore", "铁矿", "raw", "铁矿脉里挖出的矿石。"),
    ("redstone", "红石", "raw", "红色的粉末状矿石,通电工程要用。"),
    ("wood_parts", "木零件", "material", "水泵、管道都离不开它。"),
    ("stone_brick", "石砖", "material", "最基础的石制建材。"),
    ("red_brick", "红砖", "material", "窑炉烧出来的砖。"),
    ("coke", "焦煤", "material", "焦炉炼出的高热值燃料。"),
    ("copper_powder", "粗铜粉", "material", "铜矿粉碎后的产物。"),
    ("tin_powder", "粗锡粉", "material", "锡矿粉碎后的产物。"),
    ("iron_powder", "铁粉", "material", "铁矿粉碎后的产物。"),
    ("copper_ingot", "铜锭", "material", "熔炉炼出的铜。"),
    ("tin_ingot", "锡锭", "material", "熔炉炼出的锡。"),
    ("iron_ingot", "铁锭", "material", "熔炉炼出的铁。"),
    ("bronze_ingot", "青铜锭", "material", "铜与锡的合金。"),
    ("bronze_plate", "青铜板", "material", "压板机压出来的板。"),
    ("bronze_parts", "青铜零件", "material", "机器里的小零件。"),
    ("bronze_shell", "青铜外壳", "material", "蒸汽机器的通用外壳。"),
    ("steel_ingot", "钢锭", "material", "高炉炼出的钢。"),
    ("steel_plate", "钢板", "material", "钢压成的板。"),
    ("steel_parts", "钢零件", "material", "更结实的机器零件。"),
    ("steel_shell", "钢外壳", "material", "LV 机器的外壳。"),
    ("copper_wire", "铜线", "material", "电力与电路的血管。"),
    ("circuit_lv", "LV电路", "material", "第一代集成电路板。"),
    ("power_tool", "电动工具", "tool", "蒸汽时代之后的第一件电动工具。"),
]
for _id, _name, _cat, _desc in _ITEM_DEFS:
    ITEMS[_id] = Item(_id, _name, _cat, _desc)

ITEM_ORDER = [x[0] for x in _ITEM_DEFS]
RAW_ITEMS = [x.id for x in ITEMS.values() if x.cat == "raw"]
FLUID_ITEMS = {"water": "水", "steam": "蒸汽"}
NAME = {k: v.name for k, v in ITEMS.items()}
NAME.update(FLUID_ITEMS)


def item_name(item_id: str) -> str:
    return NAME.get(item_id, item_id)


# --------------------------------------------------------------------------
# 配方
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Recipe:
    id: str
    name: str
    time: float
    inputs: dict[str, int]
    outputs: dict[str, int]
    tech: str = "stone"
    kind: str = "craft"           # craft / mine / hand
    desc: str = ""

    @property
    def out_item(self) -> str:
        return next(iter(self.outputs))

    @property
    def out_qty(self) -> int:
        return self.outputs[self.out_item]


RECIPE_LIST: list[Recipe] = []
RECIPES: dict[str, Recipe] = {}


def _recipe(rid, name, t, inputs, outputs, tech="stone", kind="craft", desc=""):
    r = Recipe(rid, name, float(t), dict(inputs), dict(outputs), tech, kind, desc)
    RECIPE_LIST.append(r)
    RECIPES[rid] = r
    return r


# 基础加工
_recipe("wood_parts", "木零件", 1.5, {"wood": 1}, {"wood_parts": 2},
        desc="把原木做成零件,水泵和管道都要用。")
_recipe("stone_brick", "石砖", 2.0, {"stone": 2}, {"stone_brick": 1},
        desc="两块原石凿成一块石砖。")
_recipe("red_brick", "红砖", 2.5, {"soil": 2}, {"red_brick": 1},
        desc="土在窑炉里烧成红砖。")
_recipe("coke", "焦煤", 4.0, {"coal": 2}, {"coke": 1},
        desc="焦炉把煤炼成焦煤。")

# 矿物加工
_recipe("copper_powder", "粗铜粉", 2.0, {"copper_ore": 1}, {"copper_powder": 2})
_recipe("tin_powder", "粗锡粉", 2.0, {"tin_ore": 1}, {"tin_powder": 2})
_recipe("iron_powder", "铁粉", 2.0, {"iron_ore": 1}, {"iron_powder": 2})
_recipe("copper_ingot", "铜锭", 3.0, {"copper_powder": 2}, {"copper_ingot": 1})
_recipe("tin_ingot", "锡锭", 3.0, {"tin_powder": 2}, {"tin_ingot": 1})
_recipe("iron_ingot", "铁锭", 3.0, {"iron_powder": 2}, {"iron_ingot": 1}, tech="stone")

# 青铜
_recipe("bronze_ingot", "青铜锭", 4.0, {"copper_ingot": 2, "tin_ingot": 1},
        {"bronze_ingot": 2}, tech="bronze",
        desc="两份铜配一份锡,格雷式的青铜。")
_recipe("bronze_plate", "青铜板", 3.0, {"bronze_ingot": 1}, {"bronze_plate": 2},
        tech="bronze")
_recipe("bronze_parts", "青铜零件", 3.0, {"bronze_plate": 1},
        {"bronze_parts": 2}, tech="bronze")
_recipe("copper_wire", "铜线", 2.0, {"copper_ingot": 1}, {"copper_wire": 4},
        tech="bronze")
_recipe("bronze_shell", "青铜外壳", 5.0,
        {"bronze_plate": 2, "stone_brick": 1}, {"bronze_shell": 1},
        tech="bronze", desc="青铜板加石砖,就是蒸汽机器的外壳。")

# 钢铁
_recipe("steel_ingot", "钢锭", 6.0, {"iron_ingot": 2, "coke": 1},
        {"steel_ingot": 2}, tech="steel")
_recipe("steel_plate", "钢板", 3.0, {"steel_ingot": 1}, {"steel_plate": 1},
        tech="steel")
_recipe("steel_parts", "钢零件", 3.0, {"steel_plate": 1}, {"steel_parts": 2},
        tech="steel")
_recipe("steel_shell", "钢外壳", 6.0,
        {"steel_plate": 2, "stone_brick": 1}, {"steel_shell": 1}, tech="steel")

# LV
_recipe("circuit_lv", "LV电路", 6.0,
        {"copper_wire": 2, "redstone": 2, "bronze_plate": 1}, {"circuit_lv": 1},
        tech="lv", desc="第一块电路板,手搓的。")
_recipe("power_tool", "电动工具", 8.0,
        {"steel_parts": 2, "circuit_lv": 1, "copper_wire": 2},
        {"power_tool": 1}, tech="lv", desc="这一局的目标。")

# 采集(不需要机器,占一个调度槽)
HAND_RECIPES: dict[str, str] = {}
for _item in ("wood", "stone", "soil", "coal", "copper_ore", "tin_ore",
              "iron_ore", "redstone"):
    _rid = "gather_" + _item
    _recipe(_rid, "采集 " + item_name(_item), 1.5, {}, {_item: 1}, kind="hand")
    HAND_RECIPES[_item] = _rid

# 挖矿(矿机 / 蒸汽矿机共用)
MINE_RECIPE_IDS = []
for _item in ("stone", "coal", "copper_ore", "tin_ore", "iron_ore", "redstone"):
    _rid = "mine_" + _item
    _recipe(_rid, "开采 " + item_name(_item), 4.0, {}, {_item: 1}, kind="mine")
    MINE_RECIPE_IDS.append(_rid)

# 给产出物补一个中文名:配方名默认已经填好


# --------------------------------------------------------------------------
# 机器
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class MachineType:
    id: str
    name: str
    tech: str
    power: float
    cost: dict[str, int]
    recipes: tuple[str, ...]
    speed: float = 1.0
    desc: str = ""


MACHINE_LIST: list[MachineType] = []
MACHINES: dict[str, MachineType] = {}


def _machine(mid, name, tech, power, cost, recipes, speed=1.0, desc=""):
    mt = MachineType(mid, name, tech, float(power), dict(cost), tuple(recipes),
                     speed, desc)
    MACHINE_LIST.append(mt)
    MACHINES[mid] = mt
    return mt


_machine("workbench", "工作台", "stone", 0, {"wood": 4, "stone": 2},
         ("wood_parts", "stone_brick", "bronze_shell", "steel_shell"),
         desc="手动工厂:没有输入输出口,执行任务时从任务缓存取料。")
_machine("kiln", "窑炉", "stone", 0, {"stone_brick": 2, "wood": 2},
         ("red_brick",), desc="烧红砖。")
_machine("coke_oven", "焦炉", "stone", 0, {"stone_brick": 3, "wood": 2},
         ("coke",), desc="把煤炼成焦煤。")
_machine("crusher", "粉碎机", "stone", 0, {"stone_brick": 3, "wood_parts": 2},
         ("copper_powder", "tin_powder", "iron_powder"),
         desc="把矿石磨成粗粉。")
_machine("furnace", "熔炉", "stone", 0, {"stone_brick": 4, "red_brick": 2},
         ("copper_ingot", "tin_ingot", "iron_ingot", "bronze_ingot"),
         desc="粗粉炼成锭。")
_machine("drill", "矿机", "stone", 0, {"stone_brick": 3, "wood_parts": 2},
         tuple(MINE_RECIPE_IDS), speed=1.0, desc="手动矿机,产量低。")
_machine("press", "压板机", "bronze", 0,
         {"bronze_ingot": 2, "stone_brick": 3},
         ("bronze_plate", "bronze_parts", "steel_plate", "steel_parts",
          "copper_wire"), desc="把锭压成板、零件与线。")
_machine("pump", "水泵", "bronze", 0, {"wood_parts": 2, "wood": 2}, (),
         desc="前期唯一水源;只要建好就持续抽水。")
_machine("boiler", "青铜锅炉", "steam", 0, {"bronze_shell": 1, "redstone": 2},
         (), desc="烧焦煤把水变成蒸汽。")
_machine("steam_engine", "蒸汽机", "steam", 0,
         {"bronze_shell": 2, "bronze_parts": 2, "copper_wire": 4}, (),
         desc="蒸汽变成电,每台 8 kW。")
_machine("steam_drill", "蒸汽矿机", "steam", 3,
         {"bronze_shell": 1, "bronze_parts": 3},
         tuple(MINE_RECIPE_IDS), speed=2.4, desc="要电的矿机,快得多。")
_machine("blast_furnace", "高炉", "steel", 0,
         {"stone_brick": 8, "red_brick": 4}, ("steel_ingot",),
         desc="铁加焦煤炼钢。")
_machine("circuit_table", "电路装配台", "lv", 4,
         {"bronze_shell": 1, "steel_parts": 2, "copper_wire": 4},
         ("circuit_lv",), desc="手搓 LV 电路。")
_machine("lv_assembler", "LV装配台", "lv", 5,
         {"steel_shell": 1, "circuit_lv": 1, "copper_wire": 4},
         ("power_tool",), desc="组装第一件电动工具。")

MACHINE_RECIPES = {m.id: list(m.recipes) for m in MACHINE_LIST}


@dataclass(frozen=True)
class Upgrade:
    id: str
    name: str
    tech: str
    cost: dict[str, int]
    desc: str
    max_count: int


UPGRADES: dict[str, Upgrade] = {
    "conveyor": Upgrade(
        "conveyor", "传送带", "stone", {"wood_parts": 2, "stone_brick": 2},
        "物品吞吐 +3。代理直连仓库之后,传送带负责回答『吞吐』。", 8),
    "pipe": Upgrade(
        "pipe", "管道", "bronze", {"wood_parts": 2, "bronze_plate": 1},
        "流体吞吐 +2。蒸汽只能走管道,调度器不运流体。", 8),
    "desk": Upgrade(
        "desk", "调度台", "bronze",
        {"bronze_shell": 1, "copper_wire": 2},
        "并行任务 +1(最多 +4)。调度器一次能盯几条任务。", 4),
    "group": Upgrade(
        "group", "组控中心", "lv",
        {"steel_shell": 1, "circuit_lv": 2, "copper_wire": 4},
        "把同一配方的多台机器编成『组』,一条任务最多同时上 3 台机器。", 1),
}


# --------------------------------------------------------------------------
# 科技
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Tech:
    id: str
    name: str
    era: str
    desc: str
    requirement: str


TECHS: list[Tech] = [
    Tech("stone", "石器工坊", "石器", "工作台、窑炉、焦炉、矿机与石制加工。",
         "开局自带。"),
    Tech("bronze", "青铜冶炼", "青铜", "粉碎、熔炼、压板与青铜机器。",
         "已产出铜锭 1 与锡锭 1。"),
    Tech("steam", "蒸汽动力", "蒸汽", "水泵、锅炉、蒸汽机与蒸汽矿机。",
         "已产出青铜锭 4,并建造压板机。"),
    Tech("steel", "钢铁", "钢铁", "高炉、钢锭与钢零件。",
         "已产出青铜外壳 1,并建造青铜锅炉。"),
    Tech("lv", "LV 电路", "LV", "电路装配台、LV 装配台与电动工具。",
         "已产出钢锭 2,并建造高炉。"),
]
TECH_ORDER = [t.id for t in TECHS]
TECH_NAME = {t.id: t.name for t in TECHS}
TECH_ERA = {t.id: t.era for t in TECHS}


def tech_condition(tech_id: str, game) -> bool:
    """科技解锁条件(用 Game 的 produced / 机器数量判断)。"""
    if tech_id == "stone":
        return True
    if tech_id == "bronze":
        return (game.produced.get("copper_ingot", 0) >= 1
                and game.produced.get("tin_ingot", 0) >= 1)
    if tech_id == "steam":
        return (game.produced.get("bronze_ingot", 0) >= 4
                and game.built_count("press") >= 1)
    if tech_id == "steel":
        return (game.produced.get("bronze_shell", 0) >= 1
                and game.built_count("boiler") >= 1)
    if tech_id == "lv":
        return (game.produced.get("steel_ingot", 0) >= 2
                and game.built_count("blast_furnace") >= 1)
    return False


# --------------------------------------------------------------------------
# 目标链(新手引导 + 通关条件)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Objective:
    id: str
    text: str
    hint: str
    check: Callable[[object], bool]


def _produced(item: str, n: int):
    return lambda g: g.produced.get(item, 0) >= n


def _built(mach: str, n: int = 1):
    return lambda g: g.built_count(mach) >= n


def _upgrade(uid: str, n: int = 1):
    return lambda g: g.upgrades.get(uid, 0) >= n


OBJECTIVES: list[Objective] = [
    Objective("gather_wood", "采集 原木 4", "F3 任务 → 采集 原木,选 5 个。",
             _produced("wood", 4)),
    Objective("gather_stone", "采集 原石 6", "采集原石,为石砖和机器做准备。",
             _produced("stone", 6)),
    Objective("workbench", "建造 工作台", "F2 建造 → 工作台。它是手动工厂。",
             _built("workbench")),
    Objective("stone_brick", "制作 石砖 2", "任务 → 石砖,工作台执行。",
             _produced("stone_brick", 2)),
    Objective("kiln", "建造 窑炉", "窑炉用来烧红砖。", _built("kiln")),
    Objective("red_brick", "制作 红砖 2", "任务 → 红砖,窑炉执行。",
             _produced("red_brick", 2)),
    Objective("coke_oven", "建造 焦炉", "焦炉把煤炼成焦煤。", _built("coke_oven")),
    Objective("drill", "建造 矿机", "矿机可以自动挖矿,减少手搓。",
             _built("drill")),
    Objective("copper_ore", "获得 铜矿 3", "手采或矿机开采铜矿。",
             _produced("copper_ore", 3)),
    Objective("crusher", "建造 粉碎机", "矿石要先磨成粗粉。", _built("crusher")),
    Objective("furnace", "建造 熔炉", "粗粉在熔炉里炼成锭。", _built("furnace")),
    Objective("copper_ingot", "生产 铜锭 2", "铜矿 → 粗铜粉 → 铜锭。",
             _produced("copper_ingot", 2)),
    Objective("tin_ore", "获得 锡矿 2", "锡是青铜的另一半。",
             _produced("tin_ore", 2)),
    Objective("tin_ingot", "生产 锡锭 2", "锡矿 → 粗锡粉 → 锡锭。",
             _produced("tin_ingot", 2)),
    Objective("bronze_ingot", "生产 青铜锭 2", "2 铜锭 + 1 锡锭 → 2 青铜锭。",
             _produced("bronze_ingot", 2)),
    Objective("press", "建造 压板机", "压板机把青铜锭压成板。",
             _built("press")),
    Objective("bronze_plate", "制作 青铜板 2", "任务 → 青铜板。",
             _produced("bronze_plate", 2)),
    Objective("pump", "建造 水泵", "水泵持续产水,蒸汽需要它。",
             _built("pump")),
    Objective("bronze_shell", "制作 青铜外壳 1", "青铜板 2 + 石砖 1。",
             _produced("bronze_shell", 1)),
    Objective("boiler", "建造 青铜锅炉", "锅炉把水烧成蒸汽。",
             _built("boiler")),
    Objective("steam_engine", "建造 蒸汽机", "蒸汽机把蒸汽变成电。",
             _built("steam_engine")),
    Objective("pipe", "建造 管道", "流体吞吐不够时,蒸汽会堵住。",
             _upgrade("pipe")),
    Objective("steam_drill", "建造 蒸汽矿机", "要电,但比手动矿机快得多。",
             _built("steam_drill")),
    Objective("blast_furnace", "建造 高炉", "高炉是钢铁的门。",
             _built("blast_furnace")),
    Objective("steel_ingot", "生产 钢锭 2", "铁锭 2 + 焦煤 1。",
             _produced("steel_ingot", 2)),
    Objective("circuit_table", "建造 电路装配台", "LV 电路的产房。",
             _built("circuit_table")),
    Objective("circuit_lv", "制作 LV电路 1", "铜线 2 + 红石 2 + 青铜板 1。",
             _produced("circuit_lv", 1)),
    Objective("lv_assembler", "建造 LV装配台", "最后一步的机器。",
             _built("lv_assembler")),
    Objective("group", "建造 组控中心", "把多台机器编成组,一条任务并行多台。",
             _upgrade("group")),
    Objective("power_tool", "生产 电动工具 1", "钢零件 2 + LV电路 1 + 铜线 2。",
             _produced("power_tool", 1)),
]
OBJECTIVE_BY_ID = {o.id: o for o in OBJECTIVES}
