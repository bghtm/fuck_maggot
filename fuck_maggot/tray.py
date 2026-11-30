"""Windows 托盘图标 —— 纯 ctypes，不依赖任何第三方库。

用法：

    tray = Tray(title="蛆虫扫地机", icon_path=..., items=lambda: [...])
    tray.run()          # 阻塞，直到菜单里点「退出」

注意：Win32 的窗口必须在**创建它的那个线程**里跑消息循环，所以 run() 只能
在主线程调用；服务器要放在别的线程。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wt.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t
)

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_NULL = 0x0000
WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04
IMAGE_ICON = 1
LR_LOADFROMFILE, LR_DEFAULTSIZE = 0x0010, 0x0040
MF_STRING, MF_SEPARATOR, MF_GRAYED = 0x0000, 0x0800, 0x0001
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x0002, 0x0100

ID_TRAY = 1
MENU_BASE = 1000
MENU_QUIT = 1999


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wt.HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


# ——— 原型声明 ————————————————————————————————————————
# 64 位下**必须**声明 restype：不声明的话 ctypes 按 c_int 处理，句柄会被截成 32 位。
# 句柄一小（常见）还能凑巧工作，一大就是无效值 —— 菜单能弹出来但里面全空。
_HMENU = wt.HANDLE
_HWND = wt.HWND
_HINSTANCE = wt.HINSTANCE

user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = _HMENU
user32.AppendMenuW.argtypes = [_HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.AppendMenuW.restype = wt.BOOL
user32.GetMenuItemCount.argtypes = [_HMENU]
user32.GetMenuItemCount.restype = ctypes.c_int
user32.TrackPopupMenu.argtypes = [
    _HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, _HWND, ctypes.c_void_p
]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.DestroyMenu.argtypes = [_HMENU]
user32.DestroyMenu.restype = wt.BOOL

user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    _HWND, _HMENU, _HINSTANCE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = _HWND
user32.DefWindowProcW.argtypes = [_HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DestroyWindow.argtypes = [_HWND]
user32.DestroyWindow.restype = wt.BOOL
user32.LoadImageW.argtypes = [_HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadIconW.argtypes = [_HINSTANCE, wt.LPCWSTR]
user32.LoadIconW.restype = wt.HICON
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = _HWND
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [_HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.ShowWindow.argtypes = [_HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.PostMessageW.argtypes = [_HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
user32.PostMessageW.restype = wt.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), _HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t

kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = _HINSTANCE
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL


@dataclass
class MenuItem:
    label: str = ""
    action: Callable[[], None] | None = None
    separator: bool = False
    enabled: bool = True


@dataclass
class Tray:
    title: str = "蛆虫扫地机"
    icon_path: Path | None = None
    items: Callable[[], list[MenuItem]] = field(default_factory=list)
    on_ready: Callable[[], None] | None = None

    _hwnd: int = 0
    _hicon: int = 0
    _running: bool = False
    _wndproc: object = None  # 必须留着引用，否则回调被 GC 掉

    # —— 内部 ——
    def _log(self, msg: str) -> None:
        try:
            from .desktop import log

            log(msg)
        except Exception:
            pass

    def _load_icon(self, hinst: int) -> int:
        if self.icon_path and Path(self.icon_path).exists():
            handle = user32.LoadImageW(
                None, str(self.icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE
            )
            if handle:
                return handle
        return user32.LoadIconW(None, wt.LPCWSTR(32512))  # IDI_APPLICATION

    def _menu_items(self) -> list[MenuItem]:
        try:
            got = self.items() if callable(self.items) else list(self.items)
            return got or []
        except Exception:
            self._log("菜单构建失败:\n" + traceback.format_exc())
            return []

    def _show_menu(self, hwnd: int) -> None:
        menu = user32.CreatePopupMenu()
        if not menu:
            self._log(f"CreatePopupMenu 失败了 err={ctypes.get_last_error()}")
            return
        try:
            entries = self._menu_items()
            added = 0
            failed: list[str] = []
            for index, item in enumerate(entries):
                if item.separator:
                    ok = user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                else:
                    flags = MF_STRING | (0 if item.enabled else MF_GRAYED)
                    ok = user32.AppendMenuW(menu, flags, MENU_BASE + index, item.label)
                if ok:
                    added += 1
                else:
                    failed.append(f"{item.label!r}(err={ctypes.get_last_error()})")

            # 调用方自己给了「退出」就不再重复加一条
            if not any((i.label or "").strip() == "退出" for i in entries):
                if user32.AppendMenuW(menu, MF_SEPARATOR, 0, None):
                    added += 1
                if user32.AppendMenuW(menu, MF_STRING, MENU_QUIT, "退出"):
                    added += 1

            built = user32.GetMenuItemCount(menu)
            if built != added or failed:
                self._log(
                    f"菜单异常：应加 {added} 条，实际 {built} 条；失败 {len(failed)} 条 {failed[:4]}"
                )

            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            # 经典托盘配方：先抢到前台，菜单才会在点击别处时正常消失
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None
            )
            user32.PostMessageW(hwnd, WM_NULL, 0, 0)

            if cmd == MENU_QUIT:
                self.stop()
            elif MENU_BASE <= cmd < MENU_QUIT:
                offset = cmd - MENU_BASE
                if 0 <= offset < len(entries):
                    item = entries[offset]
                    if item.action and item.enabled:
                        try:
                            item.action()
                        except Exception:
                            self._log("菜单动作失败:\n" + traceback.format_exc())
        finally:
            user32.DestroyMenu(menu)

    def _wnd_proc_impl(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                low = lparam & 0xFFFF
                if low in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    entries = self._menu_items()
                    if entries and entries[0].action:
                        entries[0].action()
                elif low in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            self._log("窗口过程异常:\n" + traceback.format_exc())
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _add_icon(self) -> None:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = ID_TRAY
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._hicon
        nid.szTip = self.title[:127]
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            self._log("Shell_NotifyIcon 添加失败（托盘可能被系统隐藏了）")
        else:
            self._log("托盘图标已添加")

    def run(self) -> None:
        """阻塞运行消息循环，直到 stop()。"""
        hinst = kernel32.GetModuleHandleW(None)
        class_name = f"MaggotTray_{id(self)}"

        self._wndproc = WNDPROC(self._wnd_proc_impl)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        if not user32.RegisterClassW(ctypes.byref(wc)):
            # 已经注册过（比如同进程重建）就继续
            self._log(f"RegisterClass 失败 err={ctypes.get_last_error()}")

        # 消息窗口：不可见，只用来收托盘回调。
        # 标题故意跟界面窗口区分开，否则 FindWindow 会先找到这个隐藏窗口。
        self._hwnd = user32.CreateWindowExW(
            0, class_name, "maggot-tray-host", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        if not self._hwnd:
            raise OSError(f"CreateWindowEx 失败 err={ctypes.get_last_error()}")

        self._hicon = self._load_icon(hinst)
        self._add_icon()
        self._running = True
        if self.on_ready:
            try:
                self.on_ready()
            except Exception:
                self._log("on_ready 失败:\n" + traceback.format_exc())

        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._running = False

    def stop(self) -> None:
        if not self._hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = ID_TRAY
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        user32.DestroyWindow(self._hwnd)
        self._hwnd = 0

    def balloon(self, title: str, text: str) -> None:
        """气泡提示（不弹窗，不打断）。"""
        if not self._hwnd:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = ID_TRAY
        nid.uFlags = NIF_ICON | NIF_TIP
        nid.hIcon = self._hicon
        nid.szTip = self.title[:127]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
