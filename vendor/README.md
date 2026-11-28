# vendor/tui — 打包进游戏的 tui 运行时

来源:`C:\Users\twlz9\Documents\projects\tui`(改良版 `0.2.0`)
打包日期:2026-11-28
内容:只含运行时模块 `__init__ / app / editor / input / layout / screen / widgets`,
不含原工程的 tests、examples、README。

游戏通过 `game/tui_boot.py` 优先加载这里,所以**只拷贝「自动化游戏」目录**也能运行。

## 刷新

从原工程同步(Windows cmd):

```bat
copy /Y ..\tui\tui\*.py vendor\tui\
```

或 Git Bash / WSL:

```bash
cp ../tui/tui/*.py vendor/tui/
```

刷新后确认版本:

```bat
python -c "import game.tui_boot as b; b.ensure_tui(); import tui; print(tui.__version__, tui.__file__)"
```

## 加载顺序

1. 环境变量 `TUI_PATH`(工程根或 `tui/` 包目录均可)
2. `vendor/tui`(本目录,游戏自包含的默认)
3. `vendor`
4. 同级 `../tui`(开发时边改边测用)
5. 已安装的 `tui` 包
