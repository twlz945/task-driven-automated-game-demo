import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from game.tui_boot import ensure_tui

ensure_tui()

import tui  # noqa: E402
from tui.input import KeyEvent  # noqa: E402

from game import data  # noqa: E402
from game.sim import Game  # noqa: E402
from game.ui import UI  # noqa: E402


def press(app, *names):
    for name in names:
        if len(name) == 1:
            ev = KeyEvent("char", name)
        else:
            ev = KeyEvent(name)
        app._dispatch_key(ev)


class Harness:
    def __init__(self, width=120, height=36, game=None):
        self.ui = UI(game or Game(), save_path=None)
        self.app = tui.App(self.ui.view, min_size=(100, 30))
        self.ui.attach(self.app)
        self.app.focus_id = "tasks"
        self.w, self.h = width, height
        self.screen = tui.Screen(width, height)
        self.draw()

    def draw(self):
        self.app._draw(self.screen, tui.Renderer(lambda data: None))
        return tui.screen_to_text(self.screen)

    def text(self):
        return tui.screen_to_text(self.screen)


class TestRender(unittest.TestCase):
    def test_main_panels_are_visible(self):
        h = Harness()
        text = h.text()
        for want in ("仓库", "任务队列", "机器", "目标", "日志", "格雷风工厂",
                     "F3任务"):
            self.assertIn(want, text)

    def test_small_window_still_renders(self):
        h = Harness(width=100, height=30)
        text = h.text()
        self.assertIn("仓库", text)
        self.assertIn("F1帮助", text)

    def test_modal_fits_small_window(self):
        h = Harness(width=100, height=30)
        h.ui.open_build()
        h.draw()
        text = h.text()
        self.assertIn("建造", text)
        self.assertIn("Esc 关闭", text)
        self.assertEqual(len(text.splitlines()), 30)

    def test_dump_matches_render_once(self):
        game = Game()
        ui = UI(game, save_path=None)
        screen, _ = tui.render_once(ui.view, 120, 36, focus="tasks")
        self.assertIn("任务队列", tui.screen_to_text(screen))


class TestTaskFlow(unittest.TestCase):
    def test_f3_opens_task_menu(self):
        h = Harness()
        press(h.app, "f3")
        h.draw()
        self.assertIsNotNone(h.ui.modal)
        text = h.text()
        self.assertIn("派任务", text)
        self.assertIn("采集 原木", text)

    def test_create_gather_task_from_menus(self):
        h = Harness()
        press(h.app, "f3")
        h.draw()
        press(h.app, "enter")          # 选采集原木
        h.draw()
        self.assertEqual(h.ui.modal.kind, "qty")
        press(h.app, "enter")          # 选 1 个
        h.draw()
        self.assertIsNone(h.ui.modal)
        self.assertEqual(len(h.ui.g.tasks), 1)
        self.assertEqual(h.ui.g.tasks[0].recipe_id, "gather_wood")
        self.assertEqual(h.ui.g.tasks[0].total, 1)

    def test_repeat_toggle(self):
        h = Harness()
        press(h.app, "f3")
        h.draw()
        press(h.app, "enter")
        h.draw()
        press(h.app, "r")
        h.draw()
        self.assertTrue(h.ui.qty_repeat)
        press(h.app, "enter")
        h.draw()
        self.assertTrue(h.ui.g.tasks[0].repeat)

    def test_escape_closes_modal_and_restores_focus(self):
        h = Harness()
        press(h.app, "f3")
        h.draw()
        press(h.app, "esc")
        h.draw()
        self.assertIsNone(h.ui.modal)
        self.assertEqual(h.app.focus_id, "tasks")


class TestBuildFlow(unittest.TestCase):
    def test_build_workbench(self):
        game = Game()
        game.warehouse["wood"] = 4
        game.warehouse["stone"] = 2
        h = Harness(game=game)
        press(h.app, "f2")
        h.draw()
        self.assertIn("建造", h.text())
        press(h.app, "enter")          # 工作台是列表第一项
        h.draw()
        self.assertEqual(game.built_count("workbench"), 1)
        self.assertIsNone(h.ui.modal)

    def test_build_without_materials_keeps_modal(self):
        h = Harness()
        press(h.app, "f2")
        h.draw()
        press(h.app, "enter")
        h.draw()
        self.assertIsNotNone(h.ui.modal)
        self.assertIn("缺", h.ui.modal.hint)


