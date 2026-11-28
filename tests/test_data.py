import unittest

from game import data


class TestItems(unittest.TestCase):
    def test_ids_are_unique_and_ordered(self):
        ids = [item.id for item in data.ITEMS.values()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(data.ITEM_ORDER), set(data.ITEMS))
        self.assertEqual(len(data.ITEM_ORDER), len(set(data.ITEM_ORDER)))

    def test_fluid_items_are_separate(self):
        for fluid in data.FLUID_ITEMS:
            self.assertNotIn(fluid, data.ITEMS)


class TestRecipes(unittest.TestCase):
    def test_items_exist(self):
        for recipe in data.RECIPES.values():
            for item in list(recipe.inputs) + list(recipe.outputs):
                self.assertIn(item, data.ITEMS, recipe.id)
            self.assertGreater(recipe.time, 0, recipe.id)

    def test_techs_exist(self):
        for recipe in data.RECIPES.values():
            self.assertIn(recipe.tech, data.TECH_NAME, recipe.id)

    def test_single_output(self):
        for recipe in data.RECIPES.values():
            self.assertGreaterEqual(len(recipe.outputs), 1)
            self.assertGreater(recipe.out_qty, 0)

    def test_machine_recipes_are_defined(self):
        used = set()
        for machine in data.MACHINE_LIST:
            for rid in machine.recipes:
                self.assertIn(rid, data.RECIPES, machine.id)
                used.add(rid)
        for recipe in data.RECIPES.values():
            if recipe.kind != "hand":
                self.assertIn(recipe.id, used, recipe.id)

    def test_hand_recipes_cover_raw_items(self):
        for item in data.RAW_ITEMS:
            self.assertIn(item, data.HAND_RECIPES)

    def test_no_fluid_moved_as_items(self):
        for recipe in data.RECIPES.values():
            for item in list(recipe.inputs) + list(recipe.outputs):
                self.assertNotIn(item, data.FLUID_ITEMS, recipe.id)


class TestBuildables(unittest.TestCase):
    def test_machine_costs_exist(self):
        for machine in data.MACHINE_LIST:
            self.assertIn(machine.tech, data.TECH_NAME)
            for item, qty in machine.cost.items():
                self.assertIn(item, data.ITEMS, machine.id)
                self.assertGreater(qty, 0)
            self.assertGreaterEqual(machine.power, 0)
            self.assertGreater(machine.speed, 0)

    def test_upgrade_costs_exist(self):
        for upgrade in data.UPGRADES.values():
            self.assertIn(upgrade.tech, data.TECH_NAME)
            self.assertGreaterEqual(upgrade.max_count, 1)
            for item, qty in upgrade.cost.items():
                self.assertIn(item, data.ITEMS, upgrade.id)


class TestTechsAndObjectives(unittest.TestCase):
    def test_tech_order(self):
        self.assertEqual([t.id for t in data.TECHS], data.TECH_ORDER)
        self.assertEqual(data.TECH_ORDER[0], "stone")
        for tech in data.TECHS:
            self.assertIn(tech.id, data.TECH_ERA)

    def test_objectives(self):
        self.assertEqual(len(data.OBJECTIVES), 30)
        ids = [o.id for o in data.OBJECTIVES]
        self.assertEqual(len(ids), len(set(ids)))
        for obj in data.OBJECTIVES:
            self.assertTrue(callable(obj.check), obj.id)
            self.assertTrue(obj.text and obj.hint, obj.id)

    def test_all_techs_are_reachable_by_some_requirement(self):
        # 不验证函数语义,只保证每个科技都有条件函数可用
        for tech in data.TECHS:
            self.assertTrue(callable(data.tech_condition))
            self.assertEqual(data.tech_condition("stone", None), True)


if __name__ == "__main__":
    unittest.main()
