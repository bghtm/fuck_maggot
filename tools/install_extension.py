"""把采集脚本打成一个 Edge 扩展并装进浏览器（不依赖油猴）。

为什么这么做：Tampermonkey 的安装页必须人手点，而且它的 UI 时常变。
把自己的脚本做成扩展，可以用命令行参数直接加载，或者「加载解压缩的扩展」两步装好。

用法：

    python tools/install_extension.py            # 生成扩展 + 打开文件夹（手动点两下）
    python tools/install_extension.py --launch   # 直接开一个带扩展的 Edge（要先退出 Edge）
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fuck_maggot.lexicon import DEFAULT_ENTRIES  # noqa: F401,E402  仅为确保能 import
from tools.make_icon import png as make_png  # noqa: E402

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
)

# Tampermonkey 的 GM_* API 在扩展里没有，给个最小垫片（存 localStorage）
SHIM = r"""
// 扩展环境没有 GM_*，这里补最小实现，让脚本原样跑
(function () {
  const PREFIX = 'maggot_gm_';
  window.GM_getValue = function (key, fallback) {
    try {
      const raw = localStorage.getItem(PREFIX + key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch (e) {
      return fallback;
    }
  };
  window.GM_setValue = function (key, value) {
    try {
      localStorage.setItem(PREFIX + key, JSON.stringify(value));
    } catch (e) {
      /* 隐私模式写不了就算了 */
    }
  };
  window.GM_setClipboard = function (text) {
    try {
      navigator.clipboard.writeText(text);
    } catch (e) {
      /* ignore */
    }
  };
  console.log('[fuck_maggot] 扩展环境，GM 垫片已就位');
})();
"""


def find_browser() -> str | None:
    for path in EDGE_CANDIDATES:
        if Path(path).exists():
            return path
    return None


def build(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    script = (ROOT / "userscript" / "fuck_maggot_capture.user.js").read_text(encoding="utf-8")

    version = "1.1.0"
    for line in script.splitlines():
        if line.startswith("// @version"):
            version = line.split()[-1].strip()
            break

    (out_dir / "maggot.js").write_text(script, encoding="utf-8")
    (out_dir / "shim.js").write_text(SHIM, encoding="utf-8")
    (out_dir / "icon128.png").write_bytes(make_png(128))

    manifest = {
        "manifest_version": 3,
        "name": "蛆除打辱 · 采集器",
        "version": version,
        "description": "在推文上显示分数和可疑标签，命中词自动脱敏。只读页面，不发写请求。",
        "icons": {"128": "icon128.png"},
        "content_scripts": [
            {
                "matches": ["https://x.com/*", "https://twitter.com/*"],
                "js": ["shim.js", "maggot.js"],
                "run_at": "document_idle",
            }
        ],
        "host_permissions": ["https://x.com/*", "https://twitter.com/*"],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return out_dir


def launcher_bat(ext_dir: Path, browser: str) -> Path:
    bat = ROOT / "启动浏览器（带标记）.bat"
    body = f"""@echo off
REM Launch Edge with the fuck_maggot extension loaded. ASCII only on purpose.
chcp 65001 >nul
start "" "{browser}" ^
  --load-extension="{ext_dir}" ^
  --disable-features=DisableLoadExtensionCommandLineSwitch ^
  --no-first-run ^
  https://x.com/notifications
"""
    bat.write_text(body, encoding="ascii", errors="replace")
    return bat


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把采集脚本装成 Edge 扩展")
    parser.add_argument("--launch", action="store_true", help="直接启动一个带扩展的浏览器")
    args = parser.parse_args(argv)

    ext_dir = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / "fuck_maggot" / "edge-ext"
    build(ext_dir)
    print(f"[ok] 扩展已生成：{ext_dir}")
    for name in ("manifest.json", "maggot.js", "shim.js", "icon128.png"):
        print(f"     {name}")

    browser = find_browser()
    if not browser:
        print("[!] 没找到 Edge/Chrome")
        return 1
    print(f"[i] 浏览器：{browser}")

    if args.launch:
        # 带 --load-extension 启动必须是全新进程，所以要先退出浏览器
        running = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq msedge.exe"], capture_output=True, text=True
        ).stdout
        if "msedge.exe" in running.lower():
            print("[!] Edge 还开着。带扩展启动必须全新进程 —— 先完全退出 Edge 再跑这条。")
            print("    或者用「加载解压缩的扩展」那条路（见下）。")
        else:
            subprocess.Popen(
                [
                    browser,
                    f"--load-extension={ext_dir}",
                    "--disable-features=DisableLoadExtensionCommandLineSwitch",
                    "--no-first-run",
                    "https://x.com/notifications",
                ]
            )
            print("[ok] 已启动带扩展的 Edge。打开 x.com 就能看到标签了。")
            return 0

    bat = launcher_bat(ext_dir, browser)
    print(f"[ok] 一键启动脚本：{bat.name}（每次用它开浏览器就自带扩展）")

    print()
    print("── 想永久装进浏览器（两步，点一次就好）──")
    print("  1. 地址栏打开  edge://extensions")
    print("  2. 右上角打开「开发人员模式」→ 点「加载解压缩的扩展」→ 选这个文件夹：")
    print(f"     {ext_dir}")
    try:
        webbrowser.open("edge://extensions")
        subprocess.Popen(["explorer", str(ext_dir)])
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
