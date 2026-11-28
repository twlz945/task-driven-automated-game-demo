"""定位并加载本地 tui 库。

游戏工程与 tui 工程是兄弟目录:

    projects/
      tui/              <- 被使用、被改良的库
      自动化游戏/        <- 本游戏

优先使用本地 tui(哪怕机器上另外装了一个旧版),允许用环境变量
``TUI_PATH`` 覆盖;只有都找不到时才退回已安装的 ``tui`` 包。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _candidates():
    env = os.environ.get("TUI_PATH")
    if env:
        yield Path(env)
    here = Path(__file__).resolve()
    yield here.parent.parent.parent / "tui"        # projects/tui
    yield here.parent.parent / "vendor" / "tui"    # 自动化游戏/vendor/tui


def ensure_tui():
    errors = []
    for path in _candidates():
        if (path / "tui" / "__init__.py").is_file():
            entry = str(path)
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
        "找不到本地 tui 库。请把 tui 工程放在同级目录,或设置环境变量 TUI_PATH。"
        + detail
    )
