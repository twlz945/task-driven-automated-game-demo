"""自动游玩:按目标链把一局从空厂区推到电动工具。

这不是"作弊"测试:它只用玩家能用的操作 —— 派任务、建造、设代理 —— 通过
`ensure()` 递归补齐缺料,并在需要时等待任务完成。它同时是平衡与死锁的探针。
"""

import unittest

from game import data
from game.sim import Game, MACHINES, MACHINE_RECIPES, RECIPES
from game.sim import MACHINE_LIST


class Bot:
    def __init__(self):
        self.g = Game()
        self.steps = 0
        self.log = []

    # -- 推进 -------------------------------------------------------------
    def wait_seconds(self, seconds, until=None):
        for _ in range(int(seconds)):
            if until is not None and until():
                return True
            self.g.step(1.0)
            self.steps += 1
        return until() if until is not None else True

    def wait_task(self, task, limit=900):
        for _ in range(limit):
            if task.done or task not in self.g.tasks:
                return True
            self.g.step(1.0)
            self.steps += 1
        return False

    # -- 机器/升级 --------------------------------------------------------
    def ensure_machine(self, mid):
        if self.g.built_count(mid) >= 1:
            return
        mt = MACHINES[mid]
        if mt.tech not in self.g.techs:
            raise RuntimeError("机器 %s 需要科技 %s" % (mid, mt.tech))
        for item, qty in mt.cost.items():
            self.ensure(item, qty)
        ok, msg = self.g.build("machine", mid)
        if not ok:
            raise RuntimeError("建 %s 失败:%s" % (mid, msg))
        self.log.append("建 %s" % mt.name)

    def ensure_upgrade(self, uid):
        up = data.UPGRADES[uid]
        if self.g.upgrades.get(uid, 0) >= 1:
            return
        if up.tech not in self.g.techs:
            raise RuntimeError("设施 %s 需要科技 %s" % (uid, up.tech))
        for item, qty in up.cost.items():
            self.ensure(item, qty)
        ok, msg = self.g.build("upgrade", uid)
        if not ok:
            raise RuntimeError("建 %s 失败:%s" % (uid, msg))
        self.log.append("建 %s" % up.name)

    # -- 物品 -------------------------------------------------------------
    def _recipes_for(self, item):
        return [r for r in data.RECIPES.values() if r.out_item == item]

    def _machine_for(self, recipe):
        for mt in MACHINE_LIST:
            if recipe.id in MACHINE_RECIPES[mt.id]:
                return mt
        return None

    def gather(self, item, qty):
        need = int(qty) - self.g.warehouse.get(item, 0)
        if need <= 0:
            return
        rid = data.HAND_RECIPES[item]
        task, msg = self.g.add_task(rid, need)
        if task is None:
            raise RuntimeError("派采集失败:%s" % msg)
        if not self.wait_task(task):
            raise RuntimeError("采集超时:%s 状态=%s" % (item, task.status))

    def craft(self, recipe, qty, mt):
        self.ensure_machine(mt.id)
        batches = max(1, -(-int(qty) // recipe.out_qty))
        for item, need in recipe.inputs.items():
            self.ensure(item, need * batches)
        task, msg = self.g.add_task(recipe.id, int(qty))
        if task is None:
            raise RuntimeError("派任务失败:%s" % msg)
        if not self.wait_task(task):
            raise RuntimeError("任务超时:%s 状态=%s 仓库=%s"
                               % (recipe.name, task.status,
                                  dict(self.g.warehouse)))

    def ensure(self, item, qty):
        qty = int(qty)
        have = self.g.warehouse.get(item, 0)
        if have >= qty:
            return
        need = qty - have
        if item in data.RAW_ITEMS:
            self.gather(item, need)
            return
        candidates = self._recipes_for(item)
        if not candidates:
            raise RuntimeError("没有配方能生产 %s" % item)
        candidates.sort(key=lambda r: 0 if r.tech in self.g.techs else 1)
        recipe = candidates[0]
        if recipe.tech not in self.g.techs:
            raise RuntimeError("生产 %s 需要科技 %s(已有 %s)"
                               % (item, recipe.tech, self.g.techs))
        mt = self._machine_for(recipe)
        if mt is None:
            raise RuntimeError("没有机器会做 %s" % item)
        self.craft(recipe, need, mt)

    # -- 状态 -------------------------------------------------------------
    def snapshot(self):
        return {
            "steps": self.steps,
            "time": self.g.clock_text(),
            "techs": list(self.g.techs),
            "warehouse": {k: v for k, v in self.g.warehouse.items() if v},
            "tasks": [(t.title, t.remaining, t.status) for t in self.g.tasks],
        }


class TestPlaythrough(unittest.TestCase):
    def test_full_run_to_lv(self):
        b = Bot()
        g = b.g

        # 石器:工作台 → 窑炉 → 焦炉 → 矿机 → 粉碎机 → 熔炉
        b.ensure_machine("workbench")
        b.ensure("stone_brick", 2)
        b.ensure_machine("kiln")
        b.ensure("red_brick", 2)
        b.ensure_machine("coke_oven")
        b.ensure("wood_parts", 2)
        b.ensure("stone_brick", 3)
        b.ensure_machine("drill")
        b.ensure_machine("crusher")
        b.ensure_machine("furnace")
        self.assertIn("stone", g.techs)

        # 青铜:铜/锡 → 青铜 → 压板机
        b.ensure("copper_ingot", 2)
        b.ensure("tin_ingot", 2)
        self.assertIn("bronze", g.techs)
        b.ensure("bronze_ingot", 2)
        b.ensure_machine("press")
        b.ensure("bronze_ingot", 4)          # 蒸汽科技门槛
        self.assertIn("steam", g.techs)

        # 蒸汽:水泵 → 锅炉 → 蒸汽机 → 管道 → 蒸汽矿机
        b.ensure_machine("pump")
        b.ensure_machine("boiler")
        b.ensure_machine("steam_engine")
        b.ensure_upgrade("pipe")
        b.ensure_machine("steam_drill")
        b.ensure("coke", 100)                 # 锅炉燃料
        self.assertTrue(any(m.job is not None or m.type_id == "steam_engine"
                            for m in g.machines))

        # 钢铁:高炉 → 钢
        b.ensure_machine("blast_furnace")
        b.ensure("steel_ingot", 2)
        self.assertIn("steel", g.techs)

        # LV:电路装配台 → LV电路 → LV装配台 → 组控中心
        b.ensure_machine("circuit_table")
        b.ensure("circuit_lv", 1)
        b.ensure_machine("lv_assembler")
        b.ensure_upgrade("group")
        self.assertIn("lv", g.techs)

        # 终点
        b.ensure("power_tool", 1)
        self.assertTrue(g.victory, "没有触发胜利: %s" % b.snapshot())
        self.assertIn("power_tool", g.produced)

        # 目标链应基本走完(至少 26 个)
        self.assertGreaterEqual(len(g.objectives_done), 26, b.snapshot())
        # 时间要有上限,避免"能通但要跑一天"
        self.assertLess(g.time, 6 * 3600, b.snapshot())


if __name__ == "__main__":
    unittest.main()
