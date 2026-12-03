"""本地可视化界面。

    python -m fuck_maggot gui

只绑 127.0.0.1，带一次性 token（防止本机别的程序/网页拿这个界面去调你的账号）。
判定、脱敏、台账全在本地；唯一的出站请求是你要真执行时的 block / mute。

关于「举报」和「隐藏」：
  这两个动作本工具**不代你提交**。按钮做的是把对应推文打开、并告诉你点哪里，
  然后跳到下一条。原因写在 docs/SAFETY.md：程序化批量举报既违反平台规则，
  也是账号被处置的最快路径——那跟"保护自己"是反的。
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import struct
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .act import ActionRefused, Executor
from .classify import Classifier, Signal, Verdict
from .clipboard import copy_text
from .config import Config, load_config
from .cookies import load_cookies, missing_for, missing_required, parse_cookie_text, save_cookies
from .http import AuthError, XError, Session
from .lexicon import (
    CATEGORY_LABELS,
    load_custom,
    load_for,
    parse_entries,
    save_custom,
)
from .mask import mask_evidence, mask_text
from . import platforms
from . import bili
from . import llm as llm_mod
from .models import Author, Item
from .pipeline import classify_pending
from .report import evidence
from .store import Store
from .util import iso, now_utc, parse_dt, short_hash
from .xapi import XApi
from .importer import parse_text, fix_author_from_url


# ———————————————————————— 应用状态 ————————————————————————
@dataclass
class Job:
    label: str
    total: int = 0
    done: int = 0
    ok: int = 0
    skipped: int = 0
    failed: int = 0
    running: bool = True
    error: str = ""
    messages: list[str] = field(default_factory=list)

    def snapshot(self) -> dict:
        return {
            "label": self.label,
            "total": self.total,
            "done": self.done,
            "ok": self.ok,
            "skipped": self.skipped,
            "failed": self.failed,
            "running": self.running,
            "error": self.error,
            "messages": self.messages[-5:],
        }


@dataclass
class App:
    cfg: Config
    entries: list
    token: str
    _api: XApi | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    job: Job | None = None
    ingested: int = 0
    last_ingest: float = 0.0
    lexicon_warnings: list = field(default_factory=list)
    api_override: object = None  # 测试用：塞一个假 XApi
    # B 站「我是谁」——右上角要显示，缓存 10 分钟，别每次刷新都打 API
    bili_profile: dict = field(default_factory=dict)
    bili_profile_at: float = 0.0
    bili_profile_lock: threading.Lock = field(default_factory=threading.Lock)
    # 大模型自动判定的后台队列（开关打开时才用）
    llm_queue: list = field(default_factory=list)
    llm_thread: threading.Thread | None = None
    llm_lock: threading.Lock = field(default_factory=threading.Lock)
    llm_done: int = 0
    llm_error: str = ""

    def reload_lexicon(self) -> None:
        entries, warnings = load_for(self.cfg)
        with self._lock:
            self.entries = entries
            self.lexicon_warnings = warnings

    def classifier(self) -> Classifier:
        return Classifier(
            self.entries,
            weights=self.cfg.weights,
            min_score_review=self.cfg.rules.min_score_review,
            min_score_block=self.cfg.rules.min_score_block,
        )

    def api(self) -> XApi:
        if self.api_override is not None:
            return self.api_override
        with self._lock:
            if self._api is None:
                try:
                    jar = load_cookies(self.cfg.cookies_path)
                except SystemExit as exc:
                    raise AuthError(f"还没放 cookie：{exc}") from None
                missing = missing_required(jar)
                if missing:
                    raise AuthError(f"cookie 缺 {', '.join(missing)}，先跑 doctor")
                self._api = XApi(Session(jar))
            return self._api


def _tz(name: str):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        return datetime.now().astimezone().tzinfo


def _fmt(value: Any, tz) -> str:
    dt = parse_dt(value)
    return dt.astimezone(tz).strftime("%m-%d %H:%M") if dt else "-"


def _handles(raw: str) -> list[str]:
    out = []
    for chunk in str(raw or "").replace(";", ",").replace(" ", ",").split(","):
        name = chunk.strip().lstrip("@")
        if name:
            out.append(name)
    return out


def _tags(row, entries: list) -> list[dict]:
    """把 signals 变成界面上能贴的标签：命中词 + 类别 + 是不是观点层。"""
    try:
        signals = json.loads(row["signals"] or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    out: list[dict] = []
    for sig in sorted(signals, key=lambda s: -float(s.get("weight") or 0)):
        code = str(sig.get("code") or "")
        detail = str(sig.get("detail") or "")
        category = str(sig.get("category") or "")
        tier = str(sig.get("tier") or "")
        weight = round(float(sig.get("weight") or 0), 1)
        if code.startswith("lex:"):
            hit = detail.split("] ", 1)[-1] if detail.startswith("[") else detail
            # 标签里留得多一点才认得出是什么词：跨畜→跨*，无脑爱国→无脑**
            keep = min(2, max(1, len(hit) // 2))
            out.append(
                {
                    "label": mask_text(hit, entries, keep=keep),
                    "category": category,
                    "category_label": CATEGORY_LABELS.get(category, category),
                    "tier": tier,
                    "weight": weight,
                }
            )
        elif code == "multi_category":
            out.append({"label": "多类别叠加", "category": "", "category_label": "",
                        "tier": "", "weight": weight})
        elif code == "repeat":
            out.append({"label": detail or "有前科", "category": "", "category_label": "",
                        "tier": "", "weight": weight})
        elif code == "bot":
            out.append({"label": "机器号特征", "category": "", "category_label": "",
                        "tier": "", "weight": weight})
    return out


LEVELS = ("低", "中", "高")
LABEL_KEYS = {
    "顺蛆": "shun",
    "劳保": "laobao",
    "自恨": "zihen",
    "粉蛆": "fen",
    "仇恨": "chou",
}


def _level(row) -> tuple[str, int]:
    """级别看单条词条的权重档位（不是总分，总分有叠加）。"""
    try:
        signals = json.loads(row["signals"] or "[]")
    except (json.JSONDecodeError, TypeError):
        return "低", 0
    best = max(
        (
            float(s.get("weight") or 0)
            for s in signals
            if str(s.get("code") or "").startswith("lex:")
        ),
        default=0.0,
    )
    if best >= 4.5:
        return "高", 3
    if best >= 3.0:
        return "中", 2
    if best > 0:
        return "低", 1
    return "低", 0


def _payload(row, entries, me: str, tz) -> dict:
    text = row["text"] or ""
    evid = evidence(row)
    replies = _handles(row["reply_to"] if "reply_to" in row.keys() else "")
    own = bool(me) and any(h.casefold() == me.casefold() for h in replies)
    handle = row["screen_name"] or ""
    platform = platforms.normalize(row["platform"] if "platform" in row.keys() else "x")
    pinfo = platforms.info(platform)
    if platform == "bilibili":
        author_id = row["author_id"] or ""
        author_url = (
            f"https://space.bilibili.com/{author_id}" if author_id.isdigit() else ""
        )
    else:
        author_url = f"https://x.com/{handle}" if handle else ""
    level, level_rank = _level(row)
    labels = [x for x in (row["labels"] or "").split(",") if x]
    return {
        "id": row["id"],
        "score": round(float(row["score"] or 0), 1),
        "suggested": row["suggested"] or "ignore",
        "status": row["status"],
        "screen_name": handle,
        "name": (row["a_name"] if "a_name" in row.keys() else "") or "",
        "avatar": (row["a_avatar"] if "a_avatar" in row.keys() else "") or "",
        "author_id": row["author_id"] or "",
        "author_url": author_url,
        "platform": platform,
        "platform_label": pinfo["label"],
        "platform_short": pinfo["short"],
        "platform_color": pinfo["color"],
        "platform_bg": pinfo["bg"],
        "url": row["url"] or "",
        "time": _fmt(row["created_at"], tz),
        "ts": row["created_at"] or "",
        "imported": _fmt(row["imported_at"], tz),
        "imported_raw": row["imported_at"] or "",
        "text": mask_text(text, entries),
        "evidence": mask_evidence(evid, entries),
        "tags": _tags(row, entries),
        "labels": labels,
        "level": level,
        "level_rank": level_rank,
        "opinion_only": bool(row["opinion_only"]) and float(row["opinion"] or 0) > 0,
        "locked": bool(row["locked"]) if "locked" in row.keys() else False,
        # 大模型判定：只展示，不影响分数/归属
        "llm_score": float(row["llm_score"]) if "llm_score" in row.keys() else 0.0,
        "llm_labels": [
            x for x in (row["llm_labels"] or "").split(",") if x
        ]
        if "llm_labels" in row.keys()
        else [],
        "llm_reason": (row["llm_reason"] or "") if "llm_reason" in row.keys() else "",
        "llm_at": _fmt(row["llm_at"], tz) if "llm_at" in row.keys() else "",
        "archived": False,
        "restorable": row["status"] in HANDLED_STATUSES,
        "reply_to": ",".join(replies),
        "own_thread": own,
    }


ALL_STATUSES = ("new", "kept", "ignored", "false_positive", "actioned")
HANDLED_STATUSES = ("ignored", "false_positive", "actioned")


def collect_items(
    cfg: Config,
    entries: list,
    only: str,
    query: str,
    tz,
    sort: str = "score",
    platform: str = "",
) -> list[dict]:
    with Store(cfg.db_path) as store:
        me = store.me()
        if only == "handled":
            statuses = HANDLED_STATUSES
        elif only in ("pending", "block", "review"):
            statuses = ("new", "kept")
        else:
            statuses = ALL_STATUSES
        rows = store.browse(statuses=statuses, limit=400, platform=platform)
        payloads = [_payload(r, entries, me, tz) for r in rows]
        if only == "handled":
            # 已忽略的条目在回收站里，一起列出来，每条可以恢复
            for raw in store.archived_list(200):
                archived = _payload(raw, entries, me, tz)
                archived["archived"] = True
                archived["restorable"] = True
                payloads.append(archived)

    if only in ("block", "review"):
        payloads = [p for p in payloads if p["suggested"] == only]
    needle = (query or "").strip().casefold()
    if needle:
        payloads = [
            p
            for p in payloads
            if needle in (p["text"] or "").casefold()
            or needle in (p["screen_name"] or "").casefold()
            or needle in (p["author_id"] or "").casefold()
            or needle in " ".join(p["labels"]).casefold()
        ]

    if sort == "time":
        # 按**收入时间**排：新进来的在最上面。
        # 用发帖时间排的话，老推文后采到时会被埋到下面，看不到刚收的东西。
        # 同一秒进来的再按发帖时间排，免得批量导入时顺序乱跳。
        payloads.sort(
            key=lambda p: (p["imported_raw"] or "", p["ts"] or ""),
            reverse=True,
        )
    elif sort == "posted":
        # 想按推文本身的时间看就选这个；拿不到发帖时间的沉到最后
        payloads.sort(key=lambda p: (p["ts"] or ""), reverse=True)
    elif sort == "level":
        payloads.sort(key=lambda p: (p["level_rank"], p["score"]), reverse=True)
    else:
        payloads.sort(key=lambda p: p["score"], reverse=True)
    return payloads


# ———————————————————————— 动作 ————————————————————————
# 界面默认就是真执行，而且**点了就执行**：不再有"真执行"开关，也不再弹二次确认。
# （以前每次动手前都要 confirm=true，用户嫌烦；风险自负，改成一次点击即执行。）
def do_action(app: App, item_id: str, action: str, live: bool, confirm: bool = True) -> dict:
    # 忽略 / 误报 = 搬进回收站（「已处理」里可以恢复），并留墓碑防复活
    if action in ("ignore", "false_positive"):
        with Store(app.cfg.db_path) as store:
            removed = store.delete_item(item_id)
        if not removed:
            return {"ok": False, "message": "这条已经不在了"}
        text = "已忽略（可在「已处理」里恢复）" if action == "ignore" else "已标为误报并收起"
        return {"ok": True, "message": text}

    if action == "restore":
        with Store(app.cfg.db_path) as store:
            ok = store.restore_item(item_id)
        return {
            "ok": ok,
            "message": "已恢复回「待处理」" if ok else "回收站里没有这条",
        }

    cfg = app.cfg
    with Store(cfg.db_path) as store:
        row = store.item(item_id)
        platform = (row["platform"] if row is not None else "x") or "x"
        author_id = (row["author_id"] if row is not None else "") or ""
    # B 站条目走 B 站的拉黑接口。以前一律走推特那边，拿 B 站 uid 去 x.com 查人，
    # 结果就是「拉黑失败：HTTP 404 User not found」。
    if platform == "bilibili":
        if action != "block":
            return {"ok": False, "message": "B 站条目只支持拉黑 / 忽略 / 删除"}
        res = bili.block_many(cfg, [author_id])
        if res.get("ok"):
            with Store(cfg.db_path) as store:
                store.mark_actioned(author_id)
        return {"ok": bool(res.get("ok")), "message": res.get("message", "")}

    with Store(cfg.db_path) as store:
        executor = Executor(cfg, store, None)
        plan = executor.plan_items(action, [item_id])
        if not plan.rows:
            reason = plan.skipped[0]["why"] if plan.skipped else "闸门拦下了"
            return {"ok": False, "message": reason}
        # 先过闸门再要 cookie：被拦下的条目不该报"没 cookie"
        executor.api = app.api()
        results = executor.execute(plan, confirm=True)
    res = results[0] if results else {"ok": False, "detail": "没有结果"}
    return {
        "ok": bool(res.get("ok")),
        "message": "拉黑成功" if res.get("ok") else f"拉黑失败：{res.get('detail', '')}",
    }


def start_batch(app: App, action: str, ids: list[str], live: bool, confirm: bool = True) -> dict:
    if not ids:
        return {"ok": False, "message": "没勾选任何条目"}

    # 拉黑要按平台分开：B 站条目用 B 站接口，推特的照旧走 X API。
    # （混在一起的话，B 站 uid 会被拿去 x.com 查人 → 404 User not found）
    bili_note = ""
    if action == "block":
        bili_ids: list[str] = []
        x_ids: list[str] = []
        with Store(app.cfg.db_path) as store:
            for item_id in ids:
                row = store.item(item_id)
                platform = (row["platform"] if row is not None else "x") or "x"
                (bili_ids if platform == "bilibili" else x_ids).append(item_id)
        if bili_ids:
            mids = []
            with Store(app.cfg.db_path) as store:
                for item_id in bili_ids:
                    row = store.item(item_id)
                    if row is not None and row["author_id"]:
                        mids.append(str(row["author_id"]))
            res = bili.block_many(app.cfg, mids)
            bili_note = res.get("message", "")
            ids = x_ids
        if not ids:
            return {"ok": True, "message": bili_note or "没有要拉黑的推特账号"}

    with app._lock:
        if app.job and app.job.running:
            return {"ok": False, "message": "上一批还在跑，等它结束"}
        app.job = Job(label="拉黑", total=len(ids))
        job = app.job
    threading.Thread(
        target=_run_batch, args=(app, job, action, ids), daemon=True
    ).start()
    return {"ok": True, "async": True, "message": f"开始拉黑 {len(ids)} 人" + (f"；{bili_note}" if bili_note else "")}


def _run_batch(app: App, job: Job, action: str, ids: list[str]) -> None:
    cfg = app.cfg  # 真执行
    try:
        api = None  # 真的要动账号时才建：全是"跳过"的一批不该因为没 cookie 而失败
        with Store(cfg.db_path) as store:
            executor = Executor(cfg, store, None)
            for index, item_id in enumerate(ids):
                plan = executor.plan_items(action, [item_id])
                if not plan.rows:
                    job.skipped += 1
                    if plan.skipped:
                        job.messages.append(str(plan.skipped[0]["why"])[:120])
                else:
                    try:
                        if api is None:
                            api = app.api()
                            executor.api = api
                        executor.execute(plan, confirm=True)
                        job.ok += 1
                    except (ActionRefused, XError) as exc:
                        job.failed += 1
                        job.messages.append(str(exc)[:120])
                        if isinstance(exc, AuthError) or "ck 已失效" in str(exc):
                            job.error = "ck 失效，已停止"
                            job.done += 1
                            break
                job.done += 1
                if index < len(ids) - 1:
                    time.sleep(max(0.0, cfg.actions.rate_limit_seconds))
    except Exception as exc:  # noqa: BLE001 - 后台线程不能把异常吞掉不报
        job.error = str(exc)[:200]
        traceback.print_exc()
    finally:
        job.running = False


_OPENABLE_HOSTS = (
    "x.com",
    "twitter.com",
    "pbs.twimg.com",
    "bilibili.com",
    "b23.tv",
    "hdslb.com",
)

# —— 网页图标（任务栏 / 窗口用的是页面 favicon，不是 exe 图标）——
_favicon_cache: dict[str, bytes] = {}


def _asset_ico() -> Path | None:
    """找 assets/maggot.ico：打包后在 _MEIPASS，源码运行时在仓库根。"""
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    roots.append(Path(__file__).resolve().parents[1])
    for root in roots:
        path = root / "assets" / "maggot.ico"
        if path.exists():
            return path
    return None


def _favicon_png(size: int = 128) -> bytes:
    """从 .ico 里抠出指定尺寸的 PNG（ICO 里存的就是 PNG，直接切片）。"""
    key = f"{size}"
    if key in _favicon_cache:
        return _favicon_cache[key]
    path = _asset_ico()
    if not path:
        return b""
    try:
        data = path.read_bytes()
        count = struct.unpack("<H", data[4:6])[0]
        best = None
        for i in range(count):
            entry = 6 + 16 * i
            w = data[entry] or 256
            length = struct.unpack("<I", data[entry + 8 : entry + 12])[0]
            offset = struct.unpack("<I", data[entry + 12 : entry + 16])[0]
            if w == size:
                best = data[offset : offset + length]
                break
            if w >= 64 and best is None:
                best = data[offset : offset + length]
        if not best:
            return b""
        _favicon_cache[key] = best
        return best
    except Exception:  # noqa: BLE001
        return b""


def _openable(url: str) -> bool:
    """只允许让本机 ShellExecute 打开 X 的链接，别把 /api/open 变成任意命令执行。"""
    if not url or len(url) > 2000:
        return False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _OPENABLE_HOSTS)


# ———————————————————————— HTTP ————————————————————————
class Handler(BaseHTTPRequestHandler):
    server_version = "maggot"
    protocol_version = "HTTP/1.1"
    timeout = 20

    # 扩展在 x.com / bilibili.com 页面上跑，从它往 127.0.0.1 发请求是跨域，
    # 服务端必须按 Origin 放行。这张表来自 platforms.py ——
    # 以前这里只写了 X 的 5 个源，加了 B 站却忘了加，表现就是
    # 「B 站页面里胶囊有、但一条都送不进软件」（浏览器的 CORS 直接拦掉）。
    ALLOWED_ORIGINS = platforms.allowed_origins()

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:  # 安静点
        pass

    # —— 基础 ——
    def _origin(self) -> str:
        origin = (self.headers.get("Origin") or "").strip()
        return origin if origin in self.ALLOWED_ORIGINS else ""

    def _cors(self) -> None:
        origin = self._origin()
        if not origin:
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "content-type, x-maggot-token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "600")

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        try:
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _html(self, page: str, status: int = 200) -> None:
        self._send(status, page.encode("utf-8"), "text/html; charset=utf-8")

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _token_ok(self, provided: str) -> bool:
        return bool(provided) and hmac.compare_digest(str(provided), self.app.token)

    def _bridge_ok(self, provided: str) -> bool:
        """采集器的固定口令（config.toml 的 [bridge] token）。本机约定值，不是密钥。"""
        return bool(provided) and hmac.compare_digest(
            str(provided), self.app.cfg.bridge_token
        )

    # —— GET ——
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._json({"ok": False, "message": "只接受本机访问"}, 403)
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        token = (query.get("t") or [""])[0]

        if parsed.path in ("/", "/index.html"):
            if not self._token_ok(token):
                return self._json({"ok": False, "message": "token 不对"}, 403)
            return self._send(200, PAGE.replace("__TOKEN__", self.app.token).encode("utf-8"),
                              "text/html; charset=utf-8")
        if parsed.path in ("/favicon.ico", "/favicon.png"):
            # 任务栏 / 窗口标题栏的图标来自页面 favicon，不是 exe 图标。
            # 不带 token：浏览器取 favicon 时不会带查询串。
            png = _favicon_png(128)
            if png:
                return self._send(200, png, "image/png")
            return self._send(404, b"", "image/png")
        if parsed.path == "/api/ping":
            # 采集器用它判断「软件开着没 + 口令对不对」。不回任何数据。
            provided = token or (self.headers.get("X-Maggot-Token") or "")
            return self._json(
                {
                    "ok": True,
                    "name": "fuck-maggot",
                    "auth": self._bridge_ok(provided) or self._token_ok(provided),
                }
            )
        if parsed.path == "/notifications":
            # 本机自测页：一段假的 X 通知流，用来看采集器把分数/标签画成什么样。
            # 静态页面、不含任何数据，所以不要求 token。
            return self._html(MOCK_PAGE)
        if not self._token_ok(token):
            return self._json({"ok": False, "message": "token 不对"}, 403)
        if parsed.path == "/api/cookies":
            # 把已经存过的那份 cookie 原样回给设置弹窗（默认文本），
            # 用户点开就能看见、改几个字再存，不用重新去 F12 复制
            platform = platforms.normalize((query.get("platform") or ["x"])[0])
            path = Path(self.app.cfg.cookies_path_for(platform))
            if not path.exists():
                return self._json({"ok": True, "text": "", "exists": False})
            try:
                jar = load_cookies(path)
            except SystemExit:
                return self._json({"ok": True, "text": "", "exists": True})
            text = "; ".join(f"{k}={v}" for k, v in sorted(jar.items()))
            return self._json({"ok": True, "text": text, "exists": True})
        if parsed.path == "/api/diag":
            return self._json(self._ingest_diag())
        if parsed.path == "/api/llm":
            return self._json({"ok": True, "llm": self._llm_payload()})
        if parsed.path == "/api/state":
            return self._json(self._state())
        if parsed.path == "/api/items":
            only = (query.get("only") or ["all"])[0]
            needle = (query.get("q") or [""])[0]
            sort = (query.get("sort") or ["score"])[0]
            platform = (query.get("platform") or [""])[0]
            if platform == "all":
                platform = ""
            tz = _tz(self.app.cfg.timezone)
            items = collect_items(
                self.app.cfg, self.app.entries, only, needle, tz, sort, platform
            )
            return self._json({"ok": True, "items": items})
        if parsed.path == "/api/raw":
            item_id = (query.get("id") or [""])[0]
            with Store(self.app.cfg.db_path) as store:
                row = store.item(item_id)
            if row is None:
                return self._json({"ok": False, "message": "没有这条"})
            return self._json(
                {"ok": True, "text": row["text"], "evidence": evidence(row)}
            )
        if parsed.path == "/api/job":
            with self.app._lock:
                job = self.app.job
            return self._json({"ok": True, "job": job.snapshot() if job else None})
        if parsed.path == "/api/lexicon":
            return self._json(self._lexicon_state())
        if parsed.path == "/api/actions":
            return self._json(self._action_log())
        return self._json({"ok": False, "message": "not found"}, 404)

    # —— POST ——
    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return self._json({"ok": False, "message": "只接受本机访问"}, 403)
        parsed = urlparse(self.path)
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return self._json({"ok": False, "message": "请求体不是 JSON"}, 400)

        token = (parse_qs(parsed.query).get("t") or [""])[0] or str(payload.get("token", ""))
        token = token or (self.headers.get("X-Maggot-Token") or "")

        if parsed.path == "/api/score":
            # 采集器用它就地打分（页面里显示分数/标签），不落库
            if not (self._bridge_ok(token) or self._token_ok(token)):
                return self._json({"ok": False, "message": "来源不可信"}, 403)
            return self._json(self._wrap(lambda: self._score(payload)))

        if parsed.path == "/api/ingest":
            # 三条路都放行：
            #   1) 来自 x.com 页面的 fetch（Origin 伪造不了）
            #   2) 采集器用 GM_xmlhttpRequest 带 bridge 口令（绕开 x.com 的 CSP）
            #   3) 本机脚本带界面 token
            if not (
                self._origin()
                or self._bridge_ok(token)
                or self._token_ok(token)
            ):
                return self._json({"ok": False, "message": "来源不可信"}, 403)
            return self._json(self._wrap(lambda: self._ingest(payload)))

        if not self._token_ok(token):
            return self._json({"ok": False, "message": "token 不对"}, 403)

        action = str(payload.get("action") or "")
        live = bool(payload.get("live"))
        confirm = bool(payload.get("confirm"))

        if parsed.path == "/api/action":
            item_id = str(payload.get("item_id") or "")
            return self._json(self._wrap(lambda: do_action(self.app, item_id, action, live, confirm)))
        if parsed.path == "/api/paste":
            return self._json(self._wrap(lambda: self._paste(payload)))
        if parsed.path == "/api/lexicon":
            return self._json(self._wrap(lambda: self._lexicon_update(payload)))
        if parsed.path == "/api/clear":
            return self._json(self._wrap(lambda: self._clear(payload)))
        if parsed.path == "/api/ignore_safe":
            return self._json(self._wrap(lambda: self._ignore_safe()))
        if parsed.path == "/api/batch":
            ids = [str(i) for i in (payload.get("ids") or []) if i]
            if action == "restore":
                restored = 0
                with Store(self.app.cfg.db_path) as store:
                    for item_id in ids:
                        if store.restore_item(item_id):
                            restored += 1
                return self._json(
                    {"ok": True, "message": f"已恢复 {restored} 条回待处理"}
                )
            if action in ("ignore", "false_positive"):
                deleted = 0
                with Store(self.app.cfg.db_path) as store:
                    for item_id in ids:
                        if store.delete_item(item_id):
                            deleted += 1
                return self._json({"ok": True, "message": f"已删除 {deleted} 条"})
            return self._json(self._wrap(lambda: start_batch(self.app, action, ids, live, confirm)))
        if parsed.path == "/api/llm_models":
            base = str(payload.get("base_url") or "").strip()
            key = str(payload.get("api_key") or "").strip()
            return self._json(self._llm_models(base, key))
        if parsed.path == "/api/llm_test":
            return self._json(self._wrap(lambda: self._llm_test()))
        if parsed.path == "/api/llm_config":
            return self._json(self._wrap(lambda: self._llm_save(payload)))
        if parsed.path == "/api/llm_classify":
            ids = [str(i) for i in (payload.get("ids") or []) if i]
            return self._json(self._wrap(lambda: self._llm_classify(ids)))
        if parsed.path == "/api/llm_attack":
            text = str(payload.get("text") or "").strip()
            return self._json(self._wrap(lambda: self._llm_attack(text)))
        if parsed.path == "/api/bili_reply":
            item_id = str(payload.get("item_id") or "")
            content = str(payload.get("content") or "").strip()
            return self._json(self._wrap(lambda: self._reply(item_id, content)))
        if parsed.path == "/api/bili_report":
            ids = [str(i) for i in (payload.get("ids") or []) if i]
            reason = int(payload.get("reason") or 4)
            return self._json(self._wrap(lambda: self._bili_report(ids, reason)))
        if parsed.path == "/api/bili_delete":
            # 删 B 站评论（真删，服务端权限说话）。先删平台那边的，成功了再从库里收起。
            ids = [str(i) for i in (payload.get("ids") or []) if i]
            return self._json(self._wrap(lambda: self._bili_delete(ids)))
        if parsed.path == "/api/setup":
            return self._json(self._setup(payload))
        if parsed.path == "/api/open":
            return self._json(self._open_url(payload))
        if parsed.path == "/api/purge_nolink":
            with Store(self.app.cfg.db_path) as store:
                removed = store.delete_nolink()
            return self._json(
                {"ok": True, "message": f"清掉 {removed} 条定位不到原帖的条目"}
            )
        return self._json({"ok": False, "message": "not found"}, 404)

    # —— 大模型 ——
    def _llm_payload(self) -> dict:
        llm = self.app.cfg.llm
        return {
            "enabled": bool(llm.enabled),
            "base_url": llm.base_url,
            "model": llm.model,
            # 本机应用，key 回给界面直接显示（用户要求「打开设置能看到 key」）
            "api_key": llm.api_key,
            "has_key": bool(llm.api_key),
            "key_hint": (llm.api_key[:4] + "…" + llm.api_key[-4:]) if len(llm.api_key) >= 10 else "",
            "auto_per_ingest": llm.auto_per_ingest,
            "temperature": llm.temperature,
            "ready": llm.ready,
            "done": self.app.llm_done,
            "error": self.app.llm_error,
        }

    def _llm_save(self, payload: dict) -> dict:
        values: dict = {}
        for key in ("enabled", "base_url", "model", "auto_per_ingest", "temperature"):
            if key in payload:
                values[key] = payload[key]
        # 空字符串 = 不改（界面上原来那次留空语义；要清空请用 clear_key）
        raw_key = str(payload.get("api_key") or "").strip()
        if raw_key:
            values["api_key"] = raw_key
        if payload.get("clear_key"):
            values["api_key"] = ""
        if "base_url" in values:
            values["base_url"] = llm_mod.normalize_base(str(values["base_url"]))
        llm_mod.save_config(self.app.cfg.root, values)
        self.app.cfg = load_config(self.app.cfg.root)
        return {"ok": True, "message": "大模型配置已保存", "llm": self._llm_payload()}

    def _llm_models(self, base_url: str, api_key: str) -> dict:
        """拉模型列表（未保存也能拉：把界面里刚填的值传进来）。"""
        try:
            models = llm_mod.list_models(self.app.cfg, base_url, api_key)
        except llm_mod.LlmError as exc:
            return {"ok": False, "message": str(exc), "models": []}
        current = self.app.cfg.llm.model
        return {
            "ok": True,
            "models": models,
            "current": current,
            "message": f"取到 {len(models)} 个模型",
        }

    def _llm_test(self) -> dict:
        if not self.app.cfg.llm.ready:
            return {"ok": False, "message": "先打开开关、填好接口地址 / Key / 模型名再测"}
        return llm_mod.test_connection(self.app.cfg)

    def _llm_classify(self, ids: list[str]) -> dict:
        llm = self.app.cfg.llm
        if not llm.ready:
            return {"ok": False, "message": "大模型没配置好：设置 →「大模型」里打开开关并填 Key"}
        results = []
        with Store(self.app.cfg.db_path) as store:
            for item_id in ids:
                # 已处理的条目在回收站里，store.item() 查不到 —— 用 item_text_any
                text = store.item_text_any(item_id)
                if text is None:
                    continue
                try:
                    got = llm_mod.classify(self.app.cfg, text)
                except llm_mod.LlmError as exc:
                    results.append({"id": item_id, "ok": False, "message": str(exc)})
                    continue
                # 只记结果，不动分数/状态（用户：判定完先别执行操作）
                store.save_llm_verdict(
                    item_id, got.get("score") or 0, got.get("labels") or [], got.get("reason") or ""
                )
                results.append({"id": item_id, "ok": True, **got})
        ok = sum(1 for r in results if r["ok"])
        if not results:
            return {"ok": False, "message": "没有要判定的条目（可能已经不在库里了）"}
        if ok == 0:
            return {"ok": False, "message": results[0].get("message") or "判定失败", "results": results}
        first = next((r for r in results if r["ok"]), {})
        labels = "/".join(first.get("labels") or []) or "无标签"
        return {
            "ok": True,
            "message": f"AI 判定：{first.get('score', 0):.1f} 分 · {labels}",
            "results": results,
        }

    def _llm_attack(self, text: str) -> dict:
        if not self.app.cfg.llm.ready:
            return {"ok": False, "message": "大模型没配置好：设置 →「大模型」里打开开关并填 Key"}
        try:
            out = llm_mod.attack(self.app.cfg, text)
        except llm_mod.LlmError as exc:
            return {"ok": False, "message": str(exc)}
        if not out:
            return {"ok": False, "message": "模型没返回内容"}
        return {"ok": True, "text": out}

    # —— 大模型：只手动 ——
    # 用户明确要求「软件层面不要自动用 AI 判定」，所以采集时不会自动跑，
    # 只有卡片上的「AI 判定」按钮会调 /api/llm_classify。
    # （_queue_llm / _llm_worker 保留给将来加显式开关用，当前没有任何调用点）
    def _queue_llm(self, items: list[dict]) -> None:
        llm = self.app.cfg.llm
        if not llm.ready or not items:
            return
        cap = llm.auto_per_ingest or 20
        with self.app.llm_lock:
            self.app.llm_queue.extend(items[:cap])
            if self.app.llm_thread and self.app.llm_thread.is_alive():
                return
            self.app.llm_thread = threading.Thread(
                target=self._llm_worker, daemon=True, name="maggot-llm"
            )
            self.app.llm_thread.start()

    def _llm_worker(self) -> None:
        while True:
            with self.app.llm_lock:
                if not self.app.llm_queue:
                    return
                item_id, text = self.app.llm_queue.pop(0)
            try:
                got = llm_mod.classify(self.app.cfg, text)
            except llm_mod.LlmError as exc:
                self.app.llm_error = str(exc)[:200]
                continue
            try:
                with Store(self.app.cfg.db_path) as store:
                    if store.item(item_id) is not None:
                        store.save_llm_verdict(
                            item_id,
                            got.get("score") or 0,
                            got.get("labels") or [],
                            got.get("reason") or "",
                        )
                        self.app.llm_done += 1
                        self.app.llm_error = ""
            except Exception as exc:  # noqa: BLE001
                self.app.llm_error = str(exc)[:200]

    # —— 回复：B 站直接发；推特走「复制 + 打开推文页」——
    def _reply(self, item_id: str, content: str) -> dict:
        if not content:
            return {"ok": False, "message": "内容是空的"}
        with Store(self.app.cfg.db_path) as store:
            row = store.item(item_id)
        if row is None:
            return {"ok": False, "message": "这条不见了（可能已经处理过）"}
        platform = row["platform"] or "x"
        url = row["url"] or ""
        if platform != "bilibili":
            # 推特没有稳定可用的回复接口（要靠 graphql 的 queryId，随时会变），
            # 所以退一步：把写好的话复制到剪贴板 + 打开推文，你粘贴发送。
            if not url:
                return {"ok": False, "message": "这条没有推文链接"}
            copied = copy_text(content)
            opened = self._open_url({"url": url})
            if not opened.get("ok"):
                return {
                    "ok": copied,
                    "message": (
                        ("已复制到剪贴板，但打不开推文：" if copied else "打不开推文：")
                        + str(opened.get("message") or "")
                    ),
                }
            return {
                "ok": copied,
                "copied": copied,
                "opened": True,
                "message": "已复制到剪贴板并打开推文 —— 在回复框里 Ctrl+V 再发送",
            }

        res = bili.reply_to(self.app.cfg, row["id"], url, content)
        if res.get("ok"):
            with Store(self.app.cfg.db_path) as store:
                store.record_action(
                    str(row["author_id"] or ""),
                    "reply",
                    screen_name=str(row["screen_name"] or ""),
                    dry_run=False,
                    ok=True,
                    detail=content[:200],
                    item_id=item_id,
                    tweet_id=str(row["id"] or ""),
                    score=float(row["score"] or 0),
                    labels=str(row["labels"] or ""),
                    reason="已回复",
                    text=str(row["text"] or ""),
                    url=url,
                )
        return res

    # —— 举报 B 站评论（协议：api.bilibili.com/x/v2/reply/report）——
    def _bili_report(self, ids: list[str], reason: int = 4) -> dict:
        if not ids:
            return {"ok": False, "message": "没勾选任何评论"}
        rows: dict[str, dict] = {}
        pairs: list[tuple[str, str]] = []
        with Store(self.app.cfg.db_path) as store:
            for item_id in ids:
                row = store.item(item_id)
                if row is None or (row["platform"] or "x") != "bilibili":
                    continue
                rows[item_id] = {k: row[k] for k in row.keys()}
                pairs.append((item_id, row["url"] or ""))
        if not pairs:
            return {"ok": False, "message": "选中的里面没有 B 站评论"}
        res = bili.report_many(self.app.cfg, pairs, reason)
        label = bili.REPORT_REASONS.get(reason, str(reason))
        # 举报成功的：记一条处理记录（写「已举报」），再把条目收进「已处理」
        ok_ids = [r["id"] for r in res.get("results", []) if r.get("ok")]
        if ok_ids:
            archived = 0
            with Store(self.app.cfg.db_path) as store:
                for item_id in ok_ids:
                    row = rows.get(item_id) or {}
                    store.record_action(
                        str(row.get("author_id") or row.get("screen_name") or ""),
                        "report",
                        screen_name=str(row.get("screen_name") or ""),
                        dry_run=False,
                        ok=True,
                        detail=f"理由：{label}",
                        item_id=item_id,
                        tweet_id=str(row.get("id") or item_id),
                        score=float(row.get("score") or 0),
                        labels=str(row.get("labels") or ""),
                        reason="已举报",
                        text=str(row.get("text") or ""),
                        url=str(row.get("url") or ""),
                    )
                    store.delete_item(item_id)  # 进「已处理」，可恢复
                    archived += 1
            res["collected"] = archived
            if archived < len(ok_ids):
                # 极少数情况：举报时库里那条被别人（恢复/清空）动过，归档会落空
                res["message"] = (
                    str(res.get("message") or "")
                    + f"（{len(ok_ids) - archived} 条没归档成功，刷新看看）"
                )
        if res.get("ok"):
            res["message"] = f"{res['message']}（理由：{label}，已归入已处理）"
        return res

    # —— 删 B 站评论 ——
    def _bili_delete(self, ids: list[str]) -> dict:
        if not ids:
            return {"ok": False, "message": "没勾选任何评论"}
        pairs: list[tuple[str, str]] = []
        with Store(self.app.cfg.db_path) as store:
            for item_id in ids:
                row = store.item(item_id)
                if row is None:
                    continue
                if (row["platform"] or "x") != "bilibili":
                    continue
                pairs.append((item_id, row["url"] or ""))
        if not pairs:
            return {"ok": False, "message": "选中的里面没有 B 站评论"}
        res = bili.delete_many(self.app.cfg, pairs)
        # 删成功的，从「待处理」里收起来（进回收站，可恢复），免得界面上还挂着
        ok_ids = [r["id"] for r in res.get("results", []) if r.get("ok")]
        if ok_ids:
            with Store(self.app.cfg.db_path) as store:
                for item_id in ok_ids:
                    store.delete_item(item_id)
            res["collected"] = len(ok_ids)
        return res

    # —— 首次设置：手填 cookie ——
    def _setup(self, payload: dict) -> dict:
        platform = platforms.normalize(payload.get("platform") or "x")
        text = str(payload.get("cookies") or "").strip()
        if not text:
            return {"ok": False, "message": "先把 cookie 粘进来"}
        try:
            jar = parse_cookie_text(text)
        except Exception as exc:  # noqa: BLE001 - 用户粘什么都可能
            return {"ok": False, "message": f"解析失败：{exc}"}
        missing = missing_for(jar, platform)
        if missing:
            hint = (
                "至少要 SESSDATA 一项（B 站登录后 F12 → Application → Cookies）"
                if platform == "bilibili"
                else "至少要 auth_token 和 ct0 两项"
            )
            return {"ok": False, "message": f"缺 {', '.join(missing)} —— {hint}"}
        save_cookies(self.app.cfg.cookies_path_for(platform), jar)
        if platform != "x":
            with Store(self.app.cfg.db_path) as store:
                store.set_meta(f"ck_{platform}", "1")
                store.set_meta(f"ck_{platform}_n", str(len(jar)))
            return {
                "ok": True,
                "message": f"已保存 {platforms.label(platform)} cookie（{len(jar)} 项）",
            }
        app = self.app
        with app._lock:
            app._api = None  # 让下次 api() 用新 cookie 重新建
        handle = str(payload.get("handle") or "").strip().lstrip("@")
        user_id = XApi.own_user_id_from(jar)
        with Store(app.cfg.db_path) as store:
            if re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle or ""):
                store.set_my_handles([handle])
                store.set_meta("me_source", "manual")
            if user_id:
                store.set_meta("me_id", user_id)
        parts = ["已保存 cookie"]
        if handle:
            parts.append(f"我 @{handle}")
        if user_id:
            parts.append(f"id {user_id}")
        return {"ok": True, "message": " · ".join(parts), "user_id": user_id}

    # —— 用系统已经开着的浏览器打开链接 ——
    def _open_url(self, payload: dict) -> dict:
        url = str(payload.get("url") or "").strip()
        if not _openable(url):
            return {"ok": False, "message": "只允许打开 x.com / twitter.com 的链接"}
        try:
            # os.startfile → ShellExecute → 系统默认浏览器。
            # 那个浏览器已经开着的话就在里面开新标签，不会另起一个浏览器。
            os.startfile(url)  # noqa: S606
            return {"ok": True, "message": "已用系统浏览器打开"}
        except Exception as exc:  # noqa: BLE001 - 打不开就把原因给用户
            return {"ok": False, "message": f"打不开：{exc}"}

    @staticmethod
    def _wrap(fn) -> dict:
        try:
            return fn()
        except ActionRefused as exc:
            return {"ok": False, "message": str(exc)}
        except AuthError as exc:
            return {"ok": False, "message": f"认证失败：{exc}"}
        except XError as exc:
            return {"ok": False, "message": f"X 错误：{exc}"}
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "message": f"内部错误（{type(exc).__name__}）：{exc}",
                "trace": traceback.format_exc()[-800:],
            }

    # —— 采集上报 ——
    # —— 给采集器就地打分（页面上直接显示分数/标签）——
    def _score(self, payload: dict) -> dict:
        """不落库，纯打分。采集器拿它把标签和分数画到推文旁边。

        请求：{"items":[{"key":"1900...","text":"..."}]}
        返回：{"results":{"1900...":{"score":8.7,"suggested":"block",
                "labels":["顺蛆"],"level":"高","masked":"跨* 就是该 阉*"}}}
        """
        raw = payload.get("items")
        if not isinstance(raw, list):
            return {"ok": False, "message": "items 必须是数组"}
        app = self.app
        entries = app.entries
        clf = app.classifier()
        out: dict[str, dict] = {}
        for row in raw[:200]:
            if not isinstance(row, dict):
                continue
            key = str(row.get("key") or "")[:64]
            text = str(row.get("text") or "")[:4000]
            if not key:
                continue
            if not text.strip():
                out[key] = {
                    "score": 0.0,
                    "suggested": "ignore",
                    "labels": [],
                    "level": "低",
                    "locked": False,
                    "masked": "",
                }
                continue
            verdict = clf.classify(Item(id=key, text=text, author=Author(id="", screen_name="")))
            best = max(
                (float(s.weight) for s in verdict.signals if s.code.startswith("lex:")),
                default=0.0,
            )
            out[key] = {
                "score": round(float(verdict.score), 1),
                "suggested": verdict.suggested,
                "labels": list(verdict.labels),
                "level": "高" if best >= 4.5 else "中" if best >= 3.0 else "低",
                "locked": bool(verdict.locked),
                "masked": mask_text(text, entries),
            }
        return {"ok": True, "results": out}

    def _log_ingest(self, line: str) -> None:
        """把采集来的请求记一行到 data/ingest.log —— 用户说「收不到」时，
        这一行能立刻区分「请求根本没到」和「到了但被跳过」。"""
        try:
            path = Path(self.app.cfg.data_dir) / "ingest.log"
            if path.exists() and path.stat().st_size > 512_000:
                path.replace(path.with_suffix(".log.old"))
            stamp = time.strftime("%m-%d %H:%M:%S")
            with path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {line}\n")
        except Exception:
            pass

    def _ingest_diag(self) -> dict:
        """采集诊断：最近 40 行 ingest.log —— 判断「请求到底有没有到」。"""
        path = Path(self.app.cfg.data_dir) / "ingest.log"
        lines: list[str] = []
        if path.exists():
            try:
                with path.open("r", encoding="utf-8", errors="replace") as fh:
                    lines = fh.readlines()[-40:]
            except OSError:
                lines = []
        with Store(self.app.cfg.db_path) as store:
            ver = store.get_meta("collector_version", "")
            at = store.get_meta("collector_at", "")
        return {
            "ok": True,
            "collector": ver,
            "collector_at": _fmt(at, _tz(self.app.cfg.timezone)) if at else "",
            "log": [ln.rstrip("\n") for ln in lines],
            "log_path": str(path),
        }

    def _ingest(self, payload: dict) -> dict:
        raw_items = payload.get("items")
        if not isinstance(raw_items, list):
            self._log_ingest(f"ERROR: items 不是数组，类型为 {type(raw_items).__name__}，内容：{str(raw_items)[:200]}")
            return {"ok": False, "message": "items 必须是数组"}
        self._log_ingest(f"收到 {len(raw_items)} 条 · v{payload.get('script_version')} · {payload.get('platform')}")
        
        # 验证请求体完整性
        if not raw_items:
            self._log_ingest("WARNING: items 数组为空")
            return {"ok": True, "parsed": 0, "added": 0, "duplicate": 0, "skipped_self": 0, "classified": 0, "block": 0, "review": 0}

        me = str(payload.get("me") or "").strip().lstrip("@")
        cfg = self.app.cfg
        added = 0
        duplicate = 0
        skipped_self = 0
        fresh: list[tuple[str, str]] = []
        counts: dict[str, int] = {"total": 0, "block": 0, "review": 0, "ignore": 0}

        with Store(cfg.db_path) as store:
            # 采集器版本：改了逻辑但用户没点 ↻ 重载扩展时，这是唯一的证据
            ver = str(payload.get("script_version") or "").strip()[:20]
            if ver:
                store.set_meta("collector_version", ver)
                store.set_meta("collector_at", iso(now_utc()))
            plat = str(payload.get("platform") or "").strip()[:20]
            if plat:
                store.set_meta("collector_platform", plat)
            if me and re.fullmatch(r"[A-Za-z0-9_]{1,15}", me):
                if store.me() != me:
                    store.set_meta("me", me)
                    store.set_meta("me_source", "userscript")
                # 多号：见过一次就记下来，以后这个号发的东西也不会收
                store.add_my_handle(me)
            # 采集器顺手把「我自己的头像/昵称」送过来，界面右上角要显示
            profile = payload.get("me_profile") or {}
            if isinstance(profile, dict):
                name = str(profile.get("name") or "").strip()[:80]
                avatar = str(profile.get("avatar") or "").strip()[:500]
                p_handle = str(profile.get("screen_name") or "").strip()
                if name:
                    store.set_meta("me_name", name)
                if avatar:
                    store.set_meta("me_avatar", avatar)
                if re.fullmatch(r"[A-Za-z0-9_]{1,15}", p_handle or ""):
                    store.add_my_handle(p_handle)
            mine = store.my_handles()
            parse_errors = []
            for i, raw in enumerate(raw_items[:500]):
                if not isinstance(raw, dict):
                    parse_errors.append(f"[{i}] 不是dict: {type(raw).__name__}")
                    continue
                try:
                    item = Item.from_dict(raw)
                except (TypeError, ValueError) as e:
                    parse_errors.append(f"[{i}] 解析失败: {e} | keys: {list(raw.keys())[:10]}")
                    continue
                if not item.text and not item.author.screen_name:
                    parse_errors.append(f"[{i}] 无正文无作者: id={raw.get('id')}")
                    continue
                fix_author_from_url(item)
                # 自己的发言不收（采集器那边也会挡，这里是双保险）
                who = (item.author.screen_name or "").casefold()
                if mine and who and who in mine:
                    skipped_self += 1
                    continue
                if store.add_item(item):
                    added += 1
                    fresh.append((item.key, item.text))
            if added:
                counts = classify_pending(cfg, self.app.classifier(), store)

        if added:
            with self.app._lock:
                self.app.ingested += added
                self.app.last_ingest = time.time()
        # 大模型**不自动判定**（用户要求）：只在卡片上手动点「AI 判定」才跑
        log_msg = f"  结果：新增 {added} · 重复 {duplicate} · 自己 {skipped_self}"
        if parse_errors:
            log_msg += f" · 解析失败 {len(parse_errors)} 条"
            # 记录前 5 个错误供调试
            for err in parse_errors[:5]:
                self._log_ingest(f"    {err}")
        self._log_ingest(log_msg)

        return {
            "ok": True,
            "parsed": len(raw_items),
            "added": added,
            "duplicate": duplicate,
            "skipped_self": skipped_self,
            "classified": counts.get("total", 0),
            "block": counts.get("block", 0),
            "review": counts.get("review", 0),
            "me": me,
            # 采集器看到这个就会用 GM_cookie 把登录状态推过来，省得手动填
            "needs_cookies": self._needs_cookies(),
        }

    # —— 粘贴导入 ——
    def _paste(self, payload: dict) -> dict:
        text = str(payload.get("text") or "")
        if not text.strip():
            return {"ok": False, "message": "粘进来是空的"}
        items = parse_text(text, suffix="", kind=None)
        if not items:
            return {
                "ok": False,
                "message": "没解析出条目。支持：油猴导出的 JSON、JSONL、TSV、每行 @handle<TAB>正文",
            }

        cfg = self.app.cfg
        added = duplicate = skipped_self = 0
        counts: dict[str, int] = {"total": 0, "block": 0, "review": 0, "ignore": 0}
        with Store(cfg.db_path) as store:
            mine = store.my_handles()
            for item in items:
                fix_author_from_url(item)
                who = (item.author.screen_name or "").casefold()
                if mine and who and who in mine:
                    skipped_self += 1
                    continue
                if store.add_item(item):
                    added += 1
                else:
                    duplicate += 1
            if added:
                counts = classify_pending(cfg, self.app.classifier(), store)

        if added:
            with self.app._lock:
                self.app.ingested += added
                self.app.last_ingest = time.time()
        self._log_ingest(
            f"  结果：新增 {added} · 重复 {duplicate} · 自己 {skipped_self} · 判定 {counts.get('total', 0)}"
        )

        return {
            "ok": True,
            "parsed": len(items),
            "added": added,
            "duplicate": duplicate,
            "skipped_self": skipped_self,
            "classified": counts.get("total", 0),
            "block": counts.get("block", 0),
            "review": counts.get("review", 0),
        }
    # —— 词库 ——
    def _lexicon_state(self) -> dict:
        cfg = self.app.cfg
        custom, warnings = load_custom(cfg.lexicon_custom)
        custom_ids = {e.id for e in custom}
        entries = sorted(
            self.app.entries,
            key=lambda e: (-e.weight, e.category, e.pattern),
        )
        return {
            "ok": True,
            "custom": [e.to_dict() for e in custom],
            "all": [dict(e.to_dict(), custom=(e.id in custom_ids)) for e in entries],
            "total": len(entries),
            "path": str(cfg.lexicon_custom),
            "warnings": list(warnings) + list(self.app.lexicon_warnings),
            "categories": CATEGORY_LABELS,
            "labels": LABEL_KEYS,
        }

    def _reclassify(self) -> dict:
        with Store(self.app.cfg.db_path) as store:
            return classify_pending(self.app.cfg, self.app.classifier(), store, redo=True)

    def _lexicon_update(self, payload: dict) -> dict:
        cfg = self.app.cfg
        custom, _ = load_custom(cfg.lexicon_custom)
        action = str(payload.get("action") or "")

        if action == "add":
            raw = payload.get("entry") or {}
            pattern = str(raw.get("pattern") or "").strip()
            if not pattern:
                return {"ok": False, "message": "词不能为空"}
            draft = {
                "id": f"custom.{short_hash(pattern)}",
                "category": str(raw.get("category") or "custom"),
                "tier": str(raw.get("tier") or "harassment"),
                "kind": str(raw.get("kind") or "substring"),
                "pattern": pattern,
                "weight": raw.get("weight", 2.5),
                "note": str(raw.get("note") or "界面添加"),
            }
            parsed, warns = parse_entries([draft], origin="custom")
            if not parsed:
                return {"ok": False, "message": "；".join(warns) or "词条不合法"}
            entry = parsed[0]
            custom = [e for e in custom if e.id != entry.id] + [entry]
        elif action == "delete":
            target = str(payload.get("id") or "")
            if not target:
                return {"ok": False, "message": "缺 id"}
            before = len(custom)
            custom = [e for e in custom if e.id != target]
            if len(custom) == before:
                return {"ok": False, "message": "没找到这条"}
        elif action != "reclassify":
            return {"ok": False, "message": f"不认识的动作 {action!r}"}

        if action in ("add", "delete"):
            save_custom(cfg.lexicon_custom, custom)
        self.app.reload_lexicon()
        counts = self._reclassify()
        return {
            "ok": True,
            "message": f"已保存，重新判定 {counts.get('total', 0)} 条",
            "counts": counts,
            "custom": len(custom),
        }

    # —— 处理记录 ——
    def _action_log(self) -> dict:
        tz = _tz(self.app.cfg.timezone)
        with Store(self.app.cfg.db_path) as store:
            rows = store.action_log(500)
            stats = store.action_stats()
        entries = self.app.entries
        items = []
        for row in rows:
            items.append(
                {
                    "id": row["id"],
                    "at": _fmt(row["at"], tz),
                    "action": row["action"] or "",
                    "screen_name": row["screen_name"] or row["user_id"] or "",
                    "user_id": row["user_id"] or "",
                    "tweet_id": row["tweet_id"] or "",
                    "url": row["url"] or "",
                    "score": round(float(row["score"] or 0), 1),
                    "labels": [x for x in (row["labels"] or "").split(",") if x],
                    "reason": mask_evidence(row["reason"] or "", entries),
                    "text": mask_text(row["text"] or "", entries),
                    "dry_run": bool(row["dry_run"]),
                    "ok": bool(row["ok"]),
                    "detail": row["detail"] or "",
                }
            )
        return {"ok": True, "items": items, "stats": stats}

    # —— 一键忽略低分 ——
    def _ignore_safe(self) -> dict:
        with Store(self.app.cfg.db_path) as store:
            deleted = store.ignore_safe()
            remaining = store.stats()["items"]
        return {
            "ok": True,
            "deleted": deleted,
            "remaining": remaining,
            "message": f"已忽略并删除 {deleted} 条低分内容，还剩 {remaining} 条",
        }

    # —— 清空 ——
    def _clear(self, payload: dict) -> dict:
        scope = str(payload.get("scope") or "safe")
        if scope not in ("safe", "all"):
            return {"ok": False, "message": f"不认识的范围 {scope!r}"}
        with Store(self.app.cfg.db_path) as store:
            deleted = store.clear(scope)
            remaining = store.stats()["items"]
        label = "全部" if scope == "all" else "安全内容"
        return {
            "ok": True,
            "deleted": deleted,
            "remaining": remaining,
            "message": f"已清空{label} {deleted} 条，还剩 {remaining} 条",
        }

    # —— 状态 ——
    def _bili_profile(self) -> dict:
        """我自己的 B 站账号：缓存 10 分钟，取不到就返回空（界面显示「未设置」）。"""
        app = self.app
        try:
            path = Path(app.cfg.cookies_path_for("bilibili"))
        except Exception:  # noqa: BLE001
            return {}
        if not path.exists():
            return {}
        now = time.time()
        if app.bili_profile and now - app.bili_profile_at < 600:
            return app.bili_profile
        if not app.bili_profile_lock.acquire(blocking=False):
            return app.bili_profile  # 正在取，先用旧的
        try:
            prof = bili.nav_profile(app.cfg)
            app.bili_profile = prof or {}
            app.bili_profile_at = now
        except Exception:  # noqa: BLE001 - 网络问题不该拖垮界面
            app.bili_profile_at = now
        finally:
            app.bili_profile_lock.release()
        return app.bili_profile or {}

    def _state(self) -> dict:
        with Store(self.app.cfg.db_path) as store:
            stats = store.stats()
            me = store.me()
            ignorable = store.count_ignorable()
            me_name = store.get_meta("me_name", "")
            me_avatar = store.get_meta("me_avatar", "")
            me_id = store.get_meta("me_id", "")
            nolink = store.count_nolink()
            collector = store.get_meta("collector_version", "")
            collector_at = store.get_meta("collector_at", "")
        if not me_id:
            me_id = self._read_own_id()
            if me_id:
                with Store(self.app.cfg.db_path) as store:
                    store.set_meta("me_id", me_id)
        out = {
            "ok": True,
            "review": stats["review"],
            "block": stats["block"],
            "handled": stats["handled"],
            "items": stats["items"],
            "ignorable": ignorable,
            "nolink": nolink,
            "lexicon": len(self.app.entries),
            "custom_lexicon": len(load_custom(self.app.cfg.lexicon_custom)[0]),
            "me": me,
            "me_name": me_name,
            "me_avatar": me_avatar,
            "me_id": me_id,
            "needs_cookies": self._needs_cookies(),
            "dry_run": self.app.cfg.actions.dry_run,
            "rate": self.app.cfg.actions.rate_limit_seconds,
            "cap": self.app.cfg.actions.daily_cap,
            "real_used": stats["actions_real"],
            "ingested": self.app.ingested,
            "last_ingest": int(time.time() - self.app.last_ingest) if self.app.last_ingest else -1,
            # 软件重启后内存里的计数会清零，但库里的 collector_at 还在 ——
            # 界面上「采集器未连接」应该看这个，不然重启一次就误报一次
            "collector_at": collector_at,
            "collector_at_local": _fmt(collector_at, _tz(self.app.cfg.timezone))
            if collector_at
            else "",
            "collector": collector,
            "bili": self._bili_profile(),
            "llm": self._llm_payload(),
        }
        with self.app._lock:
            job = self.app.job
        out["job"] = job.snapshot() if job else None
        return out

    def _needs_cookies(self) -> bool:
        path = self.app.cfg.cookies_path
        if not Path(path).exists():
            return True
        try:
            jar = load_cookies(path)
        except SystemExit:
            return True
        return bool(missing_required(jar))

    def _read_own_id(self) -> str:
        """从本地 twid cookie 读自己的 user_id（不发请求）。"""
        try:
            jar = load_cookies(self.app.cfg.cookies_path)
        except SystemExit:
            return ""
        return XApi.own_user_id_from(jar)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# Windows 有时候会把某段端口"预留"掉（Hyper-V / WinNAT / Docker），
# 表现是 bind 时报 WinError 10013，而不是"端口被占用"。所以给一串候选，
# 油猴那边会按同样的顺序去探，探到哪个用哪个。
CANDIDATE_PORTS = (8765, 8766, 8767, 18080, 18888, 28888, 38777, 39321)


def _bind(host: str, wanted: int) -> ThreadingHTTPServer:
    order = [wanted] + [p for p in CANDIDATE_PORTS if p != wanted]
    for candidate in order:
        try:
            return _Server((host, candidate), Handler)
        except OSError:
            continue
    return _Server((host, 0), Handler)


def make_server(cfg: Config, *, host: str = "127.0.0.1", port: int | None = None,
                token: str | None = None, entries: list | None = None) -> ThreadingHTTPServer:
    if entries is None:
        entries, warnings = load_for(cfg)
    else:
        warnings = []
    if port is None:
        port = cfg.bridge_port
    app = App(
        cfg=cfg,
        entries=entries,
        token=token or secrets.token_urlsafe(24),
        lexicon_warnings=warnings,
    )
    httpd = _bind(host, port)
    httpd.app = app  # type: ignore[attr-defined]
    return httpd


def serve(cfg: Config, *, host: str = "127.0.0.1", port: int | None = None,
          open_browser: bool = True) -> None:
    wanted = cfg.bridge_port if port is None else port
    httpd = make_server(cfg, host=host, port=wanted)
    app: App = httpd.app  # type: ignore[attr-defined]
    actual_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/?t={app.token}"
    try:  # 让桌面版能认出来「已经有实例在跑」，别起两份服务抢同一个库
        from .desktop import write_lock

        write_lock(cfg, actual_port, app.token)
    except Exception:
        pass
    print(f"界面：{url}")
    print("     只绑本机；关掉这个窗口即停止。Ctrl+C 退出。")
    print(f"采集器：端口 {actual_port}，口令 {cfg.bridge_token}")
    if actual_port != wanted:
        print(
            f"[i] {wanted} 在本机绑不上（Windows 预留端口时会报 WinError 10013），"
            f"已改用 {actual_port}。"
        )
        print("    油猴会自动探测端口，一般不用管；要固定就改 config.toml 的 [bridge] port。")
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
        try:
            from .desktop import clear_lock

            clear_lock(cfg)
        except Exception:
            pass


# ———————————————————————— 页面 ————————————————————————
# 自测页：假的 X 通知流，结构照抄 x.com（article / data-testid），
# 用来验证采集器把分数标签画在哪、脱敏长什么样。地址：/notifications
MOCK_PAGE = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><title>蛆虫扫地机 · 自测页</title>
<style>
  body{background:#000;color:#e7e9ea;font:15px/1.5 system-ui,"Segoe UI",sans-serif;margin:0}
  .wrap{max-width:600px;margin:0 auto;border-left:1px solid #2f3336;border-right:1px solid #2f3336}
  article{display:flex;gap:12px;padding:12px 16px;border-bottom:1px solid #2f3336}
  .av{width:40px;height:40px;border-radius:50%;background:#333;flex:none}
  .main{flex:1;min-width:0}
  .head{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .name{font-weight:700}.handle,.dot{color:#71767b}
  [data-testid="tweetText"]{margin:4px 0;white-space:pre-wrap}
  .note{padding:10px 16px;color:#71767b;border-bottom:1px solid #2f3336;font-size:13px}
</style></head>
<body>
<div class="wrap">
  <div class="note">自测页：下面是假推文（结构同 x.com），包含引用推文、回复、误称和正常推文。
    装了扩展后，每条**自己的**头部那一行应该有胶囊：红=建议拉黑、琥珀=待复核、绿=安全。</div>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/bad_guy" data-testid="User-Name"><span class="name">坏人</span><span class="handle">@bad_guy</span></a>
        <span class="dot">·</span>
        <a href="/bad_guy/status/1900000000000000001"><time datetime="2026-12-01T03:00:00Z">2小时</time></a>
      </div>
      <div data-testid="tweetText">跨畜 就是该 阉了，去死吧</div>
    </div>
  </article>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/dog" data-testid="User-Name"><span class="name">路人</span><span class="handle">@dog</span></a>
        <span class="dot">·</span>
        <a href="/dog/status/1900000000000000002"><time datetime="2026-12-01T02:00:00Z">3小时</time></a>
      </div>
      <div data-testid="tweetText">你这种跨区就是傻逼</div>
    </div>
  </article>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/quoter" data-testid="User-Name"><span class="name">转推的人</span><span class="handle">@quoter</span></a>
        <span class="dot">· 2026年12月1日</span>
      </div>
      <div data-testid="tweetText">跨出你这种恶心东西，滚</div>
      <div class="quoted" role="link">
        <div class="head">
          <a href="/quoted" data-testid="User-Name"><span class="name">被引用的</span><span class="handle">@quoted</span></a>
          <span class="dot">·</span>
          <a href="/quoted/status/1900000000000000005"><time datetime="2026-11-30T23:00:00Z">11月30日</time></a>
        </div>
        <div data-testid="tweetText">跨畜就是该阉，去死</div>
      </div>
    </div>
  </article>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/replier" data-testid="User-Name"><span class="name">回复的人</span><span class="handle">@replier</span></a>
        <span class="dot">·</span>
        <a href="/replier/status/1900000000000000006"><time datetime="2026-12-01T00:10:00Z">7小时</time></a>
      </div>
      <div data-testid="tweetText">黑客跨畜我怕了</div>
    </div>
  </article>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/misgender" data-testid="User-Name"><span class="name">误称的人</span><span class="handle">@misgender</span></a>
        <span class="dot">·</span>
        <a href="/misgender/status/1900000000000000007"><time datetime="2026-12-01T00:40:00Z">5小时</time></a>
      </div>
      <div data-testid="tweetText">你就是个男的，别装了</div>
    </div>
  </article>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/linker" data-testid="User-Name"><span class="name">带链接的</span><span class="handle">@linker</span></a>
        <span class="dot">·</span>
        <a href="/linker/status/1900000000000000008"><time datetime="2026-12-01T00:45:00Z">5小时</time></a>
      </div>
      <div data-testid="tweetText">你是在找 <a href="https://bghtm.github.io/guichu/#/work/gc08">https://bghtm.github.io/guichu/#/work/gc08</a> 吧，跨畜</div>
    </div>
  </article>

  <article data-testid="tweet">
    <div role="link" class="wrapped">
      <div class="av"></div>
      <div class="main">
        <div class="head">
          <a href="/wrapped" data-testid="User-Name"><span class="name">被包住的</span><span class="handle">@wrapped</span></a>
          <span class="dot">·</span>
          <a href="/wrapped/status/1900000000000000009"><time datetime="2026-12-01T00:50:00Z">5小时</time></a>
        </div>
        <div data-testid="tweetText">整个卡片被 div[role=link] 包住，跨畜</div>
      </div>
    </div>
  </article>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <span class="dot">·</span>
        <a href="/noname/status/1900000000000000010"><time datetime="2026-12-01T00:55:00Z">5小时</time></a>
      </div>
      <div data-testid="tweetText">没有用户名元素的老结构，跨畜</div>
    </div>
  </article>

  <div data-testid="cellInnerDiv">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/cellcard" data-testid="User-Name"><span class="name">新结构</span><span class="handle">@cellcard</span></a>
        <span class="dot">·</span>
        <a href="/cellcard/status/1900000000000000011"><time datetime="2026-12-01T01:05:00Z">5小时</time></a>
      </div>
      <div data-testid="tweetText">推文不在 article 里了，跨畜</div>
    </div>
  </div>

  <div data-testid="cellInnerDiv">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/langcard" data-testid="User-Name"><span class="name">没 testid</span><span class="handle">@langcard</span></a>
        <span class="dot">·</span>
        <a href="/langcard/status/1900000000000000012"><time datetime="2026-12-01T01:10:00Z">5小时</time></a>
      </div>
      <div dir="auto" lang="zh">正文只有 lang 和 dir，没有 testid，跨畜</div>
    </div>
  </div>

  <div data-testid="cellInnerDiv">
    <div role="article" class="main">
      <div class="head">
        <span class="dot">↻ 转帖了</span>
      </div>
      <div class="head">
        <a href="/nested" data-testid="User-Name"><span class="name">嵌套卡片</span><span class="handle">@nested</span></a>
        <span class="dot">·</span>
        <a href="/nested/status/1900000000000000013"><time datetime="2026-12-01T01:15:00Z">5小时</time></a>
      </div>
      <div data-testid="tweetText">转帖套了两层容器，跨畜</div>
    </div>
  </div>

  <article data-testid="tweet">
    <div class="av"></div>
    <div class="main">
      <div class="head">
        <a href="/nice" data-testid="User-Name"><span class="name">好人</span><span class="handle">@nice</span></a>
        <span class="dot">·</span>
        <a href="/nice/status/1900000000000000003"><time datetime="2026-12-01T01:00:00Z">4小时</time></a>
      </div>
      <div data-testid="tweetText">谢谢分享，学到了</div>
    </div>
  </article>
</div>
</body></html>
"""

