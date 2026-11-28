import json
import os
import tempfile
import unittest

from game import data
from game.sim import Game, SaveError, load_save, write_save


def grant(g, **items):
    for item, qty in items.items():
        g.warehouse[item] += qty


def run(g, seconds, dt=1.0):
    steps = int(round(seconds / dt))
    for _ in range(steps):
        g.step(dt)


def build(g, ident, kind="machine"):
    ok, msg = g.build(kind, ident)
    assert ok, msg
    return msg


class TestNewGame(unittest.TestCase):
    def test_initial_state(self):
        g = Game()
        self.assertEqual(g.slots, 2)
        self.assertEqual(g.techs, ["stone"])
        self.assertEqual(len(g.machines), 0)
        self.assertEqual(sum(g.warehouse.values()), 0)
        self.assertFalse(g.victory)

    def test_cannot_build_without_materials(self):
        g = Game()
        ok, msg = g.build("machine", "workbench")
        self.assertFalse(ok)
        self.assertIn("缺", msg)
        self.assertEqual(len(g.machines), 0)

    def test_build_consumes_items(self):
        g = Game()
        grant(g, wood=4, stone=2)
        build(g, "workbench")
        self.assertEqual(g.warehouse["wood"], 0)
        self.assertEqual(g.warehouse["stone"], 0)
        self.assertEqual(g.built_count("workbench"), 1)


class TestHandGather(unittest.TestCase):
    def test_gather_task_finishes(self):
        g = Game()
        t, _ = g.add_task("gather_wood", 2)
        self.assertIsNotNone(t)
        run(g, 4)
        self.assertEqual(g.warehouse["wood"], 2)
        self.assertEqual(g.produced["wood"], 2)
        self.assertNotIn(t, g.tasks)
        self.assertEqual(g.stats["gathered"], 2)

    def test_slots_limit_parallel_tasks(self):
        g = Game()
        g.add_task("gather_wood", 5)
        g.add_task("gather_stone", 5)
        g.add_task("gather_soil", 5)
        g.step(0.1)
        assigned = [t for t in g.tasks if t.assigned]
        queued = [t for t in g.tasks if not t.assigned]
        self.assertEqual(len(assigned), 2)
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0].status, "排队")

    def test_repeat_task_keeps_going(self):
        g = Game()
        g.add_task("gather_wood", 1, repeat=True)
        run(g, 5)
        self.assertGreaterEqual(g.warehouse["wood"], 3)
        self.assertEqual(len(g.tasks), 1)


class TestScheduler(unittest.TestCase):
    def test_task_uses_idle_machine(self):
        g = Game()
        grant(g, wood=4, stone=8)  # 工作台 + 原料
        build(g, "workbench")
        grant(g, stone=4)
        g.add_task("stone_brick", 2)
        run(g, 8)
        self.assertGreaterEqual(g.warehouse["stone_brick"], 2)
        self.assertEqual(g.produced["stone_brick"], 2)

    def test_waiting_for_materials_then_runs(self):
        g = Game()
        grant(g, wood=4, stone=2)
        build(g, "workbench")
        g.add_task("stone_brick", 1)
        g.step(0.1)
        task = g.tasks[0]
        self.assertTrue(task.status.startswith("缺"), task.status)
        grant(g, stone=10)
        run(g, 5)
        self.assertEqual(g.produced["stone_brick"], 1)

    def test_task_without_machine_is_reported(self):
        g = Game()
        g.add_task("stone_brick", 1)          # 没有工作台
        # add_task 会拒绝: 没有机器
        self.assertEqual(len(g.tasks), 0)

    def test_cancel_refunds_reserved_inputs(self):
        g = Game()
        grant(g, stone_brick=4, red_brick=2)
        build(g, "furnace")
        grant(g, copper_powder=4)
        t, _ = g.add_task("copper_ingot", 1)
        g.step(1)
        self.assertLess(g.warehouse["copper_powder"], 4)
        self.assertTrue(g.cancel_task(t.id))
        self.assertEqual(g.warehouse["copper_powder"], 4)
        self.assertEqual(g.power_used, 0)

    def test_tech_gates_recipes(self):
        g = Game()
        grant(g, bronze_ingot=2, stone_brick=3)
        ok, msg = g.can_build("machine", "press")
        self.assertFalse(ok)
        self.assertIn("科技", msg)
        g.produced["copper_ingot"] = 1
        g.produced["tin_ingot"] = 1
        g.step(0.1)
        self.assertIn("bronze", g.techs)
        ok, _ = g.can_build("machine", "press")
        self.assertTrue(ok)
        build(g, "press")
        ok, _ = g.add_task("bronze_plate", 1)
        self.assertTrue(ok)