class TestAgentFlow(unittest.TestCase):
    def test_set_passive_agent_on_workbench(self):
        game = Game()
        game.warehouse["wood"] = 4
        game.warehouse["stone"] = 2
        game.build("machine", "workbench")
        h = Harness(game=game)
        h.app.focus_id = "machines"
        h.draw()
        press(h.app, "enter")
        h.draw()
        self.assertIn("代理", h.ui.modal.title)
        press(h.app, "down", "enter")   # 被动代理(未设配方 → 配方列表)
        h.draw()
        self.assertIn("配方", h.ui.modal.title)
        press(h.app, "enter")           # 木零件
        h.draw()
        m = game.machines[0]
        self.assertEqual(m.mode, "passive")
        self.assertEqual(m.recipe_id, "wood_parts")

    def test_utility_machine_shows_info(self):
        game = Game()
        game.techs.extend(["bronze", "steam"])
        game.warehouse.update({"wood_parts": 2, "wood": 2})
        game.build("machine", "pump")
        h = Harness(game=game)
        h.app.focus_id = "machines"
        h.draw()
        press(h.app, "enter")
        h.draw()
        self.assertEqual(h.ui.modal.kind, "text")
        self.assertIn("公共设施", h.text())


class TestPauseAndSave(unittest.TestCase):
    def test_space_pauses(self):
        h = Harness()
        t0 = h.ui.g.time
        h.ui.on_tick(1.0)
        self.assertGreater(h.ui.g.time, t0)
        press(h.app, " ")
        self.assertTrue(h.ui.paused)
        t1 = h.ui.g.time
        h.ui.on_tick(1.0)
        self.assertEqual(h.ui.g.time, t1)

    def test_modal_pauses_game(self):
        h = Harness()
        h.ui.open_help()
        t0 = h.ui.g.time
        h.ui.on_tick(1.0)
        self.assertEqual(h.ui.g.time, t0)

    def test_delete_cancels_task(self):
        h = Harness()
        h.ui.g.add_task("gather_wood", 10)
        h.draw()
        press(h.app, "delete")
        self.assertEqual(len(h.ui.g.tasks), 0)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "save.json")
            game = Game()
            game.warehouse["wood"] = 3
            ui = UI(game, save_path=path)
            ui.save()
            self.assertTrue(os.path.exists(path))
            ui.g.warehouse["wood"] = 0
            ui.load()
            self.assertEqual(ui.g.warehouse["wood"], 3)

    def test_load_missing_file_logs_error(self):
        with tempfile.TemporaryDirectory() as td:
            ui = UI(Game(), save_path=os.path.join(td, "nope.json"))
            ui.load()
            self.assertIn("读档失败", ui.log[-1])


class TestRealtime(unittest.TestCase):
    def test_ticks_advance_the_factory(self):
        h = Harness()
        h.ui.g.add_task("gather_wood", 2)
        for _ in range(30):
            h.ui.on_tick(0.2)
            h.draw()
        self.assertGreaterEqual(h.ui.g.produced.get("wood", 0), 2)

    def test_random_keys_never_crash(self):
        h = Harness(110, 32)
        rng = random.Random(42)
        keys = ["up", "down", "left", "right", "enter", "esc", "tab",
                "btab", "f1", "f2", "f3", "f4", "f5", "f6", "f7",
                "pgup", "pgdn", "home", "end", " ", "d", "r"]
        for i in range(400):
            key = rng.choice(keys)
            press(h.app, key)
            if i % 2 == 0:
                h.draw()
            h.ui.on_tick(0.2)
        self.assertIsNotNone(h.ui.g)
        # 收尾:关掉所有弹窗后仍能正常渲染
        h.ui.close_modal()
        h.draw()
        self.assertIn("任务队列", h.text())


