"""桌面外壳：无控制台启动 → 托盘常驻 → 应用窗口。

跟 `gui` 子命令的区别：
  * 不起命令行窗口（用 pythonw / 打包成 exe 时是 --windowed）
  * 界面用 Edge/Chrome 的 `--app=` 独立窗口打开（没有地址栏、没有标签页）
  * 窗口关掉以后**进程还在**，托盘图标留着，继续收采集器的数据
  * 托盘菜单可以随时再打开界面 / 复制端口口令 / 退出
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

from .config import Config, load_config
from .gui import make_server
from .tray import MenuItem, Tray

WINDOW_TITLE = "蛆除打辱 · 蛆虫扫地机"

BROWSER_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 句柄是 64 位指针，不声明 restype 会被截成 32 位（真出事时表现为「找不到窗口」）
user32.FindWindowW.restype = wt.HWND
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint, wt.WPARAM, wt.LPARAM]
user32.EnumWindows.argtypes = [ctypes.c_void_p, wt.LPARAM]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.IsWindow.argtypes = [wt.HWND]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.CloseHandle.argtypes = [wt.HANDLE]

_LOG_FILE: Path | None = None


# ———————————————————————— 基础 ————————————————————————
def app_root() -> Path:
    """exe 所在目录（打包后）或当前目录（源码运行）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(os.getcwd()).resolve()


def bundle_dir() -> Path:
    """打包进 exe 的只读资源目录。"""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else app_root()


def log(message: str) -> None:
    """没有控制台，所有输出写文件。"""
    try:
        target = _LOG_FILE.parent if _LOG_FILE else (app_root() / "data")
        target.mkdir(parents=True, exist_ok=True)
        path = _LOG_FILE or (target / "desktop.log")
        if path.exists() and path.stat().st_size > 1_000_000:
            path.replace(path.with_suffix(".log.old"))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass


def set_log_target(root: Path) -> None:
    """日志跟着实际的数据根目录走，不跟着 cwd。"""
    global _LOG_FILE
    _LOG_FILE = Path(root) / "data" / "desktop.log"


def fatal(message: str) -> None:
    log("FATAL: " + message)
    try:
        user32.MessageBoxW(None, message, "蛆虫扫地机 启动失败", 0x10)
    except Exception:
        pass


def copy_text(text: str) -> bool:
    """写进剪贴板（CF_UNICODETEXT），中文不会乱码。"""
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
        if not handle:
            return False
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        user32.CloseClipboard()


def find_browser() -> str | None:
    for path in BROWSER_CANDIDATES:
        if path and Path(path).exists():
            return path
    return None


def focus_existing() -> bool:
    """把已经在跑的那个界面窗口调到前台。找不到返回 False。"""
    hwnd = find_app_window()
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    log("界面窗口已在运行，已切到前台")
    return True


# ———————————————————————— 找窗口 ————————————————————————
# ★ 不能只用 FindWindowW：Windows 11 会为每个标签页造一个
#   `Windows.Internal.Shell.TabProxyWindow`（标题同样是页面标题），
#   FindWindowW 先撞上它，于是「发 WM_CLOSE 关不掉」「以为窗口还在」。
#   这里枚举所有顶层窗口，优先挑真正的浏览器窗口（Chrome_WidgetWin_1）。
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _window_text(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    try:
        user32.GetWindowTextW(hwnd, buf, 512)
    except Exception:
        return ""
    return buf.value


def _window_class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    try:
        user32.GetClassNameW(hwnd, buf, 256)
    except Exception:
        return ""
    return buf.value


def find_app_window() -> int:
    """返回界面窗口的 hwnd；没有就 0。"""
    hits: list[tuple[int, str]] = []

    def callback(hwnd, _lparam):
        try:
            if _window_text(hwnd) == WINDOW_TITLE:
                hits.append((hwnd, _window_class(hwnd)))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(callback), 0)
    except Exception:
        return 0
    for hwnd, cls in hits:
        if cls.startswith("Chrome_WidgetWin"):
            return int(hwnd)
    return int(hits[0][0]) if hits else 0


def _window_pid(hwnd) -> int:
    pid = wt.DWORD()
    try:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    except Exception:
        return 0
    return int(pid.value)


