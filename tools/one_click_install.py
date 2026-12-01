"""一键铺好「加载解压缩的扩展」的现场：开扩展页、开文件夹、把路径复制到剪贴板。

跑完只剩三次点击（Edge 强制要求人手点，没有代码能绕过）：
  1. 扩展页右上角打开「开发人员模式」
  2. 点「加载解压缩的扩展」
  3. 地址栏里 Ctrl+V 粘贴、回车
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EXT_DIR = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / "fuck_maggot" / "edge-ext"


def copy_text(text: str) -> bool:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        user32.CloseClipboard()


def main() -> int:
    if not (EXT_DIR / "manifest.json").exists():
        print("[!] 扩展还没生成，先跑：python tools\\install_extension.py")
        return 1

    copy_text(str(EXT_DIR))
    print(f"[ok] 扩展目录已复制到剪贴板：{EXT_DIR}")

    try:
        webbrowser.open("edge://extensions")
    except OSError:
        pass
    try:
        subprocess.Popen(["explorer", str(EXT_DIR)])
    except OSError:
        pass

    print()
    print("接下来三次点击（Edge 强制要求，代码绕不过去）：")
    print("  1. 扩展页右上角 → 打开「开发人员模式」")
    print("  2. 左上角 → 点「加载解压缩的扩展」")
    print("  3. 弹出的文件夹框里，地址栏 Ctrl+V 粘贴 → 回车")
    print()
    print("装好后打开 https://x.com/notifications，推文时间旁边应该出现分数和标签。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
