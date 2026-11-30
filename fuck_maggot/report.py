"""出报告：Markdown 给人看，JSONL 给程序吃，blocklist 给别的工具导入。"""

from __future__ import annotations

import json
from pathlib import Path

from .lexicon import CATEGORY_LABELS
from .mask import mask_evidence, mask_text
from .util import clip, display_width, pad


def _rows(rows) -> list[dict]:
    out = []
    for row in rows:
        out.append({k: row[k] for k in row.keys()} if not isinstance(row, dict) else dict(row))
    return out


def _escape(text: str) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def evidence(row, limit: int = 3) -> str:
    """把 signals JSON 压成一行人话。给 CLI / GUI 共用。"""
    try:
        raw = row.get("signals", "[]") if isinstance(row, dict) else row["signals"]
    except (KeyError, IndexError, TypeError):
        return ""
    try:
        signals = json.loads(raw) if isinstance(raw, str) else list(raw or [])
    except (json.JSONDecodeError, TypeError):
        return ""
    ordered = sorted(signals, key=lambda s: -float(s.get("weight", 0)))[:limit]
    parts = [str(s.get("detail") or s.get("code") or "") for s in ordered]
    return " + ".join(p for p in parts if p)


def _signals(row: dict) -> str:
    return evidence(row)


def _categories(row: dict) -> str:
    raw = row.get("categories") or ""
    cats = [c for c in str(raw).split(",") if c]
    return "、".join(CATEGORY_LABELS.get(c, c) for c in cats) or "-"


def _table(rows: list[dict], *, width: int = 56, mask_entries=None) -> str:
    if not rows:
        return "_（空）_\n"
    header = ["分数", "类别", "账号", "内容", "证据"]
    body = []
    for row in rows:
        text = _escape(row.get("text") or "")
        evid = _escape(_signals(row))
        if mask_entries:
            text = mask_text(text, mask_entries)
            evid = mask_evidence(evid, mask_entries)
        body.append(
            [
                f"{float(row.get('score') or 0):.1f}",
                _categories(row),
                "@" + str(row.get("screen_name") or row.get("author_id") or "?"),
                clip(text, width),
                clip(evid, 42),
            ]
        )
    widths = [display_width(h) for h in header]
    for line in body:
        for i, cell in enumerate(line):
            widths[i] = max(widths[i], display_width(cell))
    out = ["| " + " | ".join(pad(h, widths[i]) for i, h in enumerate(header)) + " |"]
    out.append("|" + "|".join("-" * (w + 2) for w in widths) + "|")
    for line in body:
        out.append("| " + " | ".join(pad(c, widths[i]) for i, c in enumerate(line)) + " |")
    return "\n".join(out) + "\n"


def render_markdown(
    rows, *, meta: dict | None = None, dry_run: bool = True, mask_entries=None
) -> str:
    rows = _rows(rows)
    meta = meta or {}
    block_rows = [r for r in rows if r.get("suggested") == "block"]
    review_rows = [r for r in rows if r.get("suggested") == "review"]

    lines = [
        "# 蛆除打辱 · 清扫报告",
        "",
        f"- 生成时间：{meta.get('generated_at', '-')}",
        f"- 数据库：`{meta.get('db', '-')}`",
        f"- 条目：{meta.get('total_items', len(rows))} 条，纳入本报告 {len(rows)} 条",
        f"- 建议拉黑：{len(block_rows)} 条 / 待复核：{len(review_rows)} 条",
        f"- 模式：{'干跑（未动账号）' if dry_run else '真实执行'}",
        f"- 脱敏：{'开（敏感词以 * 显示）' if mask_entries else '关（含原文）'}",
        "",
        "> 观点类条目（劳保跨 / truscum / 反跨 …）只进下面第二节，"
        "永远不会出现在「建议拉黑」里。要处理请只静音。",
        "",
        "## 一、建议拉黑",
        "",
        _table(block_rows, mask_entries=mask_entries),
        "",
        "## 二、待复核",
        "",
        _table(review_rows, mask_entries=mask_entries),
        "",
        "## 三、怎么用这份报告",
        "",
        "```bash",
        "# 先干跑看看会不会动到不该动的人",
        "fuck-maggot apply --action mute --min-score 6",
        "",
        "# 确认无误后再真动（会按 rate_limit_seconds 逐个人来）",
        "fuck-maggot apply --action mute --min-score 6 --live --yes",
        "```",
        "",
    ]
    return "\n".join(lines)


def render_jsonl(rows) -> str:
    out = []
    for row in _rows(rows):
        payload = dict(row)
        try:
            payload["signals"] = json.loads(payload.get("signals") or "[]")
        except (json.JSONDecodeError, TypeError):
            payload["signals"] = []
        out.append(json.dumps(payload, ensure_ascii=False))
    return "\n".join(out) + ("\n" if out else "")


def render_blocklist(rows) -> str:
    """纯 handle 列表，一行一个，方便丢进别的 blocklist 工具。"""
    seen: set[str] = set()
    lines: list[str] = []
    for row in _rows(rows):
        handle = str(row.get("screen_name") or "").strip().lstrip("@")
        if not handle or handle in seen:
            continue
        seen.add(handle)
        lines.append(handle)
    return "\n".join(lines) + ("\n" if lines else "")


def write(path: str | Path, text: str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p
