"""判定流水线。CLI 和界面共用同一套，避免两边打分不一致。"""

from __future__ import annotations

from .classify import Classifier
from .config import Config
from .models import Author, Item
from .store import Store
from .util import parse_dt


def classifier_for(cfg: Config, entries: list) -> Classifier:
    return Classifier(
        entries,
        weights=cfg.weights,
        min_score_review=cfg.rules.min_score_review,
        min_score_block=cfg.rules.min_score_block,
    )


def classify_pending(
    cfg: Config, classifier: Classifier, store: Store, *, redo: bool = False, limit: int | None = None
) -> dict[str, int]:
    """把还没判定的条目打一遍分。返回 {total, block, review, ignore}。"""
    counts = {"total": 0, "block": 0, "review": 0, "ignore": 0}
    for row in store.classifiable(limit=limit, redo=redo):
        author = Author(
            id=row["author_id"] or "",
            screen_name=row["screen_name"] or "",
            followers=int(row["a_followers"] or 0),
            following=int(row["a_following"] or 0),
            created_at=parse_dt(row["a_created"]),
        )
        item = Item(
            id=row["id"],
            kind=row["kind"] or "reply",
            author=author,
            text=row["text"] or "",
            created_at=parse_dt(row["created_at"]),
            url=row["url"] or "",
        )
        verdict = classifier.classify(
            item,
            prior_hostile=store.prior_hostile(
                author.id, exclude=item.id, before=row["created_at"] or None
            ),
        )
        store.save_verdict(verdict)
        counts[verdict.suggested] = counts.get(verdict.suggested, 0) + 1
        counts["total"] += 1
    return counts