def close_existing() -> bool:
    """关掉界面窗口（可能不止一个，历史上点多了会叠出好几个）。返回 True = 都关了。

    ★ 为什么不能只 kill 我们 Popen 出来的那个进程：Edge 的 `--app=` 是
    「启动器进程 fork 出真正的浏览器进程，启动器自己退出」，所以
    Popen 的 pid 经常早就没了。这里先给真正的窗口发 WM_CLOSE，
    2.5 秒还不走就直接终止**那个窗口所属的进程**（这个 profile 是专用的）。
    """
    WM_CLOSE = 0x0010
    closed_any = False
    for _ in range(6):  # 最多清 6 个，防止死循环
        hwnd = find_app_window()
        if not hwnd:
            break
        closed_any = True
        try:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        except Exception:
            log("发 WM_CLOSE 失败:\n" + traceback.format_exc())
        deadline = time.time() + 2.0
        while time.time() < deadline:
            time.sleep(0.1)
            if not user32.IsWindow(hwnd):
                break
        if user32.IsWindow(hwnd):
            # 还不走：直接结束那个进程（它的 user-data-dir 是我们专用的）
            pid = _window_pid(hwnd)
            if pid:
                PROCESS_TERMINATE = 0x0001
                handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
                if handle:
                    try:
                        kernel32.TerminateProcess(handle, 0)
                        log(f"界面窗口没响应 WM_CLOSE，已终止 pid={pid}")
                    finally:
                        kernel32.CloseHandle(handle)
            time.sleep(0.3)
    if closed_any and not find_app_window():
        log("界面窗口已关闭")
        return True
    return False


def ensure_defaults(root: Path) -> list[str]:
    """第一次运行时，把打包进去的默认配置铺到 exe 旁边。"""
    created: list[str] = []
    source = bundle_dir() / "defaults"
    if not source.exists():
        return created
    for name in ("config.toml", "lexicon.toml"):
        target = root / name
        if not target.exists() and (source / name).exists():
            shutil.copyfile(source / name, target)
            created.append(name)
    # 浏览器扩展也放一份出来：用户「加载解压缩的扩展」时直接选这个文件夹
    ext_src = source / "extension"
    if ext_src.exists():
        target_dir = root / "extension"
        if not target_dir.exists():
            shutil.copytree(ext_src, target_dir)
            created.append("extension/")
    return created


# ———————————————————————— 外壳 ————————————————————————
class DesktopShell:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.httpd = None
        self.thread: threading.Thread | None = None
        self.window: subprocess.Popen | None = None
        self.tray: Tray | None = None
        self.url = ""
        self._shutting_down = False
        self._last_open = 0.0

    # —— 服务 ——
    def start_server(self) -> None:
        # ★ token 跨重启复用：界面窗口是 Edge 独立窗口，软件重启后
        #   旧窗口还在，如果每次换 token，那个窗口点什么都回「token 不对」。
        token = None
        try:
            prev = json.loads(lock_path(self.cfg).read_text(encoding="utf-8"))
            token = str(prev.get("token") or "") or None
        except Exception:
            token = None
        self.httpd = make_server(
            self.cfg, host="127.0.0.1", port=self.cfg.bridge_port, token=token
        )
        app = self.httpd.app  # type: ignore[attr-defined]
        port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{port}/?t={app.token}"
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True, name="maggot-http"
        )
        self.thread.start()
        log(f"服务已启动 端口={port} 数据目录={self.cfg.data_dir}")
        write_lock(self.cfg, port, app.token)

    def stop_server(self) -> None:
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                log("关闭服务出错:\n" + traceback.format_exc())
            self.httpd = None

    # —— 窗口 ——
    def window_alive(self) -> bool:
        """窗口还在不在。以「真的有个浏览器窗口」为准 ——
        Popen 出来的那个进程 Edge 经常 fork 后就退出了，拿 poll() 判断会以为
        窗口没了，于是每次点托盘都再开一个（叠一屏）。"""
        return bool(find_app_window())

    def open_window(self) -> None:
        # 已经开着 → 只切到前台，绝不再开第二个
        if focus_existing():
            return
        # 刚点过、窗口还在启动中 → 别再来一个
        if time.time() - self._last_open < 3.0:
            return
        self._last_open = time.time()
        browser = find_browser()
        if not browser:
            log("没找到 Edge/Chrome，退回默认浏览器")
            import webbrowser

            webbrowser.open(self.url)
            return
        profile = self.cfg.data_dir / "appwindow"
        profile.mkdir(parents=True, exist_ok=True)
        args = [
            browser,
            f"--app={self.url}",
            f"--user-data-dir={profile}",
            "--window-size=1360,900",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate,msEdgeSplitScreen",
        ]
        try:
            self.window = subprocess.Popen(args, close_fds=True)
            log(f"界面窗口已启动 pid={self.window.pid}")
        except Exception:
            log("打开窗口失败:\n" + traceback.format_exc())

    def focus_window(self) -> None:
        if not focus_existing():
            self.open_window()

    def close_window(self) -> None:
        # 先按标题发 WM_CLOSE（关的是真正的窗口），再兜底 kill 进程
        close_existing()
        if self.window and self.window.poll() is None:
            try:
                self.window.terminate()
            except Exception:
                pass
        self.window = None

    # —— 托盘 ——
    def tray_items(self) -> list[MenuItem]:
        return [
            MenuItem("打开界面", self.open_window),
            MenuItem(
                f"采集器 {self.cfg.bridge_port} · {self.cfg.bridge_token}（点击复制）",
                self.copy_bridge,
            ),
            MenuItem(separator=True),
            MenuItem("打开数据文件夹", lambda: os.startfile(self.cfg.data_dir)),  # noqa: S606
            MenuItem("打开扩展文件夹", self.open_extension),
            MenuItem(separator=True),
            MenuItem(
                "关闭界面窗口（后台继续记录）",
                self.close_window,
                enabled=self.window_alive(),
            ),
            MenuItem(separator=True),
            MenuItem("退出", self.quit),
        ]

    def copy_bridge(self) -> None:
        text = f"端口 {self.cfg.bridge_port} / 口令 {self.cfg.bridge_token}"
        copy_text(text)
        log("已复制采集器端口口令: " + text)

    def open_extension(self) -> None:
        folder = app_root() / "extension"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(folder)  # noqa: S606
        except Exception:
            log("打开扩展文件夹失败:\n" + traceback.format_exc())

    # —— 生命周期 ——
    def run(self, *, open_now: bool = True) -> None:
        if open_now:
            self.open_window()
        self.tray = Tray(
            title=WINDOW_TITLE,
            icon_path=bundle_dir() / "assets" / "maggot.ico",
            items=self.tray_items,
        )
        try:
            self.tray.run()  # 阻塞：消息循环
        finally:
            self.shutdown()

    def quit(self) -> None:
        self._shutting_down = True
        # 先把窗口关掉，再停托盘 —— 反过来的话消息循环一停就没人管窗口了，
        # 用户会看到「托盘没了但界面还开着」。
        try:
            self.close_window()
        except Exception:
            log("退出时关窗口失败:\n" + traceback.format_exc())
        if self.tray:
            self.tray.stop()

    def shutdown(self) -> None:
        log("退出中")
        self.close_window()
        self.stop_server()
        clear_lock(self.cfg)


