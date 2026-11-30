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
    hwnd = user32.FindWindowW(None, WINDOW_TITLE)
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    log("界面窗口已在运行，已切到前台")
    return True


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
    # 采集脚本也放一份出来，方便用户拖进 Tampermonkey
    script = source / "userscript" / "fuck_maggot_capture.user.js"
    if script.exists():
        target_dir = root / "userscript"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / script.name
        if not target.exists():
            shutil.copyfile(script, target)
            created.append(f"userscript/{script.name}")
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

    # —— 服务 ——
    def start_server(self) -> None:
        self.httpd = make_server(self.cfg, host="127.0.0.1", port=self.cfg.bridge_port)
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
        return bool(self.window and self.window.poll() is None)

    def open_window(self) -> None:
        if self.window_alive():
            self.focus_window()
            return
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
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        else:
            self.open_window()

    def close_window(self) -> None:
        if self.window_alive():
            try:
                self.window.terminate()  # type: ignore[union-attr]
            except Exception:
                pass
        self.window = None

    # —— 托盘 ——
    def tray_items(self) -> list[MenuItem]:
        with_tray = self.tray is not None
        items = [
            MenuItem("打开界面", self.open_window),
            MenuItem(
                f"采集器 {self.cfg.bridge_port} · {self.cfg.bridge_token}（点击复制）",
                self.copy_bridge,
            ),
            MenuItem(separator=True),
            MenuItem("打开数据文件夹", lambda: os.startfile(self.cfg.data_dir)),  # noqa: S606
            MenuItem("打开采集脚本文件夹", self.open_userscript),
            MenuItem(separator=True),
            MenuItem(
                "关闭界面窗口（后台继续记录）",
                self.close_window,
                enabled=self.window_alive(),
            ),
            MenuItem(separator=True),
            MenuItem("退出", self.quit),
        ]
        if not with_tray:
            items = items[1:]
        return items

    def copy_bridge(self) -> None:
        text = f"端口 {self.cfg.bridge_port} / 口令 {self.cfg.bridge_token}"
        copy_text(text)
        log("已复制采集器端口口令: " + text)

    def open_userscript(self) -> None:
        folder = app_root() / "userscript"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(folder)  # noqa: S606
        except Exception:
            log("打开脚本文件夹失败:\n" + traceback.format_exc())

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