class TestAgents(unittest.TestCase):
    def test_passive_agent_runs_continuously(self):
        g = Game()
        grant(g, wood=4, stone=2)
        build(g, "workbench")
        m = g.machines[0]
        ok, _ = g.set_agent(m.uid, "passive", "stone_brick")
        self.assertTrue(ok)
        grant(g, stone=12)
        run(g, 12)
        self.assertGreaterEqual(g.produced["stone_brick"], 4)
        self.assertLess(g.warehouse["stone"], 12)

    def test_active_agent_feeds_task(self):
        g = Game()
        g.techs.append("bronze")
        grant(g, wood=4, stone=2)
        build(g, "workbench")
        grant(g, bronze_ingot=2, stone_brick=1)
        # 压板机成本足够
        grant(g, bronze_ingot=2, stone_brick=3)
        build(g, "press")
        press = [m for m in g.machines if m.type_id == "press"][0]
        g.set_agent(press.uid, "active", "bronze_plate")
        g.add_task("bronze_shell", 1)
        run(g, 30)
        self.assertEqual(g.produced["bronze_plate"], 2)
        self.assertEqual(g.produced["bronze_shell"], 1)

    def test_active_agent_idles_without_demand(self):
        g = Game()
        g.techs.append("bronze")
        grant(g, bronze_ingot=2, stone_brick=3)
        build(g, "press")
        press = g.machines[0]
        g.set_agent(press.uid, "active", "bronze_plate")
        run(g, 6)
        self.assertEqual(press.job, None)
        self.assertEqual(g.produced["bronze_plate"], 0)


class TestPowerAndFluids(unittest.TestCase):
    def _steam_factory(self):
        g = Game()
        for tech in ("bronze", "steam"):
            g.techs.append(tech)
        grant(g, wood_parts=2, wood=2)
        build(g, "pump")
        grant(g, bronze_shell=3, redstone=4, bronze_parts=2, copper_wire=4)
        build(g, "boiler")
        build(g, "steam_engine")
        grant(g, coke=20)
        return g

    def test_conveyor_and_pipe_raise_capacity(self):
        g = Game()
        grant(g, wood_parts=2, stone_brick=2)
        build(g, "conveyor", kind="upgrade")
        self.assertEqual(g.item_cap, 7.0)
        g.techs.append("bronze")
        grant(g, wood_parts=2, bronze_plate=1)
        build(g, "pipe", kind="upgrade")
        self.assertEqual(g.fluid_cap, 8.0)

    def test_powered_task_without_engine_reports_no_power(self):
        g = Game()
        for tech in ("bronze", "steam"):
            g.techs.append(tech)
        grant(g, wood_parts=2, wood=2)
        build(g, "pump")
        grant(g, bronze_shell=1, redstone=2)
        build(g, "boiler")
        grant(g, bronze_shell=1, bronze_parts=3)
        build(g, "steam_drill")
        t, _ = g.add_task("mine_copper_ore", 1)
        run(g, 5)
        self.assertEqual(t.status, "缺电")
        self.assertEqual(g.produced.get("copper_ore", 0), 0)

    def test_logistics_congestion_is_reported(self):
        g = Game()
        grant(g, wood=4, stone=2)
        build(g, "workbench")
        g.add_task("stone_brick", 1)
        grant(g, stone=10)
        g.item_credit = 0.0
        g.step(0.01)
        self.assertEqual(g.tasks[0].status, "物流拥堵")
        run(g, 5)
        self.assertEqual(g.produced.get("stone_brick", 0), 1)

    def test_water_and_steam_chain(self):
        g = self._steam_factory()
        run(g, 20)
        self.assertGreater(g.water, 0)
        self.assertGreater(g.steam, 0)

    def test_steam_drill_needs_power_and_mines(self):
        g = self._steam_factory()
        grant(g, bronze_shell=1, bronze_parts=3)
        build(g, "steam_drill")
        g.add_task("mine_copper_ore", 1)
        run(g, 40)
        self.assertGreaterEqual(g.produced["copper_ore"], 1)
        self.assertEqual(g.power_used, 0)          # 任务结束后电力释放


