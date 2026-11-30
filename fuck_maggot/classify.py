"""分类引擎：把一条回复算成一个可解释的分数。

原则：
  * 每一个加分项都必须留下痕迹（Signal），报告里要能回答"凭什么给他 7 分"。
  * 不用单一命中就下结论：词表 + 历史 + 账号特征叠加。
  * 观点类词条的分进另一只桶，最多把人送进复核队列。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime

from .lexicon import CATEGORY_LABELS, LABEL_ORDER, Entry, label_of
from .models import Author, Item
from .util import now_utc

ZW_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")

# 绕词用的填充字符：去空格、去标点、去零宽，再匹配一遍
SQUEEZE_RE = re.compile(
    r"[\s\u200b-\u200f\u2060\ufeff\.\,\:\;\!\?，。、：；！？\*\-_·~`'\"“”‘’|/\\()\[\]{}<>]+"
)

# 批量注册的号常见形态：字母 + 一长串数字
BOT_NAME_RE = re.compile(r"^[a-z]{2,}\d{7,}$")

DEFAULT_WEIGHTS = {
    "lexicon": 1.0,
    "repeat": 1.8,
    "bot": 0.9,
    "multi_category": 1.2,
    "dogwhistle": 2.0,
    "opinion": 0.7,
}


def normalize(text: str) -> str:
    """NFKC + 小写 + 去零宽。中文全角标点会被 NFKC 收成半角，后面一起挤掉。"""
    t = unicodedata.normalize("NFKC", text or "").casefold()
    return ZW_RE.sub("", t)


def squeeze(text: str) -> str:
    """把分隔符全挤掉，专门对付「跨 畜」「跨.畜」「跨\u200b畜」。"""
    return SQUEEZE_RE.sub("", text)


@dataclass
class Signal:
    code: str
    weight: float
    detail: str = ""
    category: str = ""
    tier: str = ""

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "weight": self.weight,
            "detail": self.detail,
            "category": self.category,
            "tier": self.tier,
        }


@dataclass
class Verdict:
    item_id: str = ""
    score: float = 0.0
    harassment: float = 0.0
    opinion: float = 0.0
    signals: list[Signal] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    suggested: str = "ignore"
    opinion_only: bool = False
    locked: bool = False  # 不可忽略（黑话 + 辱骂同现）

    @property
    def codes(self) -> list[str]:
        return [s.code for s in self.signals]

    def reasons(self, limit: int = 3) -> str:
        parts = [s.detail for s in sorted(self.signals, key=lambda s: -s.weight) if s.detail]
        return " + ".join(parts[:limit]) if parts else "无命中"

    def to_dict(self) -> dict:
        return {
            "item_id": self.item_id,
            "score": self.score,
            "harassment": self.harassment,
            "opinion": self.opinion,
            "suggested": self.suggested,
            "opinion_only": self.opinion_only,
            "locked": self.locked,
            "categories": list(self.categories),
            "labels": list(self.labels),
            "signals": [s.to_dict() for s in self.signals],
        }


def bot_heuristics(author: Author, now: datetime | None = None) -> tuple[float, list[str]]:
    """号本身像不像批量号。只有拿得到数据才判，没有数据就不加分（不猜）。"""
    now = now or now_utc()
    reasons: list[str] = []
    score = 0.0
    known = bool(
        author.followers or author.following or author.tweets or author.created_at or author.bio
    )
    if not known:
        return 0.0, []

    if author.created_at:
        age = (now - author.created_at).days
        if 0 <= age < 30:
            score += 0.30
            reasons.append(f"账号仅 {age} 天")
        elif 0 <= age < 90:
            score += 0.15
            reasons.append(f"账号仅 {age} 天")
    if author.default_avatar:
        score += 0.25
        reasons.append("默认头像")
    if author.following >= 500 and author.followers <= 20:
        score += 0.25
        reasons.append(f"关注 {author.following} / 粉丝 {author.followers}")
    if author.followers <= 2 and author.tweets <= 5:
        score += 0.15
        reasons.append("空号特征")
    if author.screen_name and BOT_NAME_RE.match(author.screen_name.casefold()):
        score += 0.30
        reasons.append("用户名像批量注册")
    if not author.bio and author.followers <= 5:
        score += 0.10
        reasons.append("无简介")
    return min(1.0, score), reasons


class Classifier:
    def __init__(
        self,
        entries: list[Entry],
        *,
        weights: dict[str, float] | None = None,
        min_score_review: float = 2.0,
        min_score_block: float = 6.0,
    ):
        self.entries = list(entries)
        self.weights = dict(DEFAULT_WEIGHTS)
        self.weights.update({k: float(v) for k, v in (weights or {}).items()})
        self.min_review = float(min_score_review)
        self.min_block = float(min_score_block)

    def classify(
        self,
        item: Item,
        prior_hostile: int = 0,
        now: datetime | None = None,
    ) -> Verdict:
        verdict = Verdict(item_id=item.key)
        text = item.text or ""
        norm = normalize(text)
        sq = squeeze(norm)

        # —— 1. 词表命中：同一类别只取最高分那一条，避免同一句话刷爆分数 ——
        best_by_category: dict[str, tuple[Entry, float, str]] = {}
        for entry in self.entries:
            hit = entry.find(norm, sq)
            if hit is None:
                continue
            bonus = 0.0
            if (
                entry.kind == "substring"
                and entry.pattern.casefold() in sq
                and entry.pattern.casefold() not in norm
            ):
                bonus = 0.5  # 隔着填充符命中，说明是刻意绕词
            if entry.tier == "opinion":
                weight = entry.weight * self.weights["opinion"]
            else:
                weight = (entry.weight + bonus) * self.weights["lexicon"]
            current = best_by_category.get(entry.category)
            if current is None or weight > current[1]:
                best_by_category[entry.category] = (entry, weight, hit)

        harassment_categories: set[str] = set()
        for category, (entry, weight, hit) in sorted(best_by_category.items()):
            if entry.tier == "opinion":
                verdict.opinion += weight
                verdict.signals.append(
                    Signal(f"lex:{entry.id}", weight, f"[观点] {hit}", category, "opinion")
                )
            else:
                verdict.harassment += weight
                harassment_categories.add(category)
                verdict.signals.append(
                    Signal(
                        f"lex:{entry.id}",
                        weight,
                        f"[{CATEGORY_LABELS.get(category, category)}] {hit}",
                        category,
                        "harassment",
                    )
                )
            verdict.categories.append(category)
            tag = label_of(entry)
            if tag and tag not in verdict.labels:
                verdict.labels.append(tag)

        # —— 2. 弱黑话 + 辱骂同现：这不是随口一说，是定向攻击 ——
        # 「跨区 / 跨出」这种词单独出现歧义太大（跨区通勤、跨出一步），
        # 但它们和辱骂词挤在同一句里，基本就是在骂人。
        weak_dogwhistles = [
            (entry, hit)
            for entry, _w, hit in best_by_category.values()
            if entry.weight < 2.0
            and entry.category in ("transphobia", "nationalism", "nationalist_slur")
        ]
        strong_abuse = [
            (entry, hit)
            for entry, _w, hit in best_by_category.values()
            if entry.tier == "harassment" and entry.weight >= 2.0
        ]
        if weak_dogwhistles and strong_abuse:
            bonus = self.weights.get("dogwhistle", 2.0)
            verdict.harassment += bonus
            verdict.locked = True
            verdict.signals.append(
                Signal(
                    "dogwhistle",
                    bonus,
                    f"黑话+辱骂同现（{weak_dogwhistles[0][1]} + {strong_abuse[0][1]}）",
                    "",
                )
            )

        # —— 3. 同时踩多个辱骂类别：这是围攻话术，不是一个词的问题 ——
        if len(harassment_categories) >= 2:
            bonus = self.weights["multi_category"] * (len(harassment_categories) - 1)
            verdict.harassment += bonus
            verdict.signals.append(
                Signal(
                    "multi_category",
                    bonus,
                    f"同时命中 {len(harassment_categories)} 类",
                    "",
                )
            )

        # —— 3. 惯犯加成：同一个人在库里已经有劣迹 ——
        if prior_hostile > 0:
            count = min(int(prior_hostile), 3)
            weight = self.weights["repeat"] * count
            verdict.harassment += weight
            verdict.signals.append(
                Signal("repeat", weight, f"此人有 {prior_hostile} 条前科", "")
            )

        # —— 4. 账号特征 ——
        bot_score, bot_reasons = bot_heuristics(item.author, now)
        if bot_score >= 0.5:
            weight = self.weights["bot"] * bot_score
            verdict.harassment += weight
            verdict.signals.append(
                Signal("bot", weight, "号特征：" + "、".join(bot_reasons[:3]), "")
            )

        # —— 5. 汇总 ——
        verdict.harassment = round(verdict.harassment, 2)
        verdict.opinion = round(verdict.opinion, 2)
        verdict.score = round(verdict.harassment + verdict.opinion, 2)
        verdict.categories = sorted(set(verdict.categories))
        verdict.opinion_only = verdict.harassment <= 0.0

        # 标签只按词条所属阵营来，不再额外叠「仇恨」——
        # 反跨的归「顺蛆」、扣帽子的归「粉蛆」，通用骂人才归「仇恨」。
        ordered = [name for name in LABEL_ORDER if name in verdict.labels]
        verdict.labels = ordered + [n for n in verdict.labels if n not in LABEL_ORDER]

        if verdict.harassment >= self.min_block:
            verdict.suggested = "block"
        elif verdict.score >= self.min_review:
            verdict.suggested = "review"
        else:
            verdict.suggested = "ignore"
        # 锁定的条目永远不进「建议忽略」，免得被「忽略低分」一键扫掉
        if verdict.locked and verdict.suggested == "ignore":
            verdict.suggested = "review"
        return verdict

    # —— 方便测试的批量入口 ——
    def classify_all(self, items: list[Item], history: dict[str, int] | None = None) -> list[Verdict]:
        history = history or {}
        return [self.classify(item, prior_hostile=history.get(item.author.id, 0)) for item in items]


__all__ = [
    "Classifier",
    "Signal",
    "Verdict",
    "bot_heuristics",
    "normalize",
    "squeeze",
]
