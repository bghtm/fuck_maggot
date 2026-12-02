"""Cookie 处理：吃下浏览器扩展导出的各种格式，只留能用的那些。

支持的输入：
  1. Cookie-Editor / EditThisCookie 的 JSON 数组（name/value 对象）
  2. {"cookies": [...]} 包一层的 JSON
  3. 纯 {"name": "value"} 字典
  4. Netscape cookies.txt（7 列 tab 分隔，含 #HttpOnly_ 前缀行）
  5. 一串 "a=b; c=d" 的 Cookie 头

安全约定：本模块只负责读和脱敏显示；永远不要把 token 打进 stdout。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .util import ensure_dir, redact

# 推特：没有这两个，任何请求都白搭
REQUIRED = ("auth_token", "ct0")

# 每个平台的必填项。B 站有 SESSDATA 就能读评论，bili_jct 是写操作（拉黑/举报）用的
PLATFORM_REQUIRED: dict[str, tuple[str, ...]] = {
    "x": REQUIRED,
    "bilibili": ("SESSDATA",),
}


def required_for(platform: str = "x") -> tuple[str, ...]:
    return PLATFORM_REQUIRED.get(platform or "x", REQUIRED)


def missing_for(jar: dict[str, str], platform: str = "x") -> list[str]:
    names = required_for(platform)
    if platform == "bilibili":
        # 有 SESSDATA 就够读；bili_jct 只在要动手时提醒
        return [n for n in names if not jar.get(n)]
    return missing_required(jar)

# 有则更像真人，没有也能跑
USEFUL = (
    "auth_token",
    "ct0",
    "twid",
    "guest_id",
    "kdt",
    "lang",
    "__cuid",
    "personalization_id",
    "d_prefs",
    "ads_prefs",
    "guest_id_ads",
    "guest_id_marketing",
)


def _clean_name(name: str) -> str:
    return str(name or "").strip()


def _from_json(data) -> dict[str, str]:
    if isinstance(data, dict) and isinstance(data.get("cookies"), list):
        data = data["cookies"]
    if isinstance(data, list):
        jar: dict[str, str] = {}
        for row in data:
            if not isinstance(row, dict):
                continue
            name = _clean_name(row.get("name"))
            value = row.get("value")
            if name and value is not None:
                jar[name] = str(value)
        return jar
    if isinstance(data, dict):
        return {
            _clean_name(k): str(v)
            for k, v in data.items()
            if _clean_name(k) and isinstance(v, (str, int, float))
        }
    return {}


def _from_netscape(text: str) -> dict[str, str]:
    jar: dict[str, str] = {}
    for line in text.splitlines():
        raw = line.strip()
        if not raw:
            continue
        if raw.startswith("#HttpOnly_"):
            raw = raw[len("#HttpOnly_") :]
        elif raw.startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) < 7:
            continue
        name = _clean_name(parts[5])
        if name:
            jar[name] = parts[6]
    return jar


def _from_header(text: str) -> dict[str, str]:
    # 很多人会连 "Cookie:" 这个前缀一起复制过来，先去掉
    stripped = text.lstrip()
    if stripped[:7].lower() == "cookie:":
        text = stripped[7:]
    jar: dict[str, str] = {}
    for chunk in text.replace("\n", ";").split(";"):
        if "=" not in chunk:
            continue
        name, _, value = chunk.partition("=")
        name = _clean_name(name)
        if name and not name.startswith(":"):
            jar[name] = value.strip()
    return jar


def parse_cookie_text(text: str) -> dict[str, str]:
    """尽最大努力认格式；认不出就给空字典，调用方自己判断。"""
    text = (text or "").strip()
    if not text:
        return {}
    if text[0] in "[{":
        try:
            return _from_json(json.loads(text))
        except json.JSONDecodeError:
            pass
    if "\t" in text:
        jar = _from_netscape(text)
        if jar:
            return jar
    return _from_header(text)


def load_cookies(path: str | Path) -> dict[str, str]:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"[!] 找不到 cookie 文件：{p}\n    先跑 `fuck-maggot doctor` 看该放哪。")
    # utf-8-sig：记事本 / PowerShell 存的带 BOM 也能读
    return parse_cookie_text(p.read_text(encoding="utf-8-sig", errors="replace"))


def save_cookies(path: str | Path, jar: dict[str, str]) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    p.write_text(
        json.dumps(dict(sorted(jar.items())), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    try:  # Windows 上没意义，POSIX 上别让同机其他用户读到
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def missing_required(jar: dict[str, str]) -> list[str]:
    return [name for name in REQUIRED if not jar.get(name)]


def cookie_header(jar: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in jar.items() if v)


def masked(jar: dict[str, str]) -> dict[str, str]:
    return {k: redact(v) for k, v in sorted(jar.items())}
