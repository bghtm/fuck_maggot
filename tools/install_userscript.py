"""把采集脚本装进浏览器：打开一个 .user.js 地址，让油猴自己弹安装页。

用法（软件已经在跑就行）：

    python tools/install_userscript.py            # 打开安装页，你点一下「安装」
    python tools/install_userscript.py --cdp      # 全自动（要求 Edge 已完全退出）
    python tools/install_userscript.py --port 8766

为什么不能完全自动（不加 --cdp）：Tampermonkey 的安装页必须用户点一下，
而且要给浏览器挂 CDP 调试端口，得先把它完全关掉。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL_PAGE_HINT = """
────────────────────────────────────────────
 浏览器里应该已经打开了「安装脚本」页面。
 点一下 **安装** 就装好了（Tampermonkey 要求手动确认，这是它的安全设计）。

 装完验证：
   1. 打开 https://x.com/notifications
   2. 右下角出现「蛆虫扫地机 v1.x」
   3. 每条推文的时间旁边出现分数和标签，命中的词自动打码
────────────────────────────────────────────
"""


def running_port() -> int | None:
    """从 data/desktop.json 里读正在跑的端口。"""
    lock = ROOT / "data" / "desktop.json"
    if not lock.exists():
        return None
    try:
        data = json.loads(lock.read_text(encoding="utf-8"))
        port = int(data["port"])
    except (ValueError, KeyError, OSError):
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.5) as resp:
            if json.load(resp).get("name") == "fuck-maggot":
                return port
    except OSError:
        pass
    return None


def find_browser() -> str | None:
    for path in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    ):
        if Path(path).exists():
            return path
    return None


def edge_running() -> bool:
    import subprocess

    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq msedge.exe"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "msedge.exe" in out.lower()


def open_in_browser(url: str) -> None:
    os.startfile(url)  # noqa: S606 - 用默认浏览器打开


def cdp_install(url: str) -> int:
    """全自动：要求 Edge 已经退出，否则调试端口挂不上去。"""
    sys.path.insert(0, str(ROOT))
    from tools.cdp import Browser  # noqa: F401  延迟导入，避免无谓依赖

    if edge_running():
        print("[!] Edge 还开着。CDP 模式要求先完全退出 Edge（托盘也要退）。")
        print("    或者去掉 --cdp，用手点一下。")
        return 2

    browser_path = find_browser()
    if not browser_path:
        print("[!] 没找到 Edge")
        return 1

    profile = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data")
    import subprocess

    proc = subprocess.Popen(
        [
            browser_path,
            "--remote-debugging-port=9335",
            f"--user-data-dir={profile}",
            "--no-first-run",
        ]
    )
    try:
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen("http://127.0.0.1:9335/json/version", timeout=1):
                    break
            except OSError:
                time.sleep(0.3)
        else:
            print("[!] 调试端口没起来")
            return 1

        with urllib.request.urlopen("http://127.0.0.1:9335/json/list", timeout=3) as resp:
            targets = json.load(resp)
        page_info = next((t for t in targets if t.get("type") == "page"), None)
        if not page_info:
            print("[!] 没找到可用的标签页")
            return 1

        from tools.cdp import Page

        page = Page(page_info["webSocketDebuggerUrl"])
        page.goto(url)
        time.sleep(3.0)
        clicked = page.eval(
            """(() => {
                const btn = [...document.querySelectorAll('button,a,input[type=button]')]
                  .find(el => /安装|Install|确定/.test((el.textContent||el.value||'').trim()));
                if (!btn) return 'no-button';
                btn.click();
                return 'clicked:' + (btn.textContent||btn.value||'').trim().slice(0,20);
            })()"""
        )
        print(f"[i] 安装页按钮：{clicked}")
        time.sleep(1.5)
        print("[i] 如果上面显示 clicked，就去油猴管理面板确认脚本已启用")
        page.close()
        return 0
    finally:
        try:
            proc.terminate()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把采集脚本装进浏览器")
    parser.add_argument("--port", type=int, default=None, help="软件端口，默认自动探测")
    parser.add_argument("--cdp", action="store_true", help="全自动安装（需要先退出 Edge）")
    args = parser.parse_args(argv)

    port = args.port or running_port()
    if not port:
        print("[!] 没检测到正在运行的软件。先双击 fuck_maggot.exe（或启动界面.bat）。")
        return 1

    url = f"http://127.0.0.1:{port}/fuck_maggot_capture.user.js"
    print(f"[i] 脚本地址：{url}")

    if args.cdp:
        return cdp_install(url)

    open_in_browser(url)
    print(INSTALL_PAGE_HINT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
