"""格雷风工厂 · 终端实时管理游戏。

    python main.py                 # 玩(默认读取 save.json)
    python main.py --new           # 开新档
    python main.py --dump          # 无头渲染一帧(不需要真终端)
    python main.py --dump --advance 600   # 先推进 600 秒再渲染
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from game.tui_boot import ensure_tui  # noqa: E402

try:
    ensure_tui()
except ImportError as exc:
    print("无法加载 tui 库:%s" % exc, file=sys.stderr)
    print("请把 tui 工程放在同级目录,或设置环境变量 TUI_PATH。",
          file=sys.stderr)
    raise SystemExit(2)

import tui  # noqa: E402

from game.sim import Game, SaveError, load_save  # noqa: E402
from game.ui import UI  # noqa: E402

DEFAULT_SAVE = str(ROOT / "save.json")


def _load_or_new(path: str, new: bool):
    if not new and os.path.exists(path):
        try:
            return load_save(path), "已读取存档:%s" % path
        except (SaveError, OSError, ValueError) as exc:
            return Game(), "存档读取失败(%s),已开新档" % exc
    return Game(), "新的一局。先派采集任务,再建工作台。"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="格雷风工厂 · 终端实时管理游戏")
    parser.add_argument("--new", action="store_true", help="忽略存档,开新档")
    parser.add_argument("--save", default=DEFAULT_SAVE, help="存档路径")
    parser.add_argument("--no-save", action="store_true", help="退出时不存档")
    parser.add_argument("--dump", action="store_true",
                        help="无头渲染一帧文本后退出")
    parser.add_argument("--width", type=int, default=120, help="dump 宽度")
    parser.add_argument("--height", type=int, default=36, help="dump 高度")
    parser.add_argument("--advance", type=int, default=0,
                        help="dump 前先推进多少游戏秒")
    parser.add_argument("--speed", type=float, default=1.0,
                        help="游戏速度(现实 1 秒 = N 游戏秒)")
    args = parser.parse_args(argv)

    game, message = _load_or_new(args.save, args.new)
    ui = UI(game, save_path=None if args.no_save else args.save,
            speed=args.speed)
    ui.log.append("[系统] " + message)

    if args.dump:
        for _ in range(max(0, args.advance)):
            game.step(1.0)
        ui._drain()
        screen, _ = tui.render_once(ui.view, args.width, args.height,
                                    focus="tasks")
        text = tui.screen_to_text(screen)
        sys.stdout.buffer.write((text + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
        return 0

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("当前不是真实终端(stdin/stdout 不是控制台),无法交互。",
              file=sys.stderr)
        print("请在 Windows Terminal / cmd / PowerShell 窗口里运行;"
              "或用 python main.py --dump 预览界面。", file=sys.stderr)
        return 2

    app = tui.App(ui.view, tick=0.2, min_size=(100, 30))
    ui.attach(app)
    app.focus_id = "tasks"
    ran = False
    try:
        app.run()
        ran = True
    except RuntimeError as exc:
        print("无法进入交互界面:%s" % exc, file=sys.stderr)
        print("可以在普通终端里运行,或用无头预览:python main.py --dump",
              file=sys.stderr)
        return 2
    finally:
        if ran and not args.no_save:
            ui.save(quiet=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