# ———————————————————————— 单实例 ————————————————————————
def lock_path(cfg: Config) -> Path:
    return Path(cfg.data_dir) / "desktop.json"


def write_lock(cfg: Config, port: int, token: str) -> None:
    try:
        lock_path(cfg).write_text(
            json.dumps({"port": port, "token": token, "pid": os.getpid()}),
            encoding="utf-8",
        )
    except Exception:
        log("写 lock 失败:\n" + traceback.format_exc())


def clear_lock(cfg: Config) -> None:
    try:
        lock_path(cfg).unlink(missing_ok=True)
    except Exception:
        pass


def existing_instance(cfg: Config) -> str:
    """已经有实例在跑就返回它的界面地址，否则空串。"""
    path = lock_path(cfg)
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        port, token = int(data["port"]), str(data["token"])
    except Exception:
        return ""
    url = f"http://127.0.0.1:{port}/?t={token}"
    try:
        with urllib.request.urlopen(url.replace("/?t=", "/api/ping?t="), timeout=1.5) as resp:
            if resp.status == 200:
                return url
    except (urllib.error.URLError, OSError, ValueError):
        pass
    return ""


# ———————————————————————— 入口 ————————————————————————
def main(argv: list[str] | None = None, root: str | Path | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    no_window = "--no-window" in argv
    base = Path(root).resolve() if root else app_root()
    set_log_target(base)
    created = ensure_defaults(base)
    if created:
        log("首次运行，已生成：" + ", ".join(created))

    try:
        cfg = load_config(base)
    except SystemExit as exc:
        fatal(str(exc))
        return 1
    except Exception:
        fatal("读配置失败：\n" + traceback.format_exc())
        return 1

    url = existing_instance(cfg)
    if url:
        log("已有实例在跑，只把窗口调出来")
        if not focus_existing():
            shell = DesktopShell(cfg)
            shell.url = url
            shell.open_window()
        return 0

    shell = DesktopShell(cfg)
    try:
        shell.start_server()
    except SystemExit as exc:
        fatal(str(exc))
        return 1
    except Exception:
        fatal("启动服务失败：\n" + traceback.format_exc())
        return 1

    try:
        shell.run(open_now=not no_window)
    except Exception:
        fatal("托盘启动失败：\n" + traceback.format_exc())
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