class TestGroup(unittest.TestCase):
    def test_group_runs_one_task_on_three_machines(self):
        g = Game()
        grant(g, stone_brick=12, red_brick=6)
        build(g, "furnace")
        build(g, "furnace")
        build(g, "furnace")
        g.upgrades["group"] = 1
        grant(g, copper_powder=40)
        t, _ = g.add_task("copper_ingot", 6)
        run(g, 2)
        running = [m for m in g.machines
                   if m.job is not None and m.job.task_id == t.id]
        self.assertEqual(len(running), 3)
        run(g, 20)
        self.assertGreaterEqual(g.produced["copper_ingot"], 6)


class TestSaveLoad(unittest.TestCase):
    def _played(self):
        g = Game()
        grant(g, wood=8, stone=6)
        build(g, "workbench")
        g.add_task("stone_brick", 2)
        run(g, 6)
        g.produced["copper_ingot"] = 1
        g.produced["tin_ingot"] = 1
        g.step(0.1)
        return g

    def test_roundtrip(self):
        g = self._played()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "save.json")
            write_save(g, path)
            g2 = load_save(path)
        self.assertEqual(g2.warehouse["stone_brick"], g.warehouse["stone_brick"])
        self.assertEqual(g2.techs, g.techs)
        self.assertEqual(len(g2.machines), len(g.machines))
        self.assertEqual(g2.time, g.time)
        self.assertEqual(g2.slots, g.slots)

    def test_loaded_game_keeps_running(self):
        g = self._played()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "save.json")
            write_save(g, path)
            g2 = load_save(path)
        g.add_task("gather_wood", 3)
        g2.add_task("gather_wood", 3)
        run(g, 6)
        run(g2, 6)
        self.assertEqual(g.warehouse["wood"], g2.warehouse["wood"])
        self.assertEqual(g.produced["stone_brick"], g2.produced["stone_brick"])

    def test_loaded_boiler_without_fuel_does_not_crash(self):
        g = Game()
        g.techs.extend(["bronze", "steam"])
        grant(g, wood_parts=2, wood=2)
        build(g, "pump")
        grant(g, bronze_shell=1, redstone=2)
        build(g, "boiler")
        run(g, 2)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "save.json")
            write_save(g, path)
            g2 = load_save(path)
        run(g2, 40)                    # 触发"锅炉没有焦煤"的告警路径
        self.assertGreaterEqual(g2.time, g.time)

    def test_bad_version_is_rejected(self):
        with self.assertRaises(SaveError):
            Game.from_dict({"version": 999})

    def test_unknown_machine_is_rejected(self):
        with self.assertRaises(SaveError):
            Game.from_dict({"version": 1,
                            "machines": [{"uid": 1, "type": "ufo"}]})

    def test_atomic_write_leaves_no_temp(self):
        g = Game()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "save.json")
            write_save(g, path)
            self.assertTrue(os.path.exists(path))
            self.assertEqual([n for n in os.listdir(td) if n.startswith(".save-")],
                             [])


if __name__ == "__main__":
    unittest.main()
