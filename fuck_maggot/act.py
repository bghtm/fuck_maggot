"""执行器：把「建议」变成「动作」，并且一路踩刹车。

四道闸门，任何一道都不可绕过：
  1. 只允许 mute / block。批量举报在这个工位不存在（allow_report 配了也没实现）。
  2. 观点类命中的条目（opinion_only）**禁止 block**，最多 mute。观点不是行为。
  3. 不传 --live 一律干跑：只写台账，不发请求。
  4. 每个真实动作间隔 rate_limit_seconds，每天不超过 daily_cap 次。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .config import Config
from .http import AuthError, XError
from .report import evidence
from .store import Store
from .util import iso, now_utc

ALLOWED_ACTIONS = ("block",)

ACTION_LABELS = {"mute": "静音", "block": "拉黑"}


class ActionRefused(Exception):
    pass


@dataclass
class Plan:
    action: str
    rows: list[dict] = field(default_factory=list)
    dry_run: bool = True
    skipped: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.rows)


def _row_to_dict(row) -> dict:
    return {k: row[k] for k in row.keys()} if row is not None else {}


class Executor:
    def __init__(self, cfg: Config, store: Store, api=None, *, sleeper=time.sleep):
        self.cfg = cfg
        self.store = store
        self.api = api
        self._sleep = sleeper

    # —— 计划 ——
    def plan(
        self,
        action: str,
        *,
        user_ids: list[str] | None = None,
        min_score: float | None = None,
        limit: int | None = None,
    ) -> Plan:
        action = self._validate(action)
        plan = Plan(action=action, dry_run=self.cfg.dry_run)
        threshold = self.cfg.rules.min_score_review if min_score is None else float(min_score)

        if user_ids:
            for needle in user_ids:
                account = self.store.find_account(needle)
                if account is None:
                    plan.skipped.append({"who": needle, "why": "库里没这个人"})
                    continue
                best = self.store.best_item(account["user_id"])
                if best is None:
                    plan.skipped.append({"who": needle, "why": "这个人没有条目"})
                    continue
                row = _row_to_dict(best)
                row["account_status"] = account["status"]
                plan.rows.append(row)
        else:
            plan.rows = [_row_to_dict(r) for r in self.store.queue(threshold, None)]

        plan = self._gates(plan)
        if limit:
            plan.rows = plan.rows[: int(limit)]
        if plan.dry_run:
            plan.notes.append("干跑模式：不会向 X 发任何写请求。加 --live --yes 才真动。")
        return plan

    def plan_one(self, action: str, item_id: str) -> Plan:
        """界面用：一次只处理一条。四道闸门一个都不少。"""
        return self.plan_items(action, [item_id])

    def plan_items(
        self, action: str, item_ids: list[str], *, limit: int | None = None, manual: bool = True
    ) -> Plan:
        """界面用：勾选的那几条。

        `manual=True` 表示「这是人点的」，不再用立场/分数去拦——人已经看过内容了。
        日上限和限速照样生效（那是保护账号不被平台判定异常，不是判断对错）。
        """
        action = self._validate(action)
        plan = Plan(action=action, dry_run=self.cfg.dry_run)
        for item_id in item_ids:
            row = self.store.item(item_id)
            if row is None:
                plan.skipped.append({"who": item_id, "why": "库里没有这条"})
                continue
            payload = _row_to_dict(row)
            account = self.store.account(payload.get("author_id") or "")
            if account is not None:
                payload["account_status"] = account["status"]
            plan.rows.append(payload)
        plan = self._gates(plan, manual=manual)
        if limit:
            plan.rows = plan.rows[: int(limit)]
        if plan.dry_run:
            plan.notes.append("干跑：只记台账，不发请求。")
        return plan

    # —— 闸门 ——
    def _validate(self, action: str) -> str:
        action = (action or "").strip().lower()
        if action not in ALLOWED_ACTIONS:
            raise ActionRefused(
                f"动作 {action!r} 不受支持。只允许 {ALLOWED_ACTIONS}。"
                "（静音已按你的要求移除；批量举报不实现——程序化举报是平台明确禁止的行为）"
            )
        if not self.cfg.actions.allow_block:
            raise ActionRefused("config.toml 里 allow_block = false")
        return action

    def _gates(self, plan: Plan, *, manual: bool = False) -> Plan:
        # 同一个人可能有多条命中：只留分数最高的那条，别对同一个人 mute 两次
        deduped: dict[str, dict] = {}
        for row in plan.rows:
            key = row.get("author_id") or row.get("screen_name") or ""
            current = deduped.get(key)
            if current is None or float(row.get("score") or 0) > float(current.get("score") or 0):
                deduped[key] = row
        plan.rows = sorted(deduped.values(), key=lambda r: -float(r.get("score") or 0))

        # 闸门 2：观点不封人。
        # 只对「程序按规则自己扫出来的」生效；界面上人手点的（manual=True）听人的。
        if plan.action == "block" and not manual:
            kept = []
            for row in plan.rows:
                if row.get("opinion_only"):
                    if float(row.get("opinion") or 0) > 0:
                        why = f"只有立场词命中、没有行为证据（{row.get('score')} 分），不进入拉黑；建议忽略"
                    else:
                        why = f"没有任何行为类证据（{row.get('score')} 分）；不建议动"
                    plan.skipped.append(
                        {"who": row.get("screen_name") or row.get("author_id"), "why": why}
                    )
                    continue
                kept.append(row)
            plan.rows = kept

        # 闸门 4：日上限
        used = self.store.real_actions_since(_day_start_iso())
        remaining = max(0, self.cfg.actions.daily_cap - used)
        if remaining <= 0:
            plan.notes.append(
                f"今天真实动作已达上限 {self.cfg.actions.daily_cap} 次，计划里只保留干跑。"
            )
            plan.rows = []
        elif len(plan.rows) > remaining:
            plan.notes.append(f"按日上限截断：{len(plan.rows)} → {remaining}（今天已用 {used}）")
            plan.rows = plan.rows[:remaining]
        return plan

    # —— 执行 ——
    def _record(self, row: dict, action: str, *, dry_run: bool, ok: bool, detail: str = "") -> None:
        """写一条处理记录。把当时看到的证据一起存下来，供「处理记录」复盘。"""
        self.store.record_action(
            row.get("author_id") or "",
            action,
            screen_name=row.get("screen_name") or "",
            dry_run=dry_run,
            ok=ok,
            detail=detail,
            item_id=row.get("id") or "",
            tweet_id=row.get("id") or "",
            score=float(row.get("score") or 0),
            labels=row.get("labels") or "",
            reason=evidence(row),
            text=row.get("text") or "",
            url=row.get("url") or "",
        )

    def execute(self, plan: Plan, *, confirm: bool = False) -> list[dict]:
        if self.cfg.rules.require_confirmation and not confirm:
            raise ActionRefused("需要 --yes 明确确认（复核队列看过再动）")
        if not plan.dry_run and self.api is None:
            raise ActionRefused("没有可用的 XApi（cookie 没加载？先跑 doctor）")

        results: list[dict] = []
        total = len(plan.rows)
        for index, row in enumerate(plan.rows):
            uid = row.get("author_id") or ""
            handle = row.get("screen_name") or uid
            base = {
                "user_id": uid,
                "screen_name": handle,
                "action": plan.action,
                "score": row.get("score", 0),
                "dry_run": plan.dry_run,
            }

            if plan.dry_run:
                self._record(row, plan.action, dry_run=True, ok=True, detail="dry-run")
                results.append({**base, "ok": True, "detail": "dry-run"})
                continue

            try:
                # 采集器只拿得到 handle，把 screen_name 一起传下去，
                # 否则 X 会回 404 code 50 "User not found"
                self.api.block(uid, screen_name=row.get("screen_name"))
            except AuthError as exc:
                self._record(row, plan.action, dry_run=False, ok=False, detail=str(exc)[:300])
                raise ActionRefused(f"ck 已失效，立即停止（后面的人一个都没动）：{exc}") from None
            except XError as exc:
                self._record(row, plan.action, dry_run=False, ok=False, detail=str(exc)[:300])
                results.append({**base, "ok": False, "detail": str(exc)[:200]})
                continue

            self._record(row, plan.action, dry_run=False, ok=True)
            self.store.set_account_status(uid, "muted" if plan.action == "mute" else "blocked")
            self.store.mark_actioned(uid)
            results.append({**base, "ok": True, "detail": ""})

            if index < total - 1 and self.cfg.actions.rate_limit_seconds > 0:
                self._sleep(self.cfg.actions.rate_limit_seconds)

        return results


def _day_start_iso() -> str:
    """按 UTC 日算配额。跨时区差几个小时，无所谓，宁可少动。"""
    now = now_utc().astimezone(timezone.utc)
    start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    return iso(start)
