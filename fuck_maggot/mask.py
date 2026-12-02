"""展示层脱敏：把命中的敏感词打码成星号。

约定（重要）：
  * 只改**显示**，不改库里的原文。`data/maggot.db` 里留着完整文本，
    否则 `classify --all` 就没法重新判定了。
  * 打码规则：保留首字符，其余替换成 `*`。`跨畜` → `跨*`，`tranny` → `t*****`。
  * 覆盖绕词写法：`跨 畜`、`跨.畜`、`跨*畜` 都会被打成 `跨*`。
  * 只打码正文和证据里的敏感词，**不动 handle**——否则没法拿它去操作。
"""

from __future__ import annotations

import re

from .lexicon import Entry

MASK_CHAR = "*"

# 太弱的词不值得打码（`跨出`、`nt` 这种），否则正常文本会被打出一堆星号
MASK_MIN_WEIGHT = 2.0

# 链接不脱敏：URL 里的字母组合不该被打成星号
URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'）)】\]]+", re.IGNORECASE)
BARE_DOMAIN_RE = re.compile(
    r"[\w.-]+\.(?:com|io|org|net|co|me|app|dev|xyz|top|cc|tv|info|link|page|site|cn|gg|so|to|fun|live|pro)"
    r"(?:/[^\s<>\"'）)】\]]*)?",
    re.IGNORECASE,
)


def _loose(pattern: str) -> re.Pattern | None:
    """中文词中间允许插入分隔符：跨 畜 / 跨.畜 / 跨*畜 都算同一个词。"""
    chars = [c for c in pattern if not c.isspace()]
    if len(chars) < 2:
        return None
    if all(c.isascii() for c in chars):
        # 英文不搞松散匹配：in-between 之类的误伤太大
        return None
    body = r"[\s.\-_*·\u200b]*".join(re.escape(c) for c in chars)
    try:
        return re.compile(body, re.IGNORECASE)
    except re.error:
        return None


def _patterns_for(entry: Entry) -> list[re.Pattern]:
    out: list[re.Pattern] = []
    if entry.kind == "substring":
        out.append(re.compile(re.escape(entry.pattern), re.IGNORECASE))
        loose = _loose(entry.pattern)
        if loose is not None:
            out.append(loose)
    elif entry.kind == "word":
        out.append(
            re.compile(
                rf"(?<![0-9a-z]){re.escape(entry.pattern)}(?![0-9a-z])", re.IGNORECASE
            )
        )
    else:
        try:
            out.append(re.compile(entry.pattern, re.IGNORECASE))
        except re.error:
            pass
    return out


def url_spans(text: str) -> list[tuple[int, int]]:
    """链接的位置。链接整段不脱敏——URL 里的字母组合不该被打成星号。"""
    out: list[tuple[int, int]] = []
    for rx in (URL_RE, BARE_DOMAIN_RE):
        out.extend((m.start(), m.end()) for m in rx.finditer(text) if m.end() > m.start())
    return _merge(out)


def spans(text: str, entries: list[Entry]) -> list[tuple[int, int]]:
    return [span for span, _hard in spans_with_flag(text, entries)]


def spans_with_flag(text: str, entries: list[Entry]) -> list[tuple[tuple[int, int], bool]]:
    """返回 (区间, 是否硬打码)。

    硬打码 = 来自 mask=True 的词（比如「男的」）—— 这种词一律全星号，不留头字。
    只要一个区间被硬打码覆盖，整个合并后的区间都按全星号处理：
    「男的变不成女人」→ 「*******」，而不是留着「男的」两个字。
    """
    found: list[tuple[int, int, bool]] = []
    for entry in entries:
        # mask=True 的词不论权重都打码（权重只管打分 —— 比如「男的」：
        # 自述「我是男的」不该进队列，但屏幕上这两个字该糊掉）
        if not entry.pattern or (entry.weight < MASK_MIN_WEIGHT and not entry.mask):
            continue
        for rx in _patterns_for(entry):
            for match in rx.finditer(text):
                if match.end() > match.start():
                    found.append((match.start(), match.end(), bool(entry.mask)))
    links = url_spans(text)
    if links:
        found = [
            (start, end, hard)
            for start, end, hard in found
            if not any(start < link_end and end > link_start for link_start, link_end in links)
        ]
    found.sort(key=lambda item: (item[0], item[1]))
    merged: list[tuple[int, int, bool]] = []
    for start, end, hard in found:
        if merged and start <= merged[-1][1]:
            prev_start, prev_end, prev_hard = merged[-1]
            merged[-1] = (prev_start, max(prev_end, end), prev_hard or hard)
        else:
            merged.append((start, end, hard))
    return [((start, end), hard) for start, end, hard in merged]


def _merge(found: list[tuple[int, int]]) -> list[tuple[int, int]]:
    found.sort()
    merged: list[tuple[int, int]] = []
    for start, end in found:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _masked(match: str, keep: int) -> str:
    if len(match) <= keep:
        return MASK_CHAR * len(match)
    return match[:keep] + MASK_CHAR * (len(match) - keep)


def mask_text(text: str, entries: list[Entry], *, keep: int | None = None) -> str:
    if not text:
        return text
    found = spans_with_flag(text, entries)
    if not found:
        return text
    out: list[str] = []
    cursor = 0
    for (start, end), hard in found:
        piece = text[start:end]
        # 硬打码的词整个人打掉（「男的」→「**」），其余按「≤5 保 1、否则保 2」
        k = 0 if hard else (keep if keep is not None else (1 if len(piece) <= 5 else 2))
        out.append(text[cursor:start])
        out.append(_masked(piece, k))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def mask_evidence(text: str, entries: list[Entry]) -> str:
    """证据串形如 `[反华扣帽] 汉* + [威胁] 去*`。

    只打码方括号**后面**的命中词，别把类别名也打成 `[反*侮辱]`。
    """
    if not text:
        return text
    parts: list[str] = []
    for segment in text.split(" + "):
        if segment.startswith("[") and "] " in segment:
            head, _, tail = segment.partition("] ")
            parts.append(f"{head}] {mask_text(tail, entries)}")
        else:
            parts.append(mask_text(segment, entries))
    return " + ".join(parts)


def mask_row(row: dict, entries: list[Entry]) -> dict:
    """就地复制一份并打码，不动原对象。"""
    masked = dict(row)
    for key in ("text",):
        if masked.get(key):
            masked[key] = mask_text(str(masked[key]), entries)
    return masked