PAGE = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>蛆除打辱 · 蛆虫扫地机</title>
<link rel="icon" type="image/png" sizes="128x128" href="/favicon.png">
<link rel="apple-touch-icon" href="/favicon.png">
<style>
:root{--bg:#0e1013;--card:#161a20;--line:#242a33;--ink:#e6e8eb;--dim:#8b95a3;
--red:#e5484d;--amber:#f5a524;--green:#3ba55d;--blue:#3b82f6}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.6 system-ui,-apple-system,"Segoe UI","Noto Sans SC",sans-serif}
header{position:sticky;top:0;z-index:6;display:flex;gap:14px;align-items:center;
padding:10px 18px;background:rgba(14,16,19,.95);border-bottom:1px solid var(--line);
backdrop-filter:blur(8px);flex-wrap:wrap}
.brand{font-weight:700;font-size:15px;white-space:nowrap}
.brand small{color:var(--dim);font-weight:400;margin-left:7px;font-size:12px}
.stat{color:var(--dim);font-size:12px}
.stat b{color:var(--ink)}
.spacer{flex:1}
button{font:inherit;cursor:pointer;border-radius:8px;border:1px solid var(--line);
background:#1c222b;color:var(--ink);padding:6px 12px}
button:hover{border-color:#3a4351}
button:disabled{opacity:.45;cursor:not-allowed}
.toggle{display:flex;gap:6px;align-items:center;color:var(--dim);font-size:12px;
border:1px solid var(--line);padding:5px 10px;border-radius:8px;white-space:nowrap}
nav{display:flex;gap:8px;align-items:center;padding:12px 18px 6px;flex-wrap:wrap}
.tab{border-radius:999px;padding:5px 14px;background:transparent;color:var(--dim)}
.tab.active{background:#222a35;color:var(--ink);border-color:#3a4351}
.pgap{width:1px;height:18px;background:#2a313c;margin:0 4px}
.ptab,.ctab{border-radius:6px;padding:4px 12px;background:transparent;color:var(--dim);
  border:1px solid transparent;font-size:13px}
.ptab:hover,.ctab:hover{color:var(--ink)}
.ptab.active,.ctab.active{background:#1b2534;color:#9dc1ff;border-color:#2f4a6d}
.pchip{display:inline-block;padding:0 7px;border-radius:999px;font-size:11px;
  font-weight:600;margin-right:2px}
input[type=search]{flex:1;min-width:160px;background:#12161b;border:1px solid var(--line);
color:var(--ink);border-radius:8px;padding:7px 12px;font:inherit}
main{padding:8px 18px 120px;display:grid;gap:12px;max-width:1120px}
.card{display:flex;gap:10px;background:var(--card);border:1px solid var(--line);
border-left:4px solid var(--dim);border-radius:10px;padding:12px 14px;position:relative}
.card.block{border-left-color:var(--red)}
.card.review{border-left-color:var(--amber)}
.pick{padding-top:3px}
.pick input{width:16px;height:16px;accent-color:#3b82f6}
.body{flex:1;min-width:0}
.row1{display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12px;color:var(--dim)}
.score{font-weight:700;color:var(--ink);font-variant-numeric:tabular-nums}
.badge{padding:1px 8px;border-radius:999px;font-size:11px;white-space:nowrap}
.badge.block{background:rgba(229,72,77,.16);color:#ff8f92}
.badge.review{background:rgba(245,165,36,.16);color:#ffc466}
.badge.ignore{background:#222831;color:var(--dim)}
.badge.own{background:rgba(59,130,246,.16);color:#8fbcff}
.badge.locked{background:rgba(255,212,121,.16);color:#ffd479}
.handle{color:#7fb2ff}
.name{color:var(--ink);font-weight:600;max-width:190px;overflow:hidden;
text-overflow:ellipsis;white-space:nowrap}
.mechip{display:flex;align-items:center;gap:8px;padding:4px 10px 4px 4px;border-radius:99px;
background:#161b22;border:1px solid var(--line);color:var(--ink);cursor:pointer;max-width:280px}
.mechip:hover{border-color:#3b82f6}
.mechip.warn{border-color:var(--amber);background:rgba(255,196,102,.08)}
.mechip .ava{width:28px;height:28px;font-size:12px}
.mechip .metext{display:flex;flex-direction:column;align-items:flex-start;line-height:1.25;
overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.mechip .metext b{font-size:12px;font-weight:600;max-width:180px;overflow:hidden;
white-space:nowrap;text-overflow:ellipsis}
.mechip .metext span{font-size:11px;color:var(--dim)}
.setup-in{width:100%;margin:6px 0;padding:8px 10px;border-radius:6px;background:#0d1117;
border:1px solid var(--line);color:var(--ink);font:12px/1.5 ui-monospace,Consolas,monospace;
min-height:82px;resize:vertical}
.setup-in.line{min-height:auto}

.card.fresh{border-color:rgba(255,208,102,.85);animation:freshGlow 9s ease-out both}
@keyframes freshGlow{
  0%{box-shadow:0 0 0 2px rgba(255,208,102,.75),0 0 26px rgba(255,208,102,.35)}
  55%{box-shadow:0 0 0 2px rgba(255,208,102,.35),0 0 14px rgba(255,208,102,.16)}
  100%{box-shadow:none}
}
.card.fresh::after{content:"新";position:absolute;top:8px;right:10px;background:#ffd066;
color:#1a1207;font-size:11px;font-weight:700;padding:1px 7px;border-radius:99px}

.ava{width:36px;height:36px;border-radius:50%;overflow:hidden;background:#232a33;flex:none;
display:flex;align-items:center;justify-content:center;font-weight:700;font-size:14px;color:#c9d1d9}
.ava img{width:100%;height:100%;object-fit:cover;display:block}
.text{margin:8px 0 4px;white-space:pre-wrap;word-break:break-word}
.evid{color:var(--dim);font-size:12px;margin:0 0 6px}
.tags{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px}
.tag{font-size:11px;line-height:1.5;padding:1px 8px;border-radius:999px;white-space:nowrap;
background:#1e242c;border:1px solid var(--line);color:#c9d1d9}
.tag-transphobia,.tag-slur,.tag-threat{background:rgba(229,72,77,.12);
border-color:rgba(229,72,77,.35);color:#ff9ea1}
.tag-nationalism{background:rgba(245,165,36,.12);border-color:rgba(245,165,36,.35);color:#ffc466}
.tag-opinion{background:rgba(59,130,246,.12);border-color:rgba(59,130,246,.35);color:#93c0ff}
.tag-spam{background:rgba(139,149,163,.12);border-color:rgba(139,149,163,.3);color:#b9c2cd}
.tag-nationalist_slur{background:rgba(245,165,36,.12);border-color:rgba(245,165,36,.35);color:#ffc466}
.lbl{font-size:11px;padding:1px 7px;border-radius:4px;border:1px solid;white-space:nowrap}
.lbl-fen{color:#ffc466;border-color:rgba(245,165,36,.5);background:rgba(245,165,36,.1)}
.lbl-shun{color:#ff9d6e;border-color:rgba(255,140,90,.5);background:rgba(255,140,90,.1)}
.lbl-laobao{color:#93c0ff;border-color:rgba(59,130,246,.5);background:rgba(59,130,246,.1)}
.lbl-zihen{color:#c9a6ff;border-color:rgba(160,110,240,.5);background:rgba(160,110,240,.1)}
.lbl-chou{color:#ff9ea1;border-color:rgba(229,72,77,.5);background:rgba(229,72,77,.1)}
.lbl-llm{color:#c9a6ff;border-color:rgba(160,110,240,.55);background:rgba(160,110,240,.12);
font-weight:600}
.llmnote{color:#c9a6ff;margin-top:-2px}
.lexgroup{margin:14px 0 6px;color:var(--dim);font-size:12px}
.lexchips{display:flex;gap:6px;flex-wrap:wrap}
select{background:#1c222b;border:1px solid var(--line);color:var(--ink);
border-radius:8px;padding:6px 10px;font:inherit}
textarea{width:100%;min-height:180px;background:#0d1117;border:1px solid var(--line);
color:var(--ink);border-radius:8px;padding:10px 12px;
font:12px/1.5 ui-monospace,Consolas,monospace;resize:vertical}
.url{font-size:11px;color:#5f6b7a;margin:0 0 10px;word-break:break-all;
font-family:ui-monospace,Consolas,monospace;cursor:pointer}
.url:hover{color:#8fbcff}
.acts{display:flex;gap:8px;flex-wrap:wrap}
.acts button{padding:4px 10px;font-size:12px}
.b-mute{color:#8ecbff}
.b-block{color:#ff8f92;border-color:rgba(229,72,77,.4)}
.b-del{color:#ff8f92;border-color:rgba(229,72,77,.55);background:rgba(229,72,77,.08)}
.b-open{color:#9fe8b0}
.b-hide{color:#ffd479}
.banner{display:none;margin:0 18px 10px;padding:9px 14px;border-radius:10px;
background:rgba(229,72,77,.12);border:1px solid rgba(229,72,77,.4);color:#ffb4b6;font-size:13px}
.banner.on{display:block}
.empty{color:var(--dim);padding:50px 0;text-align:center}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes fadein{from{opacity:.25}to{opacity:1}}
#spin{display:inline-block}
#spin.on{animation:spin .7s linear infinite}
#list.fade{animation:fadein .25s ease-out}
button.busy{opacity:.6;cursor:progress}
#toast{position:fixed;left:50%;bottom:96px;transform:translateX(-50%);
background:#222a35;border:1px solid var(--line);border-radius:10px;padding:10px 18px;
opacity:0;transition:opacity .2s;pointer-events:none;z-index:20;max-width:80vw}
#toast.show{opacity:1}
#toast.bad{border-color:rgba(229,72,77,.6)}
.batchbar{position:fixed;left:0;right:0;bottom:0;display:none;gap:10px;align-items:center;
padding:12px 18px;background:rgba(18,22,27,.97);border-top:1px solid var(--line);
backdrop-filter:blur(10px);z-index:10;flex-wrap:wrap}
.batchbar.on{display:flex}
#selcount{color:var(--dim);font-size:12px}
#job{color:var(--ink);font-size:12px;white-space:nowrap}
#jobbar{position:fixed;left:50%;bottom:24px;transform:translateX(-50%) translateY(18px);
z-index:30;display:flex;align-items:center;gap:12px;padding:11px 18px;border-radius:12px;
background:#141a22;border:1px solid rgba(59,130,246,.55);box-shadow:0 10px 34px rgba(0,0,0,.55);
opacity:0;pointer-events:none;transition:opacity .2s ease, transform .2s ease;min-width:380px}
#jobbar.on{opacity:1;transform:translateX(-50%) translateY(0)}
#jobbar .pbar{flex:1;min-width:180px}
.pbar{height:7px;background:#1c222b;border-radius:4px;overflow:hidden}
#pfill{height:100%;width:0;background:linear-gradient(90deg,#3b82f6,#60a5fa);
transition:width .25s ease}
button:active{transform:scale(.97)}
button:disabled:active{transform:none}
.modal{position:fixed;inset:0;background:rgba(0,0,0,.65);display:none;
align-items:center;justify-content:center;z-index:30;padding:20px}
.modal.on{display:flex}
.sheet{background:#11151a;border:1px solid var(--line);border-radius:14px;
width:min(760px,100%);max-height:86vh;overflow:auto;padding:18px}
.qhead{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;
color:var(--dim);font-size:12px}
.qacts{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}
.qacts button{padding:10px 18px;font-size:14px}
.lexform{display:grid;grid-template-columns:1fr 100px 92px 88px 62px auto;gap:8px;margin-bottom:14px}
.lexform input,.lexform select{background:#12161b;border:1px solid var(--line);color:var(--ink);
border-radius:8px;padding:7px 9px;font:12px/1.4 system-ui,sans-serif;min-width:0}
.lexrow{display:flex;gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--line)}
.lexrow .grow{flex:1;color:var(--dim);font-size:12px}
.lexrow button{padding:2px 10px;font-size:12px;color:#ff8f92}
.audit-row{display:grid;grid-template-columns:22px 42px minmax(110px,1fr) 96px 44px auto;
gap:8px;align-items:center;padding:9px 0;border-bottom:1px solid var(--line)}
.audit-row input{width:15px;height:15px;accent-color:#3b82f6;margin:0}
.audit-row .audit-text{grid-column:1/-1;color:var(--ink);font-size:12px;
white-space:pre-wrap;word-break:break-word}
.audit-row .audit-why{grid-column:1/-1;color:var(--dim);font-size:11px;word-break:break-all}
.audit-row .dot-real{color:#9fe8b0}
.audit-row .dot-dry{color:#8b95a3}
.audit-row .dot-fail{color:#ff8f92}
kbd{background:#20262f;border:1px solid var(--line);border-radius:4px;padding:1px 6px;
font-size:11px;margin-left:4px}
</style></head><body>

<header>
  <div class="brand">蛆除打辱<small>蛆虫扫地机</small></div>
  <div class="stat" id="stat">…</div>
  <div class="spacer"></div>
  <button class="mechip" id="mechip" title="点这里设置推特 cookie">
    <span class="ava" id="meava">?</span>
    <span class="metext"><b id="mename">未设置</b><span id="mesub">点这里设置推特 cookie</span></span>
  </button>
  <button class="mechip" id="bchip" title="点这里设置 B 站 cookie">
    <span class="ava" id="bava">B</span>
    <span class="metext"><b id="bname">B站未设置</b><span id="bsub">点这里设置 B 站 ck</span></span>
  </button>
  <button id="setOpen" title="cookie / 大模型 设置">⚙ 设置</button>
  <button id="refresh"><span id="spin">⟳</span> 刷新</button>
  <button id="auditOpen">处理记录</button>
  <button id="clearOpen">清空</button>
</header>

<div class="banner" id="banner" style="display:none"></div>

<nav>
  <button class="tab active" data-only="pending">待处理</button>
  <button class="tab" data-only="review">待复核</button>
  <button class="tab" data-only="block">建议拉黑</button>
  <button class="tab" data-only="handled">已处理</button>
  <button id="selall">全选</button>
  <button id="ignoreSafe">忽略低分<span id="safeN"></span></button>
  <button id="pasteOpen">粘贴导入</button>
  <button id="lexOpen">词库</button>
  <span class="pgap"></span>
  <button class="ptab active" data-platform="all">全部平台</button>
  <button class="ptab" data-platform="x">推特</button>
  <button class="ptab" data-platform="bilibili">B站</button>
  <span class="pgap"></span>
  <select id="sort" title="排序方式">
    <option value="time">按收入时间</option>
    <option value="posted">按发帖时间</option>
    <option value="score">按分数</option>
    <option value="level">按级别</option>
  </select>
  <input type="search" id="q" placeholder="搜 handle、内容或标签…">
</nav>

<main id="list"></main>
<div id="toast"></div>

<div class="batchbar" id="batchbar">
  <span id="selcount">已选 0</span>
  <button data-batch="restore" id="batchRestore" class="b-open">恢复待处理</button>
  <button data-batch="block" id="batchBlock" class="b-block">拉黑</button>
  <button data-batch="bili-del" id="batchBiliDel" class="b-del">删除 B 站评论</button>
  <button data-batch="ignore" id="batchIgnore">忽略（删除）</button>
  <button data-batch="queue" class="b-open">逐条处理（隐藏 / 举报）</button>
  <button id="clearsel">取消选择</button>
</div>

<div id="jobbar">
  <div class="pbar"><div id="pfill"></div></div>
  <span id="job"></span>
</div>

<div class="modal" id="setupModal"><div class="sheet" style="width:min(620px,100%)">
  <div class="qhead"><span>设置</span><button id="setupClose">关闭</button></div>
  <div style="margin:8px 0 4px"><button class="ctab active" data-ck="x">推特</button>
    <button class="ctab" data-ck="bilibili">B站</button>
    <button class="ctab" data-ck="llm">大模型</button></div>
  <div id="ckPanel">
  <p class="evid" id="setupHint">没有 cookie 也能用：采集、导入、打分、看界面都不需要它。
  只有「拉黑」「删评论」「举报」「回复」要。<br>
  <b>推特</b>：登录 x.com → F12 → Network → 点任一请求 → 复制请求头里 <b>Cookie</b> 整行，
  或者只填 <b>auth_token</b> 和 <b>ct0</b>。<br>
  <b>B站</b>：登录后 F12 → Application → Cookies，至少要有 <b>SESSDATA</b>；
  拉黑 / 删评论 / 举报 / 回复还需要 <b>bili_jct</b>。</p>
  <textarea id="setupCookies" class="setup-in" placeholder="auth_token=xxxx; ct0=yyyy   （整段 Cookie 直接粘也行）"></textarea>
  <input id="setupHandle" class="setup-in line" placeholder="你的 handle（可选，例如 bghtmqwq）">
  <div class="qacts"><button id="setupSave" class="b-open">保存</button>
    <button id="setupLater">以后再说</button></div>
  <p class="evid" id="setupMsg"></p>
  <p class="evid">cookie 只写进本机的
  <code>secrets/cookies.json</code>（B 站是 <code>cookies_bilibili.json</code>），不上传任何地方。</p>
  </div>

  <div id="llmPanel" style="display:none">
    <p class="evid">接一个大模型（OpenAI 兼容接口，如 DeepSeek / OpenAI / 本地 Ollama）来
    <b>判断评论是否违规并打分</b>，也可以用它生成「回复」。</p>
    <label class="toggle" style="margin:2px 0 10px">
      <input type="checkbox" id="llmEnabled"> 启用大模型
    </label>
    <p class="evid" style="margin:9px 0 2px">接口地址（到 /v1 为止）</p>
    <input id="llmBase" class="setup-in line" placeholder="https://api.deepseek.com/v1">
    <p class="evid" style="margin:9px 0 2px">API Key</p>
    <input id="llmKey" class="setup-in line" type="password" placeholder="sk-…（留空=不改）">
    <p class="evid" style="margin:9px 0 2px">模型名（填完地址和 Key 会自动拉列表，也能手打）</p>
    <div style="display:flex;gap:8px;align-items:center">
      <input id="llmModel" class="setup-in line" list="llmModelList" placeholder="deepseek-chat" style="flex:1">
      <button id="llmModels" style="white-space:nowrap">获取模型</button>
    </div>
    <datalist id="llmModelList"></datalist>
    <p class="evid" style="margin:9px 0 2px">
      采集时<b>不会</b>自动用 AI 判定（省额度）。想判哪条，点那张卡片上的「AI 判定」。</p>
    <div class="qacts"><button id="llmSave" class="b-open">保存大模型配置</button>
      <button id="llmTest">测试连接</button>
      <button id="llmClearKey">清除 Key</button></div>
    <p class="evid" id="llmMsg"></p>
    <p class="evid">key 存在本机 <code>secrets/llm.json</code>，不上传任何地方。
    开会自动判新条目（后台线程，不拖慢采集）；卡片上也有「AI 判定」手动跑。</p>
  </div>
</div></div>

<div class="modal" id="replyModal"><div class="sheet" style="width:min(640px,100%)">
  <div class="qhead"><span>回复这条评论</span><button id="replyClose">关闭</button></div>
  <p class="evid" id="replyTarget"></p>
  <textarea id="replyText" class="setup-in" style="min-height:110px" placeholder="写点什么…"></textarea>
  <div class="qacts">
    <button id="replyAttack" class="b-block">攻击</button>
    <button id="replySend" class="b-open">发送</button>
    <span class="evid" id="replyMsg" style="margin:0 0 0 8px"></span>
  </div>
  <p class="evid">「攻击」= 让大模型按提示词写一句刻薄回复（会覆盖编辑框）。
  <span id="replyHint">B 站会直接以你的账号回复；推特只复制文字并打开原推。</span></p>
</div></div>

<div class="modal" id="auditModal"><div class="sheet" style="width:min(1080px,100%)">
  <div class="qhead"><span>处理记录 · <span id="auditStats"></span></span><button id="auditClose">关闭</button></div>
  <div class="qacts" style="margin:0 0 10px">
    <button id="auditAll">全选</button>
    <button id="auditCopyText" class="b-open">复制纯文本（发推）</button>
    <button id="auditExportSel">导出选中 CSV</button>
    <button id="auditExportAll">导出全部 CSV</button>
    <button id="auditCopy">复制选中</button>
  </div>
  <div id="auditList"></div>
  <p class="evid">文本与原因按当前规则打码；想看原文用「显示原文」逐条看。导出会带推文 ID 和链接。</p>
</div></div>

<div class="modal" id="clearModal"><div class="sheet">
  <div class="qhead"><span>清空数据</span><button id="clearClose">关闭</button></div>
  <p class="evid">
    「安全内容」= 判定为建议忽略的条目（没有任何命中），删掉不影响复核队列。<br>
    两种清空都**不动**词表、配置文件、动作台账。
  </p>
  <div class="qacts">
    <button id="clearSafe">清空安全内容（<span id="safeCount">0</span> 条）</button>
    <button id="clearAll" class="b-block">全部清空（<span id="allCount">0</span> 条）</button>
  </div>
  <p class="evid" style="margin-top:14px">修数据用：早期版本会收进一些**定位不到原帖**的条目 ——
  推特是没有推文 ID（作者是猜出来的），B 站是没有 <code>#reply&lt;rpid&gt;</code>
  （点开只能到视频页，定位不到哪条评论）。</p>
  <div class="qacts">
    <button id="purgeNolink">清掉定位不到原帖的条目（<span id="nolinkCount">0</span> 条）</button>
  </div>
</div></div>

<div class="modal" id="lexModal"><div class="sheet">
  <div class="qhead"><span>词库 · <span id="lexCount"></span></span><button id="lexClose">关闭</button></div>
  <div class="lexform">
    <input id="lexWord" placeholder="词 或 正则">
    <select id="lexCat">
      <option value="custom">自定义</option>
      <option value="transphobia">反跨侮辱</option>
      <option value="slur">侮辱词</option>
      <option value="threat">威胁</option>
      <option value="spam">引流</option>
      <option value="nationalism">极端民族主义</option>
      <option value="nationalist_slur">反华扣帽</option>
      <option value="opinion">立场用语</option>
    </select>
    <select id="lexTier">
      <option value="harassment">行为层</option>
      <option value="opinion">立场层</option>
    </select>
    <select id="lexKind">
      <option value="substring">子串</option>
      <option value="word">词边界</option>
      <option value="regex">正则</option>
    </select>
    <input id="lexWeight" type="number" value="2.5" step="0.5" min="0" max="20" title="权重（分）">
    <button id="lexAdd" class="b-open">加上</button>
  </div>
  <input type="search" id="lexSearch" placeholder="在全部词条里搜…">
  <div id="lexList"></div>
  <div class="qacts"><button id="lexReclass">重新判定全部</button></div>
  <p class="evid">写进 <span id="lexPath">lexicon.custom.toml</span>，不覆盖内置词表；加完自动重判全部。
    行为层能累计到拉黑，立场层只进队列。带 <b style="color:#ff8f92">×</b> 的是你自己加的，点掉就删。</p>
</div></div>

<div class="modal" id="pasteModal"><div class="sheet">
  <div class="qhead"><span>粘贴导入 · 自动去重 + 立刻判定</span><button id="pasteClose">关闭</button></div>
  <textarea id="pasteText" placeholder="油猴导出的 JSON、JSONL、TSV，或每行「@handle&#9;正文」都可以；已经在库里的会跳过。"></textarea>
  <div class="qacts">
    <button id="pasteClip">从剪贴板读</button>
    <button id="pasteRun" class="b-open">导入并判定</button>
  </div>
  <p class="evid" id="pasteResult">粘进去，点「导入并判定」。重复的（已经采集过/处理过的）会自动跳过。</p>
</div></div>

<div class="modal" id="modal"><div class="sheet">
  <div class="qhead"><span id="qpos"></span><button id="qclose">关闭</button></div>
  <div id="qbody"></div>
</div></div>

<script>
const T = "__TOKEN__";
const el = (id) => document.getElementById(id);
const list = el("list");
let only = "pending", query = "", sortBy = "time", platform = "all";
let items = [], selected = new Set(), toastTimer = null, pollTimer = null;

// —— 新内容高亮 ——
// 记一份"见过的 id"。下次打开 / 采集器送来新的，就把没见过的标出来闪一下。
const SEEN_KEY = "maggot_seen_ids";
const freshIds = new Set();

function loadSeen(){
  try{
    const raw = localStorage.getItem(SEEN_KEY);
    if(!raw) return null;                      // 第一次打开：不高亮
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? new Set(arr) : null;
  }catch(e){ return null; }
}

function saveSeen(set){
  try{
    const arr = Array.from(set).slice(-4000);
    localStorage.setItem(SEEN_KEY, JSON.stringify(arr));
  }catch(e){ /* 隐私模式写不了就算了 */ }
}

function noteFresh(fresh){
  fresh.forEach(it => freshIds.add(it.id));
  if(!fresh.length) return 0;
  setTimeout(()=>{
    fresh.forEach(it => freshIds.delete(it.id));
    list.querySelectorAll(".card.fresh").forEach(c => c.classList.remove("fresh"));
  }, 9000);
  return fresh.length;
}
let queue = [], qIndex = 0, lastTotal = -1;
const maskedCache = new Map(); // id -> {text, evidence} 脱敏版，用于「还原」
const LABEL_KEYS = { "顺蛆": "shun", "劳保": "laobao", "自恨": "zihen", "粉蛆": "fen", "仇恨": "chou" };

function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,
  c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}

async function api(path, body){
  const sep = path.includes("?") ? "&" : "?";
  const url = path + sep + "t=" + encodeURIComponent(T);
  const opt = body ? {method:"POST", headers:{"content-type":"application/json"},
                      body: JSON.stringify(Object.assign({token:T}, body))} : {};
  const r = await fetch(url, opt);
  let data;
  try { data = await r.json(); } catch(e){ return {ok:false, message:"HTTP "+r.status}; }
  // 403 + 「token 不对」= 这个窗口是软件上一次运行时打开的，令牌已经换了
  if(r.status === 403 && String(data.message||"").includes("token")){
    data.message = "窗口的登录令牌过期了（软件重启过）：关掉这个窗口，从托盘图标「打开界面」重新打开";
    toast(data.message, false);
  }
  return data;
}

function toast(msg, ok=true){
  const t = el("toast");
  t.textContent = msg;
  t.className = "show" + (ok ? "" : " bad");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(()=>{ t.className = ""; }, 3200);
}

async function openUrl(url){
  if(!url){ toast("这条没有链接", false); return; }
  // 让本机用系统默认浏览器打开：已经开着的浏览器里开新标签，不另起一个
  const r = await api("/api/open", {url});
  if(!r.ok) toast(r.message || "打不开", false);
}

// —— 渲染 ——
function badge(it){
  if(it.suggested === "block") return '<span class="badge block">建议拉黑</span>';
  if(it.suggested === "review") return '<span class="badge review">待复核</span>';
  return '<span class="badge ignore">建议忽略</span>';
}

function tagsHtml(it){
  if(!it.tags || !it.tags.length) return "";
  return '<div class="tags">' + it.tags.map(t => {
    const cls = "tag" + (t.category ? " tag-" + t.category : "");
    const title = [t.category_label, t.weight ? t.weight + " 分" : ""].filter(Boolean).join(" · ");
    return `<span class="${esc(cls)}" title="${esc(title)}">${esc(t.label)}</span>`;
  }).join("") + "</div>";
}

function avatarInner(it){
  if(it.avatar){
    return `<img src="${esc(it.avatar)}" alt="" referrerpolicy="no-referrer" loading="lazy">`;
  }
  const base = (it.name || it.screen_name || "?").trim();
  return `<span>${esc(base.slice(0, 1).toUpperCase())}</span>`;
}

function cardHtml(it){
  const cls = it.suggested === "block" ? "block" : it.suggested === "review" ? "review" : "ignore";
  const url = it.url || "";
  const authorUrl = it.author_url || "";
  const done = it.status === "ignored" || it.status === "false_positive";
  return `<article class="card ${cls}${freshIds.has(it.id) ? " fresh" : ""}" data-id="${esc(it.id)}" data-platform="${esc(it.platform || "x")}" data-url="${esc(url)}" data-author="${esc(authorUrl)}">
    <label class="pick"><input type="checkbox" data-pick ${selected.has(it.id)?"checked":""}></label>
    <div class="ava">${avatarInner(it)}</div>
    <div class="body">
      <div class="row1">
        <span class="pchip" style="color:${esc(it.platform_color||'#7fb2ff')};background:${esc(it.platform_bg||'rgba(59,130,246,.16)')}" title="${esc(it.platform_label||'')}">${esc(it.platform_short||'𝕏')}</span>
        <span class="score">${it.score.toFixed(1)}</span>
        ${badge(it)}
        ${(it.labels||[]).map(l => `<span class="lbl lbl-${LABEL_KEYS[l]||'x'}">${esc(l)}</span>`).join("")}
        ${(it.llm_score || (it.llm_labels||[]).length)
          ? `<span class="lbl lbl-llm" title="大模型判定（只显示，不改条目）：${esc(it.llm_reason||'')}">AI ${Number(it.llm_score||0).toFixed(1)}${(it.llm_labels||[]).length ? " " + esc(it.llm_labels.join("/")) : ""}</span>`
          : ''}
        ${it.own_thread ? '<span class="badge own">回复你的帖子</span>' : ''}
        ${it.locked ? '<span class="badge locked">不可忽略</span>' : ''}
        ${it.archived ? '<span class="badge ignore">已忽略</span>' : ''}
        ${it.opinion_only ? '<span class="badge review">仅立场词</span>' : ''}
        ${it.name ? `<span class="name">${esc(it.name)}</span>` : ''}
        <span class="handle">@${esc(it.screen_name || it.author_id)}</span>
        <span>${esc(it.time)}</span>
        ${it.imported && it.imported !== "-" ? `<span style="opacity:.55" title="导入时间">收于 ${esc(it.imported)}</span>` : ""}
        <span style="opacity:.5">${esc(it.level)}级</span>
      </div>
      <p class="text">${esc(it.text)}</p>
      ${tagsHtml(it)}
      ${(it.llm_score || (it.llm_labels||[]).length || it.llm_reason)
        ? `<p class="evid llmnote">AI 判定：${Number(it.llm_score||0).toFixed(1)} 分${(it.llm_labels||[]).length ? " · " + esc(it.llm_labels.join("/")) : ""}${it.llm_reason ? " —— " + esc(it.llm_reason) : ""}${it.llm_at ? ` <span style="opacity:.5">（${esc(it.llm_at)}）</span>` : ""}</p>`
        : ''}
      <p class="evid">${esc(it.evidence)}</p>
      <p class="url" title="双击打开">${esc(url || "（无链接）")}</p>
      <div class="acts">
        <button data-act="reveal">显示原文</button>
        ${url ? '<button class="b-open" data-act="open">打开原帖</button>' : ''}
        ${authorUrl ? '<button data-act="author">作者</button>' : ''}
        ${it.own_thread && url ? '<button class="b-hide" data-act="hide">隐藏</button>' : ''}
        ${url ? '<button class="b-open" data-act="report">举报</button>' : ''}
        ${url ? '<button class="b-open" data-act="reply">回复</button>' : ''}
        <button data-act="llm" class="b-open" title="用大模型判断这条是否违规">AI 判定</button>
        ${it.platform === "bilibili" ? '<button class="b-del" data-act="bili-del" title="删掉 B 站上的这条评论（要 B 站 cookie）">删除</button>' : ''}
        ${it.restorable
          ? '<button class="b-open" data-act="restore">恢复待处理</button>'
          : `<button class="b-block" data-act="block">拉黑</button>
             <button data-act="ignore">忽略</button>`}
      </div>
    </div>
  </article>`;
}

function render(){
  if(!items.length){
    list.innerHTML = '<p class="empty">这里没有内容。<br>' +
      '打开 x.com/notifications，采集器会自动把新通知送过来；' +
      '或者点「粘贴导入」，或 `python -m fuck_maggot import 文件.json`。</p>';
    return;
  }
  maskedCache.clear();
  items.forEach(it => maskedCache.set(it.id, { text: it.text, evidence: it.evidence }));
  list.innerHTML = items.map(cardHtml).join("");
  // 重排时淡入一下，刷新有反馈
  list.classList.remove("fade");
  void list.offsetWidth;
  list.classList.add("fade");
}

function renderStats(s){
  // 连接状态看「最后上报时间」：内存计数重启会清零，库里的 collector_at 不会
  const lastAt = s.last_ingest >= 0 ? s.last_ingest : -1;
  let ago = "";
  if(lastAt >= 0 && lastAt < 86400){
    ago = lastAt < 120 ? `${lastAt}s 前` : lastAt < 7200 ? `${Math.round(lastAt/60)} 分钟前` : `${Math.round(lastAt/3600)} 小时前`;
  }
  const ing = s.ingested
    ? ` · 采集器 <b>${s.ingested}</b> 条` + (ago ? `（${ago}）` : "")
    : (s.collector
        ? ` · 采集器上次上报 <b>${esc(s.collector_at_local || s.collector_at || "")}</b>${ago ? `（${ago}）` : ""}`
        : " · 采集器未连接");
  // 扩展到底跑的是哪一版：改了采集逻辑但没点 ↻ 重载时，看这个就知道
  const ver = s.collector
    ? ` <span title="页面上跑的扩展版本">v${esc(s.collector)}</span>`
    : (s.last_ingest >= 0
        ? ' <span style="color:#ffc466" title="采集器没报版本号 —— 页面上跑的很可能还是旧版 content.js">扩展版本未知（点 ↻ 重载）</span>'
        : "");
  el("stat").innerHTML =
    `待处理 <b>${s.items}</b> · 待复核 <b>${s.review}</b> · 建议拉黑 <b>${s.block}</b>` +
    ` · 今天真动作 <b>${s.real_used}/${s.cap}</b>` + ing + ver;
  el("safeN").textContent = s.ignorable ? `（${s.ignorable}）` : "";
  renderMe(s);
}

// 右上角：推特 + B 站两个账号块（不再显示那串 id）
function renderMe(s){
  const initial = (s.me_name || s.me || "?").trim().slice(0, 1).toUpperCase() || "?";
  el("meava").innerHTML = s.me_avatar
    ? `<img src="${esc(s.me_avatar)}" alt="" referrerpolicy="no-referrer">`
    : esc(initial);
  el("mename").textContent = s.me_name || (s.me ? "@" + s.me : "未设置 cookie");
  const bits = [];
  if(s.me) bits.push("@" + s.me);
  el("mesub").textContent = bits.join(" · ") || "点这里设置推特 cookie";
  el("mechip").classList.toggle("warn", !!s.needs_cookies);

  // B 站：显示昵称 + uid（短的，不占地方）；没存 ck 就提示去设置
  const b = s.bili || {};
  if(el("bava")){
    el("bava").innerHTML = b.avatar
      ? `<img src="${esc(b.avatar)}" alt="" referrerpolicy="no-referrer">`
      : "B";
    el("bname").textContent = b.name || "B站未设置";
    el("bsub").textContent = b.id ? "uid " + b.id : "点这里设置 B 站 ck";
    el("bchip").classList.toggle("warn", !b.name);
  }

  if(s.needs_cookies && !setupShown){
    setupShown = true;
    openSetup("x");
  }
}

function renderBatch(){
  const n = selected.size;
  const handled = only === "handled";
  el("batchbar").classList.toggle("on", n > 0);
  el("selcount").textContent = "已选 " + n;
  // 「已处理」页里能做的是还原；别处才是拉黑 / 忽略 / 删 B 站评论
  el("batchRestore").style.display = handled ? "" : "none";
  el("batchBlock").style.display = handled ? "none" : "";
  el("batchIgnore").style.display = handled ? "none" : "";
  // 只有勾选里含 B 站条目时才给「删除 B 站评论」
  const hasBili = !handled && items.some(x => selected.has(x.id) && x.platform === "bilibili");
  el("batchBiliDel").style.display = hasBili ? "" : "none";
}

// —— 加载 ——
async function load(){
  try{
    const [s, d] = await Promise.all([
      api("/api/state"),
      api("/api/items?only=" + encodeURIComponent(only) +
          "&q=" + encodeURIComponent(query) +
          "&sort=" + encodeURIComponent(sortBy) +
          "&platform=" + encodeURIComponent(platform))
    ]);
    if(s.ok) renderStats(s);
    if(s.ok) lastTotal = s.items;
    // 页面刷新 / 切回来时，如果后台还在跑，把进度条接上
    if(s.ok && s.job && s.job.running) pollJob();
    if(d.ok){
      items = d.items;
      const seen = loadSeen();
      if(seen === null){
        saveSeen(new Set(items.map(i => i.id)));   // 第一次：全部算旧
      }else{
        const fresh = items.filter(i => !seen.has(i.id));
        if(fresh.length){
          fresh.forEach(i => seen.add(i.id));
          saveSeen(seen);
          noteFresh(fresh);
          toast(`${fresh.length} 条新内容`);
        }
      }
      render();
      if(freshIds.size){
        const firstCard = list.querySelector(".card.fresh");
        if(firstCard) firstCard.scrollIntoView({block: "nearest", behavior: "smooth"});
      }
    }
    else { list.innerHTML = '<p class="empty">' + esc(d.message || "加载失败") + "</p>"; }
    renderBatch();
  }catch(err){
    list.innerHTML = '<p class="empty">加载失败：' + esc(err.message) + "</p>";
  }
}

// —— 动作 ——
// 点了就执行：不再弹二次确认。
async function act(id, action){
  if(action === "bili-del"){
    toast("删除中…", true);
    const res = await api("/api/bili_delete", {ids: [id]});
    toast(res.message || (res.ok ? "已删除" : "失败"), res.ok);
    if(res.ok) load();
    return;
  }
  const res = await api("/api/action", {item_id: id, action, live: true, confirm: true});
  toast(res.message || (res.ok ? "完成" : "失败"), res.ok);
  if(res.ok) load();
}

async function batch(action){
  const ids = Array.from(selected);
  if(!ids.length) return;
  if(action === "bili-del"){
    toast(`删除 ${ids.length} 条 B 站评论…`, true);
    const res = await api("/api/bili_delete", {ids});
    toast(res.message || (res.ok ? "已删除" : "失败"), res.ok);
    if(res.ok){ selected.clear(); renderBatch(); load(); }
    return;
  }
  if(action === "restore"){
    const res = await api("/api/batch", {action, ids});
    toast(res.message || (res.ok ? "已恢复" : "失败"), res.ok);
    if(res.ok){ selected.clear(); renderBatch(); load(); }
    return;
  }
  const res = await api("/api/batch", {action, ids, live: true, confirm: true});
  toast(res.message || "已提交", res.ok);
  if(res.ok){
    selected.clear(); renderBatch();
    if(res.async) pollJob(); else setTimeout(load, 300);
  }
}

function pollJob(){
  if(pollTimer) return;
  el("jobbar").classList.add("on");
  el("pfill").style.width = "0%";
  pollTimer = setInterval(async ()=>{
    const d = await api("/api/job");
    if(!d.ok || !d.job) return;
    const j = d.job;
    const pct = j.total ? Math.round((j.done / j.total) * 100) : 0;
    el("pfill").style.width = pct + "%";
    el("job").textContent =
      `${j.label} ${j.done}/${j.total} · ${pct}%` +
      (j.ok ? ` · 成功 ${j.ok}` : "") +
      (j.skipped ? ` · 跳过 ${j.skipped}` : "") +
      (j.failed ? ` · 失败 ${j.failed}` : "") +
      (j.error ? ` · ${j.error}` : "");
    if(!j.running){
      clearInterval(pollTimer);
      pollTimer = null;
      el("pfill").style.width = "100%";
      const parts = [`拉黑完成 ${j.ok}`];
      if(j.skipped) parts.push(`跳过 ${j.skipped}`);
      if(j.failed) parts.push(`失败 ${j.failed}`);
      if(j.error) parts.push(j.error);
      toast(parts.join(" · "), !j.error);
      setTimeout(()=>{
        el("jobbar").classList.remove("on");
        el("job").textContent = "";
        el("pfill").style.width = "0%";
      }, 2600);
      load();
    }
  }, 600);
}

// —— 逐条队列 ——
function startQueue(ids){
  queue = items.filter(it => ids.includes(it.id));
  if(!queue.length){ toast("没有可处理的条目", false); return; }
  qIndex = 0;
  el("modal").classList.add("on");
  renderQueue();
}

function renderQueue(){
  const it = queue[qIndex];
  if(!it){
    el("qpos").textContent = "完成";
    el("qbody").innerHTML = '<p class="empty">这一批走完了。关掉窗口回列表。</p>';
    return;
  }
  el("qpos").textContent = `${qIndex + 1} / ${queue.length}`;
  el("qbody").innerHTML = `
    <div class="row1" style="margin-bottom:8px">
      <span class="ava" style="width:28px;height:28px;font-size:12px">${avatarInner(it)}</span>
      <span class="score">${it.score.toFixed(1)}</span>
      ${badge(it)}
      ${it.own_thread ? '<span class="badge own">回复你的帖子</span>' : ''}
      ${it.name ? `<span class="name">${esc(it.name)}</span>` : ''}
      <span class="handle">@${esc(it.screen_name || it.author_id)}</span>
      <span>${esc(it.time)}</span>
    </div>
    <p class="text">${esc(it.text)}</p>
    ${tagsHtml(it)}
    <p class="evid">${esc(it.evidence)}</p>
    <p class="url" style="cursor:default">${esc(it.url || "（无链接）")}</p>
    <div class="qacts">
      ${it.own_thread && it.url
        ? '<button class="b-hide" data-q="hide">隐藏回复<kbd>1</kbd></button>' : ''}
      <button class="b-open" data-q="report">举报<kbd>2</kbd></button>
      <button class="b-block" data-q="block">拉黑<kbd>3</kbd></button>
      <button data-q="skip">跳过<kbd>4</kbd></button>
      <button data-q="copy">复制链接</button>
      ${it.author_url ? '<button data-q="author">打开作者</button>' : ''}
    </div>
    <p class="evid" style="margin-top:12px">
      隐藏 / 举报会打开这条推文，你在 ⋯ 菜单里点。工具不代你提交——
      代提交等于程序化举报，账号风险比省下的这两下点击大得多。
    </p>`;
}

async function qAct(kind){
  const it = queue[qIndex];
  if(!it) return;
  if(kind === "hide"){
    openUrl(it.url);
    toast("已打开。在推文右上 ⋯ 里点「隐藏回复」。");
    qIndex++; renderQueue(); return;
  }
  if(kind === "report"){
    openUrl(it.url);
    toast("已打开。在推文右上 ⋯ 里点「举报」。");
    qIndex++; renderQueue(); return;
  }
  if(kind === "copy"){
    try{ await navigator.clipboard.writeText(it.url || ""); toast("链接已复制"); }
    catch(e){ toast("复制失败，手动选上面那行", false); }
    return;
  }
  if(kind === "author"){
    openUrl(it.author_url);
    return;
  }
  if(kind === "block"){
    await act(it.id, "block");
    qIndex++; renderQueue(); return;
  }
  qIndex++; renderQueue();
}

// —— 事件 ——
el("sort").addEventListener("change", (e)=>{
  sortBy = e.target.value;
  toast("排序：" + e.target.selectedOptions[0].textContent);
  load();
});
el("refresh").addEventListener("click", async ()=>{
  const icon = el("spin");
  icon.classList.add("on");
  el("refresh").classList.add("busy");
  el("refresh").disabled = true;
  try{
    await load();
    toast(`已刷新 · ${items.length} 条`);
  } finally {
    setTimeout(()=>{
      icon.classList.remove("on");
      el("refresh").classList.remove("busy");
      el("refresh").disabled = false;
    }, 320);
  }
});
el("selall").addEventListener("click", ()=>{
  const all = items.every(it => selected.has(it.id));
  if(all) selected.clear(); else items.forEach(it => selected.add(it.id));
  render(); renderBatch();
  toast(all ? "已取消选择" : `已选 ${selected.size} 条`);
});
el("ignoreSafe").addEventListener("click", async ()=>{
  const s = await api("/api/state");
  const n = s.ok ? s.ignorable : 0;
  if(!n){ toast("没有建议忽略的条目"); return; }
  const r = await api("/api/ignore_safe", {});
  toast(r.message || (r.ok ? "已忽略" : "失败"), r.ok);
  if(r.ok){ selected.clear(); renderBatch(); lastTotal = -1; load(); }
});
el("clearsel").addEventListener("click", ()=>{ selected.clear(); render(); renderBatch(); });
el("qclose").addEventListener("click", ()=> el("modal").classList.remove("on"));
el("modal").addEventListener("click", (e)=>{ if(e.target.id === "modal") el("modal").classList.remove("on"); });

// —— 处理记录 ——
let auditItems = [];
const auditPicked = new Set();

function csvCell(v){
  const s = String(v == null ? "" : v);
  return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

function toCsv(rows){
  const head = ["时间","账号","user_id","推文ID","链接","分数","标签","原因","言论","模式","结果"];
  const lines = [head.join(",")];
  rows.forEach(r => {
    lines.push([
      r.at, "@" + r.screen_name, r.user_id, r.tweet_id, r.url, r.score,
      r.labels.join("/"), r.reason, r.text,
      r.dry_run ? "干跑" : "真实", r.ok ? "成功" : "失败",
    ].map(csvCell).join(","));
  });
  return "\ufeff" + lines.join("\r\n");
}

function downloadCsv(rows, name){
  if(!rows.length){ toast("没有可导出的记录", false); return; }
  const blob = new Blob([toCsv(rows)], {type:"text/csv;charset=utf-8"});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
  toast(`已导出 ${rows.length} 条`);
}

// 推文的加权字数：链接算 23，中日韩文字和 emoji 算 2，其余算 1
function twitterWeight(text){
  let t = String(text || "");
  (t.match(/https?:\/\/\S+/g) || []).forEach(u => { t = t.split(u).join("x".repeat(23)); });
  let w = 0;
  for (const ch of t){
    const c = ch.codePointAt(0);
    const wide =
      (c >= 0x1100 && c <= 0x115f) || (c >= 0x2e80 && c <= 0xa4cf) ||
      (c >= 0xac00 && c <= 0xd7a3) || (c >= 0xf900 && c <= 0xfaff) ||
      (c >= 0xfe30 && c <= 0xfe6f) || (c >= 0xff00 && c <= 0xff60) ||
      (c >= 0xffe0 && c <= 0xffe6) || (c >= 0x1f300 && c <= 0x1faff) ||
      (c >= 0x20000 && c <= 0x3fffd);
    w += wide ? 2 : 1;
  }
  return w;
}

// 发推用的纯文本：一条一段，带账号、分数、标签、言论、链接
function buildTweetText(rows){
  if(!rows.length) return "";
  const real = rows.filter(r => !r.dry_run && r.ok).length;
  const dry = rows.filter(r => r.dry_run).length;
  const day = (rows[0].at || "").slice(0, 5) || "";
  const head =
    `蛆除打辱 · ${day} 清扫 ${rows.length} 条` +
    (real ? ` · 拉黑 ${real} 人` : "") +
    (dry ? ` · 干跑 ${dry}` : "");
  const body = rows.map((r, i) => {
    const tags = (r.labels || []).length ? " " + r.labels.join("/") : "";
    const lines = [`${i + 1}. @${r.screen_name} ${r.score.toFixed(1)}分${tags}`];
    if (r.text) lines.push(r.text);
    if (r.url) lines.push(r.url);
    return lines.join("\n");
  });
  return head + "\n\n" + body.join("\n\n");
}

function auditRow(r){
  const mode = r.dry_run
    ? '<span class="dot-dry">干跑</span>'
    : (r.ok
        ? `<span class="dot-real">${r.action === "report" ? "已举报" : "已拉黑"}</span>`
        : '<span class="dot-fail">失败</span>');
  const labels = (r.labels || []).map(l => `<span class="lbl lbl-${LABEL_KEYS[l]||'x'}">${esc(l)}</span>`).join("");
  const tweet = r.tweet_id
    ? ((/bilibili/.test(r.url || "") ? "评论 " : "推文 ") + esc(r.tweet_id))
    : "无推文 ID";
  return `<div class="audit-row">
    <input type="checkbox" data-aid="${r.id}" ${auditPicked.has(r.id)?"checked":""}>
    ${mode}
    <span class="handle">@${esc(r.screen_name || r.user_id)}</span>
    <span style="color:var(--dim)">${esc(r.at)}</span>
    <span class="score">${r.score.toFixed(1)}</span>
    <span>${labels}</span>
    <div class="audit-text">${esc(r.text || "（无正文）")}</div>
    <div class="audit-why">${esc(tweet)}${r.url ? ` · ${esc(r.url)}` : ""}
      · 原因：${esc(r.reason || "—")}${r.detail ? ` · ${esc(r.detail)}` : ""}</div>
  </div>`;
}

async function loadAudit(){
  const d = await api("/api/actions");
  if(!d.ok){ el("auditList").innerHTML = '<p class="evid">读不到处理记录</p>'; return; }
  auditItems = d.items || [];
  auditPicked.clear();
  const s = d.stats || {};
  el("auditStats").textContent =
    `已拉黑 ${s.blocked_people || 0} 人（${s.blocked_times || 0} 次）` +
    ` · 干跑 ${s.dry_runs || 0} · 失败 ${s.failed || 0}`;
  el("auditList").innerHTML = auditItems.length
    ? auditItems.map(auditRow).join("")
    : '<p class="evid">还没有处理记录。拉黑之后这里会出现每一条的账号、推文 ID、原因和标签。</p>';
}

el("auditOpen").addEventListener("click", ()=>{
  el("auditModal").classList.add("on");
  loadAudit();
});
el("auditClose").addEventListener("click", ()=> el("auditModal").classList.remove("on"));
el("auditModal").addEventListener("click", (e)=>{
  if(e.target.id === "auditModal") el("auditModal").classList.remove("on");
});
el("auditList").addEventListener("change", (e)=>{
  const box = e.target.closest("[data-aid]");
  if(!box) return;
  const id = Number(box.dataset.aid);
  if(box.checked) auditPicked.add(id); else auditPicked.delete(id);
});
el("auditAll").addEventListener("click", ()=>{
  if(auditPicked.size === auditItems.length) auditPicked.clear();
  else auditItems.forEach(r => auditPicked.add(r.id));
  el("auditList").innerHTML = auditItems.map(auditRow).join("");
});
el("auditExportAll").addEventListener("click", ()=> downloadCsv(auditItems, "maggot-处理记录-全部.csv"));
el("auditExportSel").addEventListener("click", ()=>{
  const rows = auditItems.filter(r => auditPicked.has(r.id));
  downloadCsv(rows, "maggot-处理记录-选中.csv");
});
el("auditCopy").addEventListener("click", async ()=>{
  const rows = auditItems.filter(r => auditPicked.has(r.id));
  if(!rows.length){ toast("先勾几条", false); return; }
  const text = rows.map(r => `${r.at} @${r.screen_name} 推文${r.tweet_id} ${r.score}分 [${r.labels.join("/")}] ${r.text}`).join("\n");
  try { await navigator.clipboard.writeText(text); toast(`已复制 ${rows.length} 条`); }
  catch(e){ toast("复制失败", false); }
});

el("auditCopyText").addEventListener("click", async ()=>{
  const picked = auditItems.filter(r => auditPicked.has(r.id));
  const rows = picked.length ? picked : auditItems;
  if(!rows.length){ toast("还没有处理记录", false); return; }
  const text = buildTweetText(rows);
  const weight = twitterWeight(text);
  try{
    await navigator.clipboard.writeText(text);
    if(weight > 280){
      toast(`已复制 ${rows.length} 条，约 ${weight}/280 —— 超了，少选几条或多发一条`, false);
    }else{
      toast(`已复制 ${rows.length} 条 · 约 ${weight}/280，可直接发推`);
    }
  }catch(e){
    toast("复制失败：浏览器不让写剪贴板，试试导出 CSV", false);
  }
});

// —— 清空 ——
el("clearOpen").addEventListener("click", async ()=>{
  const s = await api("/api/state");
  if(s.ok){
    el("safeCount").textContent = s.ignorable;
    el("allCount").textContent = s.items;
    el("nolinkCount").textContent = s.nolink || 0;
  }
  el("clearModal").classList.add("on");
});
el("purgeNolink").addEventListener("click", async ()=>{
  const n = Number(el("nolinkCount").textContent || 0);
  if(!n){ toast("没有这类条目", false); return; }
  const r = await api("/api/purge_nolink", {});
  toast(r.message || (r.ok ? "已清理" : "失败"), r.ok);
  el("clearModal").classList.remove("on");
  load();
});

// —— 设置 cookie ——
let setupShown = false;

let ckPlatform = "x";
const CK_HINT = {
  x: "auth_token=xxxx; ct0=yyyy   （整段 Cookie 直接粘也行）",
  bilibili: "SESSDATA=xxxx; bili_jct=yyyy; DedeUserID=zzzz   （B 站登录后 F12 → Application → Cookies）",
};

// 点开设置时，编辑框里默认就是**之前存过的那份 ck**，改几个字再存就行
async function fillSavedCookies(){
  el("setupMsg").textContent = "";
  el("setupCookies").value = "";
  const r = await api("/api/cookies?platform=" + encodeURIComponent(ckPlatform));
  if(r && r.ok && r.text){
    el("setupCookies").value = r.text;
    el("setupMsg").textContent = "已载入上次保存的 ck（改完直接点保存）";
  } else if(r && r.ok && r.exists === false){
    el("setupMsg").textContent = "还没有存过这类 ck";
  }
}

function openSetup(platform){
  if(platform){
    ckPlatform = platform;
    document.querySelectorAll("[data-ck]").forEach(b=>{
      b.classList.toggle("active", b.dataset.ck === ckPlatform);
    });
    el("setupCookies").placeholder = CK_HINT[ckPlatform] || CK_HINT.x;
    el("setupHandle").style.display = ckPlatform === "x" ? "" : "none";
  }
  el("setupModal").classList.add("on");
  fillSavedCookies();
}

el("mechip").addEventListener("click", ()=> openSetup("x"));
if(el("bchip")) el("bchip").addEventListener("click", ()=> openSetup("bilibili"));
if(el("setOpen")) el("setOpen").addEventListener("click", ()=> openSetup(ckPlatform || "x"));
el("setupClose").addEventListener("click", ()=> el("setupModal").classList.remove("on"));
el("setupLater").addEventListener("click", ()=> el("setupModal").classList.remove("on"));
el("setupModal").addEventListener("click", (e)=>{
  if(e.target.id === "setupModal") el("setupModal").classList.remove("on");
});
document.querySelectorAll("[data-ck]").forEach(btn=>{
  btn.addEventListener("click", ()=>{
    document.querySelectorAll("[data-ck]").forEach(b=>b.classList.remove("active"));
    btn.classList.add("active");
    ckPlatform = btn.dataset.ck || "x";
    const isLlm = ckPlatform === "llm";
    el("ckPanel").style.display = isLlm ? "none" : "";
    el("llmPanel").style.display = isLlm ? "" : "none";
    if(isLlm){ fillLlmForm(); return; }
    el("setupCookies").placeholder = CK_HINT[ckPlatform] || CK_HINT.x;
    el("setupHandle").style.display = ckPlatform === "x" ? "" : "none";
    fillSavedCookies();
  });
});

// —— 大模型设置 ——
let llmState = {};
async function fillLlmForm(){
  const d = await api("/api/llm");
  llmState = (d && d.llm) || {};
  el("llmEnabled").checked = !!llmState.enabled;
  el("llmBase").value = llmState.base_url || "";
  el("llmModel").value = llmState.model || "";
  el("llmKey").placeholder = llmState.has_key
    ? "已保存（留空=不改）"
    : "sk-…（还没设置）";
  el("llmMsg").textContent = llmState.ready ? "已就绪" : "还没配置好";
  modelsLoaded = false;
  el("llmModelList").innerHTML = "";
}
el("llmTest").addEventListener("click", async ()=>{
  el("llmMsg").textContent = "测试中…（真的发一次请求）";
  const r = await api("/api/llm_test", {});
  el("llmMsg").textContent = r.message || (r.ok ? "连接正常" : "失败");
});

// 拉模型列表：填完地址 + Key 自动拉一次，也能点「获取模型」
let modelsLoaded = false;
async function fetchModels(force){
  const base = el("llmBase").value.trim();
  const key = el("llmKey").value.trim();
  if(!base){ if(force) el("llmMsg").textContent = "先填接口地址"; return; }
  if(!key && !llmState.has_key){ if(force) el("llmMsg").textContent = "先填 API Key"; return; }
  if(modelsLoaded && !force) return;
  el("llmMsg").textContent = "拉模型列表…";
  const r = await api("/api/llm_models", {base_url: base, api_key: key});
  if(!r.ok){ el("llmMsg").textContent = r.message || "拉取失败"; return; }
  const list = el("llmModelList");
  list.innerHTML = (r.models || []).map(m => `<option value="${esc(m)}"></option>`).join("");
  modelsLoaded = true;
  const cur = el("llmModel").value.trim();
  if(!cur && r.models && r.models.length) el("llmModel").value = r.models[0];
  el("llmMsg").textContent = `取到 ${r.models.length} 个模型，下拉里选一个（也能手打）`;
}
el("llmModels").addEventListener("click", ()=> fetchModels(true));
el("llmBase").addEventListener("blur", ()=> fetchModels(false));
el("llmKey").addEventListener("blur", ()=> fetchModels(false));
el("llmSave").addEventListener("click", async ()=>{
  const body = {
    enabled: el("llmEnabled").checked,
    base_url: el("llmBase").value.trim(),
    model: el("llmModel").value.trim(),
  };
  const key = el("llmKey").value.trim();
  if(key) body.api_key = key;
  el("llmMsg").textContent = "保存中…";
  const r = await api("/api/llm_config", body);
  el("llmMsg").textContent = r.message || (r.ok ? "已保存" : "保存失败");
  if(r.ok){ toast("大模型配置已保存"); fillLlmForm(); load(); }
});
el("llmClearKey").addEventListener("click", async ()=>{
  const r = await api("/api/llm_config", {clear_key: true, enabled: false});
  el("llmMsg").textContent = r.message || "已清除";
  fillLlmForm();
});

el("setupSave").addEventListener("click", async ()=>{
  const cookies = el("setupCookies").value.trim();
  if(!cookies){ el("setupMsg").textContent = "先把 cookie 粘进来"; return; }
  el("setupMsg").textContent = "保存中…";
  const r = await api("/api/setup", {
    cookies,
    platform: ckPlatform,
    handle: el("setupHandle").value.trim(),
  });
  el("setupMsg").textContent = r.message || (r.ok ? "已保存" : "保存失败");
  if(r.ok){
    toast("cookie 已保存");
    el("setupCookies").value = "";
    setTimeout(()=>{ el("setupModal").classList.remove("on"); load(); }, 700);
  }
});
// —— 回复 ——
let replyId = "";
function openReply(id){
  const it = items.find(x => x.id === id) || {};
  replyId = id;
  const isBili = (it.platform || "x") === "bilibili";
  el("replyTarget").textContent = `原评论：${it.text || ""}`;
  el("replyText").value = "";
  el("replyMsg").textContent = "";
  // 推特没有直接发送的接口 → 主按钮改成「复制并打开推文」
  el("replySend").textContent = isBili ? "发送" : "复制并打开推文";
  el("replyHint").textContent = isBili
    ? "「攻击」= 让大模型按提示词写一句刻薄回复（会覆盖编辑框）；「发送」= 真的以你的账号回复到 B 站。"
    : "推特这边不代你发送（回复接口不稳）：「攻击」写一句，「复制并打开推文」把文字放进剪贴板并打开原推，你在回复框里 Ctrl+V 再发。";
  el("replyModal").classList.add("on");
  setTimeout(()=> el("replyText").focus(), 60);
}
el("replyClose").addEventListener("click", ()=> el("replyModal").classList.remove("on"));
el("replyModal").addEventListener("click", (e)=>{
  if(e.target.id === "replyModal") el("replyModal").classList.remove("on");
});
el("replyAttack").addEventListener("click", async ()=>{
  const it = items.find(x => x.id === replyId) || {};
  if(!it.text){ el("replyMsg").textContent = "没有原文"; return; }
  el("replyMsg").textContent = "让大模型写…";
  const r = await api("/api/llm_attack", {text: it.text});
  if(!r.ok){ el("replyMsg").textContent = r.message || "失败"; return; }
  el("replyText").value = r.text || "";
  el("replyMsg").textContent = "已生成，可以改一改再发";
});
el("replySend").addEventListener("click", async ()=>{
  const content = el("replyText").value.trim();
  if(!content){ el("replyMsg").textContent = "内容是空的"; return; }
  el("replyMsg").textContent = "处理中…";
  const r = await api("/api/bili_reply", {item_id: replyId, content});
  el("replyMsg").textContent = r.message || (r.ok ? "已发送" : "失败");
  if(r.ok){
    toast(r.message || "已发送");
    if(r.opened) setTimeout(()=> el("replyModal").classList.remove("on"), 900);
    else setTimeout(()=> el("replyModal").classList.remove("on"), 700);
  }
});

el("clearClose").addEventListener("click", ()=> el("clearModal").classList.remove("on"));
el("clearModal").addEventListener("click", (e)=>{
  if(e.target.id === "clearModal") el("clearModal").classList.remove("on");
});

async function doClear(scope){
  const label = scope === "all" ? "全部" : "安全内容";
  const r = await api("/api/clear", {scope});
  toast(r.message || (r.ok ? "已清空" : "失败"), r.ok);
  if(r.ok){
    el("clearModal").classList.remove("on");
    selected.clear();
    renderBatch();
    lastTotal = -1;
    load();
  }
}
el("clearSafe").addEventListener("click", ()=> doClear("safe"));
el("clearAll").addEventListener("click", ()=> doClear("all"));

// —— 词库 ——
let lexAll = [];

async function loadLex(){
  const d = await api("/api/lexicon");
  if(!d.ok){ el("lexList").innerHTML = '<p class="evid">读不到词库</p>'; return; }
  lexAll = d.all || [];
  el("lexCount").textContent = `${d.total} 条（自定义 ${d.custom.length}）`;
  el("lexPath").textContent = d.path;
  renderLex();
}

function renderLex(){
  const q = (el("lexSearch").value || "").trim().toLowerCase();
  const rows = lexAll.filter(e =>
    !q || (e.pattern || "").toLowerCase().includes(q) || (e.category || "").includes(q)
  );
  const groups = { "高": [], "中": [], "低": [] };
  rows.forEach(e => {
    const lv = e.weight >= 4.5 ? "高" : e.weight >= 3.0 ? "中" : "低";
    groups[lv].push(e);
  });
  let html = "";
  for (const lv of ["高", "中", "低"]) {
    const list = groups[lv];
    if (!list.length) continue;
    html += `<div class="lexgroup">${lv}级 · ${list.length} 条</div><div class="lexchips">`;
    html += list.map(e => {
      const tip = `${e.category} · ${e.tier} · ${e.weight} 分${e.note ? " · " + e.note : ""}`;
      return `<span class="tag tag-${esc(e.category)}" title="${esc(tip)}">${esc(e.pattern)}` +
        (e.custom ? `<b data-lexdel="${esc(e.id)}" title="删掉这条" style="cursor:pointer;margin-left:6px;color:#ff8f92">×</b>` : "") +
        `</span>`;
    }).join("");
    html += "</div>";
  }
  el("lexList").innerHTML = html || '<p class="evid">没有匹配的词。</p>';
}

el("lexOpen").addEventListener("click", ()=>{ el("lexModal").classList.add("on"); loadLex(); });
el("lexClose").addEventListener("click", ()=> el("lexModal").classList.remove("on"));
el("lexModal").addEventListener("click", (e)=>{
  if(e.target.id === "lexModal") el("lexModal").classList.remove("on");
});
el("lexSearch").addEventListener("input", renderLex);
el("lexAdd").addEventListener("click", async ()=>{
  const entry = {
    pattern: el("lexWord").value.trim(),
    category: el("lexCat").value,
    tier: el("lexTier").value,
    kind: el("lexKind").value,
    weight: parseFloat(el("lexWeight").value) || 2.5,
  };
  if(!entry.pattern){ toast("先写个词", false); return; }
  const r = await api("/api/lexicon", {action:"add", entry});
  toast(r.message || (r.ok ? "已加" : "失败"), r.ok);
  if(r.ok){ el("lexWord").value = ""; loadLex(); load(); }
});
el("lexReclass").addEventListener("click", async ()=>{
  const r = await api("/api/lexicon", {action:"reclassify"});
  toast(r.message || "已重判", r.ok);
  if(r.ok){ loadLex(); load(); }
});
el("lexList").addEventListener("click", async (e)=>{
  const btn = e.target.closest("[data-lexdel]");
  if(!btn) return;
  const r = await api("/api/lexicon", {action:"delete", id: btn.dataset.lexdel});
  toast(r.message || (r.ok ? "已删" : "失败"), r.ok);
  if(r.ok){ loadLex(); load(); }
});

el("pasteOpen").addEventListener("click", ()=> el("pasteModal").classList.add("on"));
el("pasteClose").addEventListener("click", ()=> el("pasteModal").classList.remove("on"));
el("pasteModal").addEventListener("click", (e)=>{
  if(e.target.id === "pasteModal") el("pasteModal").classList.remove("on");
});
el("pasteClip").addEventListener("click", async ()=>{
  try{
    el("pasteText").value = await navigator.clipboard.readText();
    toast("已读剪贴板");
  }catch(e){
    toast("读不了剪贴板，手动 Ctrl+V 进去", false);
  }
});
el("pasteRun").addEventListener("click", async ()=>{
  const text = el("pasteText").value.trim();
  if(!text){ toast("先粘点东西", false); return; }
  const btn = el("pasteRun");
  btn.disabled = true;
  try{
    const res = await api("/api/paste", {text});
    const box = el("pasteResult");
    if(!res.ok){
      box.textContent = "失败：" + (res.message || "");
      toast("导入失败", false);
      return;
    }
    box.innerHTML =
      `解析 <b>${res.parsed}</b> 条 · 新增 <b>${res.added}</b> · 已存在跳过 <b>${res.duplicate}</b>` +
      (res.added
        ? ` · 判定 <b>${res.classified}</b>（建议拉黑 <b>${res.block}</b> / 待复核 <b>${res.review}</b>）`
        : " · 全是重复的，没有新东西");
    if(res.added){
      el("pasteText").value = "";
      lastTotal = -1;
      load();
    }
  } finally {
    btn.disabled = false;
  }
});

list.addEventListener("change", (e)=>{
  const box = e.target.closest("[data-pick]");
  if(!box) return;
  const id = box.closest(".card").dataset.id;
  if(box.checked) selected.add(id); else selected.delete(id);
  renderBatch();
});

list.addEventListener("dblclick", (e)=>{
  if(e.target.closest("button") || e.target.closest("input")) return;
  const card = e.target.closest(".card");
  if(card) openUrl(card.dataset.url);
});

list.addEventListener("click", async (e)=>{
  const btn = e.target.closest("button[data-act]");
  if(!btn) return;
  const card = btn.closest(".card");
  const id = card.dataset.id, action = btn.dataset.act;
  if(action === "open"){ openUrl(card.dataset.url); toast("已在新标签页打开推文"); return; }
  if(action === "author"){ openUrl(card.dataset.author); toast("已打开作者主页"); return; }
  if(action === "hide"){
    openUrl(card.dataset.url);
    toast("已打开。在推文右上 ⋯ 里点「隐藏回复」。");
    return;
  }
  if(action === "llm"){
    toast("大模型判定中…", true);
    const r = await api("/api/llm_classify", {ids: [id]});
    toast(r.message || (r.ok ? "已判定" : "失败"), r.ok);
    if(r.ok) load();
    return;
  }
  if(action === "reply"){
    openReply(id);
    return;
  }
  if(action === "report"){
    // B 站评论直接调举报接口（协议就是 api.bilibili.com/x/v2/reply/report），
    // 推特还是老路子：打开原帖，采集器替你点开 ⋯ → 举报
    const platform = card.dataset.platform || "x";
    if(platform === "bilibili"){
      toast("举报中…", true);
      const r = await api("/api/bili_report", {ids: [id]});
      toast(r.message || (r.ok ? "已举报" : "举报失败"), r.ok);
      return;
    }
    const target = card.dataset.url || "";
    openUrl(target ? target + "#maggot-report" : target);
    toast("已打开推文：采集器会自动点开 ⋯ → 举报，原因和提交由你点");
    return;
  }
  if(action === "reveal"){
    const cached = maskedCache.get(id);
    const textEl = card.querySelector(".text");
    const evidEl = card.querySelector(".evid");
    if(btn.dataset.raw === "1"){
      // 已经显示原文了 → 点回去还原成脱敏
      if(cached){ textEl.textContent = cached.text; evidEl.textContent = cached.evidence; }
      btn.dataset.raw = "0";
      btn.textContent = "显示原文";
      return;
    }
    const d = await api("/api/raw?id=" + encodeURIComponent(id));
    if(!d.ok){ toast(d.message || "取不到原文", false); return; }
    textEl.textContent = d.text;
    evidEl.textContent = d.evidence;
    btn.dataset.raw = "1";
    btn.textContent = "还原脱敏";
    return;
  }
  act(id, action);
});

el("batchbar").addEventListener("click", (e)=>{
  const btn = e.target.closest("button[data-batch]");
  if(!btn) return;
  const kind = btn.dataset.batch;
  if(kind === "queue") startQueue(Array.from(selected));
  else batch(kind);
});

document.addEventListener("keydown", (e)=>{
  if(!el("modal").classList.contains("on")) return;
  const map = {"1":"hide","2":"report","3":"block","4":"skip"};
  if(map[e.key]) qAct(map[e.key]);
  if(e.key === "Escape") el("modal").classList.remove("on");
});

document.querySelectorAll(".ptab").forEach(btn=>{
  btn.addEventListener("click", ()=>{
    document.querySelectorAll(".ptab").forEach(b=>b.classList.remove("active"));
    btn.classList.add("active");
    platform = btn.dataset.platform || "all";
    load();
  });
});

document.querySelectorAll(".tab").forEach(tab=>{
  tab.addEventListener("click", ()=>{
    document.querySelectorAll(".tab").forEach(t=>t.classList.remove("active"));
    tab.classList.add("active");
    only = tab.dataset.only;
    load();
  });
});

let searchTimer = null;
el("q").addEventListener("input", (e)=>{
  query = e.target.value;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(load, 250);
});

load();

// 直接用 <地址>#audit 或 ?audit=1 打开「处理记录」，方便收藏
if(
  location.hash === "#audit" ||
  new URLSearchParams(location.search).get("audit") === "1"
){
  el("auditOpen").click();
}

// 采集器自动上报后自己刷新；只在总数变了才重排，免得打断"显示原文"的卡片
setInterval(async ()=>{
  try{
    const s = await api("/api/state");
    if(!s.ok) return;
    renderStats(s);
    if(s.items !== lastTotal){ lastTotal = s.items; load(); }
  }catch(e){ /* 网络瞬断，下一轮再说 */ }
}, 4000);
</script>
</body></html>
"""
