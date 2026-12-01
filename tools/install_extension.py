"""准备扩展：同步词表、图标、版本号。跑完去 edge://extensions 点「刷新」。

扩展目录就是仓库里的 `extension/`，直接「加载解压缩的扩展」选它即可，
改完代码重新跑一次这个脚本再点刷新就生效。

    python tools/install_extension.py           # 同步 + 打开扩展页和文件夹
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extension"
sys.path.insert(0, str(ROOT))

from tools.make_icon import png as make_png  # noqa: E402

VERSION_RE = re.compile(r"const SCRIPT_VERSION = '([0-9.]+)'")


def sync() -> str:
    from tools.gen_js_lexicon import main as gen_lexicon

    code = gen_lexicon()
    if code != 0:
        raise SystemExit("[!] 词表生成失败")

    source = (EXT / "content.js").read_text(encoding="utf-8")
    match = VERSION_RE.search(source)
    if not match:
        raise SystemExit("[!] content.js 里找不到 SCRIPT_VERSION")
    version = match.group(1)

    manifest_path = EXT / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("version") != version:
        manifest["version"] = version
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    icon = EXT / "icon128.png"
    icon.write_bytes(make_png(128))
    mirror_legacy()
    return version


def mirror_legacy() -> None:
    """1.4 之前扩展是从 %LOCALAPPDATA%\\fuck_maggot\\edge-ext 加载的。

    那个目录如果还在（用户已经装过），就把新文件同步一份过去，
    这样他们只要点扩展卡片上的 ↻，不用移除重装。
    """
    legacy = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / "fuck_maggot" / "edge-ext"
    if not legacy.exists():
        return
    for name in ("manifest.json", "content.js", "shim.js", "background.js", "icon128.png"):
        source = EXT / name
        if source.exists():
            shutil.copyfile(source, legacy / name)
    print(f"[i] 旧路径也同步了：{legacy}")


def open_install_ui() -> None:
    try:
        webbrowser.open("edge://extensions")
    except OSError:
        pass
    try:
        subprocess.Popen(["explorer", str(EXT)])
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    version = sync()
    print(f"[ok] 扩展已同步（v{version}）：{EXT}")
    for name in ("manifest.json", "content.js", "shim.js", "icon128.png"):
        path = EXT / name
        print(f"     {name:<16} {path.stat().st_size:>7} 字节")

    if "--no-open" in argv:
        return 0

    open_install_ui()
    print()
    print("── 装/更新（三步）──")
    print("  1. edge://extensions 右上角 → 打开「开发人员模式」")
    print("  2. 左上角 → 「加载解压缩的扩展」→ 选这个文件夹：")
    print(f"     {EXT}")
    print("     （已经装过的，直接点扩展卡片上的 ↻ 刷新）")
    print("  3. 刷新 x.com 页面")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
