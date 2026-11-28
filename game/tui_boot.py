"""定位并加载 tui 库。

游戏工程自带一份打包好的 tui(``vendor/tui``),所以单目录即可运行:

    自动化游戏/
      vendor/tui/       <- 打包进来的运行时 tui 0.2.0
      game/tui_boot.py

查找顺序:

1. 环境变量 ``TUI_PATH``(可以是包含 ``tui/`` 的工程根,也可以是 ``tui/`` 包目录)
2. ``vendor/tui``(打包副本,优先,保证游戏自包含)
3. ``vendor``(如果 vendor 下直接是 tui 工程根)
4. 同级 ``../tui``(开发时的原库,便于边改边测)
5. 已安装的 ``tui`` 包

只有全部找不到才抛 ImportError。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _candidates():
    env = os.environ.get("TUI_PATH")
    if env:
        yield Path(env)
    root = Path(__file__).resolve().parent.parent
    yield root / "vendor" / "tui"      # 打包的包目录
    yield root / "vendor"              # 包含 tui/ 的 vendor 根
    yield root.parent / "tui"          # 同级 tui 工程(开发用)


def _entry_for(path: Path) -> str | None:
    """返回应加入 sys.path 的目录;``path`` 可以是工程根或 tui 包目录。"""
    if (path / "tui" / "__init__.py").is_file():
        return str(path)
    if path.name == "tui" and (path / "__init__.py").is_file():
        return str(path.parent)
    return None


def ensure_tui():
    errors = []
    for path in _candidates():
        entry = _entry_for(path)
        if entry is None:
            continue
        if entry not in sys.path:
            sys.path.insert(0, entry)
        try:
            import tui  # noqa: F401
        except ImportError as exc:
            errors.append("%s: %s" % (entry, exc))
            continue
        return
    try:
        import tui  # noqa: F401
        return
    except ImportError:
        pass
    detail = (";".join(errors) + ";") if errors else ""
    raise ImportError(
        "找不到 tui 库。游戏自带 vendor/tui;若被删除,请把 tui 工程放到同级目录,"
        "或设置环境变量 TUI_PATH。" + detail
    )
