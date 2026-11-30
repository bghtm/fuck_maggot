"""X API 薄封装。

★ 域名很关键 ★
网页 cookie 只能打 **`https://x.com/i/api/...`**（前端自己用的那套）。
`api.x.com` / `api.twitter.com` 是给付费开发者 API 用的，拿 cookie 打过去
一律 `404 code 34`（"Sorry, that page does not exist"）——很多人卡在这儿。

实测（2026-11，带网页 ck）：
  ✅ /1.1/blocks/list.json          读，可用
  ✅ /1.1/mutes/users/list.json     读，可用
  ✅ /1.1/blocks/create.json        写，端点活着（拿自己试会回 "can't block yourself"）
  ✅ /1.1/mutes/users/create.json   写，同上
  ❌ /1.1/account/verify_credentials.json   已下线（404）
  ❌ /1.1/users/show.json / users/lookup    已下线（404）
  ❌ /1.1/statuses/mentions_timeline.json   已下线

所以：**身份不再能靠 API 问出来**，自己的 handle 改由两种方式得到——
`fuck-maggot me <handle>` 手动设，或者油猴采集器在页面上读到后随上报一起送来。
"""

from __future__ import annotations

import urllib.parse

from .http import ApiError, CapabilityError, Session
from .models import Item


class XApi:
    BASE = "https://x.com/i/api"

    def __init__(self, session: Session):
        self.session = session

    # —— 身份（本地读，不发请求）——
    def own_user_id(self) -> str:
        return self.own_user_id_from(self.session.jar)

    @staticmethod
    def own_user_id_from(jar: dict) -> str:
        """从 twid cookie 解出自己的 numeric id。零请求、零风险。"""
        raw = jar.get("twid", "") or ""
        value = urllib.parse.unquote(urllib.parse.unquote(raw))
        if value.startswith("u="):
            return value[2:]
        return value

    def verify(self) -> dict:
        """老接口，X 已下线。保留是为了在你换到还能用的环境时自动生效。"""
        try:
            data = self.session.get_json(
                f"{self.BASE}/1.1/account/verify_credentials.json",
                params={"include_entities": "false", "skip_status": "true"},
                retries=0,
            )
        except ApiError as exc:
            if exc.status == 404:
                raise CapabilityError(
                    "X 已下线 verify_credentials（404）。改用自己的 handles：\n"
                    "  fuck-maggot me 你的handle        # 手动设置\n"
                    "  或让油猴采集器上报一次——它会在页面侧读到你的 handle 并一起送来。"
                ) from None
            raise
        if not isinstance(data, dict) or not data.get("screen_name"):
            raise CapabilityError(f"verify_credentials 返回异常：{str(data)[:120]}")
        return data

    # —— 读 ——
    def blocks_list(self, count: int = 1) -> dict:
        return self.session.get_json(
            f"{self.BASE}/1.1/blocks/list.json", params={"count": max(1, min(count, 200))}
        )

    def mutes_list(self, count: int = 1) -> dict:
        return self.session.get_json(
            f"{self.BASE}/1.1/mutes/users/list.json",
            params={"count": max(1, min(count, 200))},
        )

    # —— 写 ——
    def _target(self, ref: str, screen_name: str | None = None) -> dict:
        """v1.1 的写端点两种都收：数字用 user_id，handle 用 screen_name。

        采集器拿不到数字 id，库里存的可能是 handle——直接塞给 user_id 会得到
        `404 {"code":50,"message":"User not found."}`，这就是拉黑一直失败的原因。
        """
        ref = str(ref or "").strip()
        handle = str(screen_name or "").strip().lstrip("@")
        if ref.isdigit():
            return {"user_id": ref}
        if handle:
            return {"screen_name": handle}
        if ref:
            return {"screen_name": ref.lstrip("@")}
        raise CapabilityError("这条没有 user_id 也没有 screen_name，动不了")

    def _write(self, path: str, ref: str, screen_name: str | None = None) -> dict:
        return self.session.post_form(f"{self.BASE}{path}", self._target(ref, screen_name))

    def mute(self, ref: str, screen_name: str | None = None) -> dict:
        return self._write("/1.1/mutes/users/create.json", ref, screen_name)

    def unmute(self, ref: str, screen_name: str | None = None) -> dict:
        return self._write("/1.1/mutes/users/destroy.json", ref, screen_name)

    def block(self, ref: str, screen_name: str | None = None) -> dict:
        return self._write("/1.1/blocks/create.json", ref, screen_name)

    def unblock(self, ref: str, screen_name: str | None = None) -> dict:
        return self._write("/1.1/blocks/destroy.json", ref, screen_name)

    # —— 明确不可用 ——
    def lookup(self, *args, **kwargs):
        raise CapabilityError(
            "users/lookup 与 users/show 已被 X 下线（404）。要补账号特征，"
            "靠采集器在页面上顺手抓，或者手工补。"
        )

    def mentions(self, count: int = 50, since_id: str | None = None) -> list[Item]:
        raise CapabilityError(
            "v1.1 mentions_timeline 已下线，通知/回复只能靠采集器在页面侧抓 "
            "（它现在会自动上报，你不用手动导）。"
        )

    # —— 体检 ——
    def preflight(self) -> None:
        """只读探一下 ck 还活不活。真执行前必跑，避免写请求打一堆 401。"""
        try:
            self.blocks_list(1)
        except ApiError as exc:
            from .http import AuthError

            raise AuthError(f"ck 不可用（blocks/list 就失败了）：{exc}") from None

    def probe(self) -> dict[str, str]:
        report: dict[str, str] = {}
        uid = self.own_user_id()
        report["twid → user_id"] = uid or "（cookie 里没有 twid）"

        try:
            data = self.blocks_list(1)
            total = len(data.get("users") or []) if isinstance(data, dict) else 0
            report["blocks/list"] = f"OK（返回 {total} 条）"
        except ApiError as exc:
            report["blocks/list"] = f"FAIL {exc}"

        try:
            data = self.mutes_list(1)
            total = len(data.get("users") or []) if isinstance(data, dict) else 0
            report["mutes/users/list"] = f"OK（返回 {total} 条）"
        except ApiError as exc:
            report["mutes/users/list"] = f"FAIL {exc}"

        try:
            self.verify()
            report["verify_credentials"] = "OK"
        except CapabilityError:
            report["verify_credentials"] = "已下线（预期，不影响使用）"
        except ApiError as exc:
            report["verify_credentials"] = f"FAIL {exc}"

        report["写端点"] = "未探测（block/mute 成功路径只有真执行时才验证）"
        return report