class TestVendoredTui(unittest.TestCase):
    def test_game_uses_the_vendored_copy(self):
        root = Path(__file__).resolve().parent.parent
        pkg = (root / "vendor" / "tui").resolve()
        self.assertTrue((pkg / "__init__.py").is_file())
        self.assertEqual(tui.__version__, "0.2.0")
        self.assertEqual(Path(tui.__file__).resolve().parent, pkg)

    def test_entry_detection_accepts_package_dir_and_root(self):
        from game import tui_boot

        root = Path(__file__).resolve().parent.parent
        self.assertEqual(
            Path(tui_boot._entry_for(root / "vendor" / "tui")).resolve(),
            (root / "vendor").resolve())
        self.assertEqual(
            Path(tui_boot._entry_for(root / "vendor")).resolve(),
            (root / "vendor").resolve())


class TestStandalone(unittest.TestCase):
    def test_runs_from_a_copied_game_directory_only(self):
        """把 main/game/vendor 拷到没有同级 tui 的目录,仍能无头启动。"""
        root = Path(__file__).resolve().parent.parent
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        with tempfile.TemporaryDirectory() as td:
            dst = Path(td) / "game_only"
            dst.mkdir()
            shutil.copy2(root / "main.py", dst / "main.py")
            shutil.copytree(root / "game", dst / "game", ignore=ignore)
            shutil.copytree(root / "vendor", dst / "vendor", ignore=ignore)
            out = subprocess.run(
                [sys.executable, "main.py", "--dump", "--new", "--no-save",
                 "--width", "100", "--height", "30"],
                cwd=dst, capture_output=True, timeout=60)
        self.assertEqual(out.returncode, 0,
                         out.stderr.decode("utf-8", "replace"))
        self.assertIn("格雷风工厂", out.stdout.decode("utf-8"))


class TestCLI(unittest.TestCase):
    def test_dump_subprocess(self):
        root = Path(__file__).resolve().parent.parent
        out = subprocess.run(
            [sys.executable, "main.py", "--dump", "--no-save", "--new",
             "--width", "100", "--height", "30"],
            cwd=root, capture_output=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr.decode("utf-8", "replace"))
        text = out.stdout.decode("utf-8")
        self.assertIn("格雷风工厂", text)
        self.assertIn("任务队列", text)
        self.assertIn("仓库", text)

    def test_non_tty_run_is_refused(self):
        root = Path(__file__).resolve().parent.parent
        out = subprocess.run(
            [sys.executable, "main.py", "--no-save", "--new"],
            cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=30)
        self.assertEqual(out.returncode, 2)
        text = ""
        for enc in ("utf-8", "gbk"):
            text = out.stderr.decode(enc, "replace")
            if "真实终端" in text:
                break
        self.assertIn("真实终端", text)


# --------------------------------------------------------------------------
# 主循环集成:伪造终端与输入线程,真实跑一次 App.run
# --------------------------------------------------------------------------

class _FakeTerminal:
    def __init__(self):
        self.chunks = []
        self.restored = False

    def setup(self):
        pass

    def restore(self):
        self.restored = True

    def write(self, data):
        self.chunks.append(data)

    def size(self):
        return (120, 36)


class _FakeInput:
    def __init__(self, q):
        self.q = q

    def start(self):
        def send():
            time.sleep(0.15)
            self.q.put(KeyEvent("f2"))     # 打开建造菜单
            time.sleep(0.35)
            self.q.put(KeyEvent("esc"))
            time.sleep(0.35)
            self.q.put(KeyEvent("ctrl+q"))

        threading.Thread(target=send, daemon=True).start()


class _FakeStdin:
    def isatty(self):
        return True


class TestAppLoop(unittest.TestCase):
    def test_run_loop_starts_ticks_and_restores_terminal(self):
        ui = UI(Game(), save_path=None)
        app = tui.App(ui.view, tick=0.2, min_size=(100, 30))
        ui.attach(app)
        app.focus_id = "tasks"
        term = _FakeTerminal()
        with mock.patch("tui.app.Terminal", return_value=term), \
                mock.patch("tui.app.InputThread", _FakeInput), \
                mock.patch("tui.app.sys.stdin", _FakeStdin()):
            app.run()
        self.assertTrue(term.restored)
        self.assertTrue(term.chunks, "没有任何渲染输出")
        self.assertGreater(ui.g.time, 0.0, "on_tick 没有推进游戏")
        self.assertIsNone(ui.modal)


if __name__ == "__main__":
    unittest.main()
