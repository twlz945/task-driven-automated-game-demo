"""按键读取与归一化(仅 Windows,基于 msvcrt)。

``msvcrt.getwch`` 对方向键/功能键会先吐一个 ``\\x00`` 或 ``\\xe0`` 前缀,再吐
一个扫描码字符;控制字符(Ctrl+字母)直接落在 ``\\x01``~``\\x1a`` 区间。这里
统一成一个 ``KeyEvent``,让上层只关心 ``ev.name``。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

try:  # 只为非 Windows 下能 import(测试不需要真终端)
    import msvcrt
except ImportError:  # pragma: no cover
    msvcrt = None  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class KeyEvent:
    """归一化按键。``code`` 是逻辑键名,``ch`` 只在 ``char`` 时有值。"""

    code: str
    ch: str = ""
    ctrl: bool = False

    @property
    def name(self) -> str:
        if self.code == "char":
            if self.ctrl:
                return "ctrl+" + self.ch.lower()
            return self.ch
        if self.ctrl:
            return "ctrl+" + self.code
        return self.code

    def __repr__(self) -> str:  # 便于调试输出
        return "<Key %s>" % self.name


# 扫描码 → (逻辑键, 是否 ctrl)
_SCAN: dict[int, tuple[str, bool]] = {
    # 0x00 段
    15: ("btab", False),        # Shift+Tab
    59: ("f1", False), 60: ("f2", False), 61: ("f3", False),
    62: ("f4", False), 63: ("f5", False), 64: ("f6", False),
    65: ("f7", False), 66: ("f8", False), 67: ("f9", False),
    68: ("f10", False), 133: ("f11", False), 134: ("f12", False),
    # 0xe0 段
    71: ("home", False), 72: ("up", False), 73: ("pgup", False),
    75: ("left", False), 77: ("right", False), 79: ("end", False),
    80: ("down", False), 81: ("pgdn", False), 82: ("insert", False),
    83: ("delete", False),
    # Ctrl + 方向键
    115: ("left", True), 116: ("right", True),
    141: ("up", True), 145: ("down", True),
    117: ("end", True), 119: ("home", True),
    118: ("pgdn", True), 132: ("pgup", True),
}


def read_key() -> KeyEvent | None:
    """阻塞读一个按键并归一化。"""
    if msvcrt is None:  # pragma: no cover
        raise RuntimeError("按键读取只支持 Windows(msvcrt)")
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        scan = msvcrt.getwch()
        entry = _SCAN.get(ord(scan))
        if entry is None:
            return KeyEvent("unknown")
        code, ctrl = entry
        return KeyEvent(code, "", ctrl)

    if ch == "\x1b":
        return KeyEvent("esc")
    if ch in ("\r", "\n"):
        return KeyEvent("enter")
    if ch in ("\x08", "\x7f"):
        return KeyEvent("backspace")
    if ch == "\t":
        return KeyEvent("tab")
    code = ord(ch)
    if code < 32:
        # Ctrl+A..Ctrl+Z 落在 0x01..0x1a
        return KeyEvent("char", chr(code + 96), True)
    return KeyEvent("char", ch)


class InputThread(threading.Thread):
    """后台读键线程:把 KeyEvent 丢进队列,主循环只管取。"""

    def __init__(self, out_queue):
        super().__init__(name="tui-input", daemon=True)
        self.queue = out_queue

    def run(self) -> None:  # pragma: no cover - 真终端
        while True:
            try:
                ev = read_key()
            except Exception:
                return
            if ev is not None:
                self.queue.put(ev)
