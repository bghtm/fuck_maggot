"""导入器：把浏览器里抓下来的东西变成 Item。

为什么主力是导入而不是自动抓：
  X 的读端点（mentions / notifications）现在要 GraphQL + 每请求一个
  `x-client-transaction-id`，那个值要用他们的 JS bundle 现算（见 docs/X_API_NOTES.md）。
  与其塞一份随时会坏的黑盒实现，不如把"读"交给浏览器侧（油猴脚本抓 DOM），
  本工具专心做"判定 + 记账 + 有节制地执行"。

支持格式：
  *.json / *.jsonl / *.ndjson   列表、{"items": [...]}、{"data": [...]}
  *.tsv / *.csv                 表头含 text / author / screen_name
  *.txt                         每行 `@handle<TAB>正文` 或 `@handle: 正文`
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from .models import Item

HEADER_KEYS = {"text", "full_text", "content", "author", "screen_name", "username", "handle", "url"}

# 推文链接里的 handle 就是这条推文的作者——比 DOM 里猜的、比粘贴时填的都可靠
_URL_HANDLE = re.compile(r"x\.com/([A-Za-z0-9_]{1,15})/status/\d+", re.IGNORECASE)


def url_handle(url: str) -> str:
    match = _URL_HANDLE.search(url or "")
    return match.group(1) if match else ""


def fix_author_from_url(item: Item) -> bool:
    """URL 和 author 打架时，以 URL 为准。返回是否改过。"""
    handle = url_handle(item.url)
    if not handle:
        return False
    if handle.casefold() == (item.author.screen_name or "").casefold():
        return False
    item.author.screen_name = handle
    return True


def _from_json_blob(data, kind: str | None) -> list[Item]:
    if isinstance(data, dict):
        for key in ("items", "data", "tweets", "results", "notifications", "captures"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list):
        return []
    items: list[Item] = []
    for row in data:
        if not isinstance(row, dict):
            continue
        try:
            items.append(Item.from_dict(row, kind=kind))
        except (TypeError, ValueError):
            continue
    return items


def _looks_like_header(cells: list[str]) -> bool:
    return any(c.strip().casefold() in HEADER_KEYS for c in cells)


def _from_table(text: str, *, delimiter: str, kind: str | None) -> list[Item]:
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return []
    header: list[str] = []
    if _looks_like_header(rows[0]):
        header = [c.strip().casefold() for c in rows[0]]
        rows = rows[1:]

    def cell(row: list[str], *names: str) -> str:
        for name in names:
            if name in header:
                idx = header.index(name)
                if idx < len(row):
                    return row[idx]
        return ""

    items: list[Item] = []
    for row in rows:
        if header:
            payload = {
                "id": cell(row, "id", "tweet_id", "status_id"),
                "text": cell(row, "text", "full_text", "content"),
                "screen_name": cell(row, "screen_name", "username", "handle", "author"),
                "created_at": cell(row, "created_at", "time", "date"),
                "url": cell(row, "url", "link", "permalink"),
            }
        else:
            if len(row) < 2:
                continue
            payload = {"screen_name": row[0].lstrip("@").strip(), "text": row[1]}
        if not payload.get("text"):
            continue
        items.append(Item.from_dict(payload, kind=kind))
    return items


def _from_lines(text: str, kind: str | None) -> list[Item]:
    items: list[Item] = []
    for line in text.splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        handle = ""
        body = raw
        if "\t" in raw:
            handle, _, body = raw.partition("\t")
        elif raw.startswith("@") and ":" in raw:
            handle, _, body = raw.partition(":")
        elif raw.startswith("@"):
            handle, _, body = raw.partition(" ")
        handle = handle.strip().lstrip("@")
        body = body.strip()
        if not handle or not body:
            continue
        items.append(Item.from_dict({"screen_name": handle, "text": body}, kind=kind))
    return items


def parse_text(text: str, *, suffix: str = "", kind: str | None = None) -> list[Item]:
    """从一段文本解析；suffix 只用来判断大概是什么格式。"""
    suffix = (suffix or "").casefold()
    items: list[Item] = []

    if suffix in (".jsonl", ".ndjson"):
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                items.extend(_from_json_blob(json.loads(line), kind))
            except json.JSONDecodeError:
                continue
    elif suffix == ".json":
        try:
            items = _from_json_blob(json.loads(text), kind)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"[!] 不是合法 JSON：{exc}") from None
    elif suffix in (".tsv", ".tab"):
        items = _from_table(text, delimiter="\t", kind=kind)
    elif suffix == ".csv":
        items = _from_table(text, delimiter=",", kind=kind)
    else:
        stripped = text.lstrip()
        first_line = text.splitlines()[0] if text.splitlines() else ""
        if stripped[:1] in "[{":
            try:
                items = _from_json_blob(json.loads(text), kind)
            except json.JSONDecodeError:
                items = _from_lines(text, kind)
        elif "\t" in first_line and _looks_like_header(first_line.split("\t")):
            items = _from_table(text, delimiter="\t", kind=kind)
        else:
            items = _from_lines(text, kind)

    # 去重（保留首次出现的顺序）
    seen: set[str] = set()
    unique: list[Item] = []
    for item in items:
        if item.key in seen:
            continue
        seen.add(item.key)
        unique.append(item)
    return unique


def load_items(path: str | Path, *, kind: str | None = None) -> list[Item]:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"[!] 文件不存在：{p}")
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    return parse_text(text, suffix=p.suffix, kind=kind)
