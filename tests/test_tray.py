"""托盘菜单的回归测试。

这里守的是一个真出过的 bug：64 位下没声明 restype，菜单句柄被截成 32 位，
于是右键菜单弹出来是**空白**的。测试用 TrackPopupMenu 打桩，在菜单销毁前把
每一项的文字读回来校验。
"""

from __future__ import annotations

import ctypes
import sys
import unittest

if sys.platform != "win32":  # 托盘是 Win32 专有的
    raise unittest.SkipTest("只在 Windows 上跑")

from fuck_maggot import tray as tray_mod  # noqa: E402
from fuck_maggot.tray import MenuItem, Tray  # noqa: E402


def read_menu(menu: int, limit: int = 64) -> list[str]:
    count = tray_mod.user32.GetMenuItemCount(menu)
    rows = []
    for i in range(max(0, min(count, limit))):
        buf = ctypes.create_unicode_buffer(256)
        tray_mod.user32.GetMenuStringW(menu, i, buf, 256, 0x400)
        rows.append(buf.value)
    return rows


class TrayMenuTests(unittest.TestCase):
    def setUp(self) -> None:
        self._real = tray_mod.user32.TrackPopupMenu
        self.seen: list[str] = []

        def fake(hmenu, flags, x, y, reserved, hwnd, rect):
            self.seen = read_menu(int(hmenu))
            return 0

        tray_mod.user32.TrackPopupMenu = fake

    def tearDown(self) -> None:
        tray_mod.user32.TrackPopupMenu = self._real

    def _labels(self) -> list[str]:
        return [row for row in self.seen if row]

    def test_menu_has_readable_text(self):
        tray = Tray(
            title="test",
            items=lambda: [
                MenuItem("打开界面", lambda: None),
                MenuItem(f"采集器 8766 · maggot-local（点击复制）", lambda: None),
                MenuItem(separator=True),
                MenuItem("退出", lambda: None),
            ],
        )
        tray._show_menu(0)
        labels = self._labels()
        self.assertIn("打开界面", labels)
        self.assertIn("退出", labels)
        self.assertTrue(
            any("采集器" in label for label in labels),
            f"菜单里应该有采集器那一行，实际是 {labels}",
        )
        # 分隔符是空字符串，但不该出现两个「退出」
        self.assertEqual(labels.count("退出"), 1)

    def test_menu_survives_long_unicode_labels(self):
        long_label = "很长的中文菜单项" * 8
        tray = Tray(title="test", items=lambda: [MenuItem(long_label, lambda: None)])
        tray._show_menu(0)
        self.assertIn(long_label, self._labels())


if __name__ == "__main__":
    unittest.main()
