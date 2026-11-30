"""裸 HTTP 层：只用标准库，方便你审计每一根头。

X（推特）现在的门槛，按从易到难：
  1. `authorization: Bearer <公开 web bearer>`  —— 不是秘密，每个 x.com 页面 HTML 里都有
  2. `x-csrf-token: <ct0>`                      —— cookie 里的，必须有
  3. `x-client-transaction-id: <每请求一算>`     —— GraphQL 才有，要用他们的 JS bundle 反算
  4. `cookie: auth_token=...`                   —— 会话本体

本模块把 1/2/4 处理干净；3 在这里只留了插口（见 docs/X_API_NOTES.md）。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .cookies import cookie_header

# 公开的 web bearer（x.com 前端 JS 里硬编码的那一串），不是账号凭据。
WEB_BEARER = (
    "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
    "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)


class XError(Exception):
    """所有 X 相关错误的基类。"""


class NetworkError(XError):
    pass


class ApiError(XError):
    def __init__(self, message: str, *, status: int = 0, payload: Any = None):
        super().__init__(message)
        self.status = status
        self.payload = payload


class AuthError(ApiError):
    """401/403：ck 过期、ct0 对不上，或者账号已被风控。"""


class RateLimited(ApiError):
    def __init__(self, message: str, *, reset_at: float | None = None, **kw):
        super().__init__(message, **kw)
        self.reset_at = reset_at


class CapabilityError(XError):
    """接口本身不可用（例如 v1.1 的 mentions 被关掉、GraphQL 缺 transaction-id）。"""


# X 的 403 有两种：真的没登录，或者"登录了但你这个操作不允许"。
# 靠 errors[0].code 区分，否则会把 "can't block yourself" 误报成 ck 失效。
AUTH_ERROR_CODES = {32, 64, 89, 326, 353}


def _error_body(detail: str) -> tuple[int, str]:
    try:
        data = json.loads(detail)
    except (json.JSONDecodeError, TypeError):
        return 0, detail[:200]
    if isinstance(data, dict):
        errors = data.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            try:
                code = int(errors[0].get("code") or 0)
            except (TypeError, ValueError):
                code = 0
            return code, str(errors[0].get("message") or "")[:200]
        if data.get("detail"):
            return 0, str(data["detail"])[:200]
    return 0, detail[:200]


class Session:
    """带 cookie + csrf 的最小会话。所有请求都从这里出，方便统一限速和审计。"""

    def __init__(
        self,
        jar: dict[str, str],
        *,
        timeout: float = 25.0,
        bearer: str | None = None,
        lang: str = "zh-cn",
        retries: int = 2,
        sleeper=time.sleep,
    ):
        from .cookies import missing_required

        missing = missing_required(jar)
        if missing:
            raise AuthError(f"cookie 缺关键项：{', '.join(missing)}（auth_token 与 ct0 都必须有）")
        self.jar = dict(jar)
        self.timeout = timeout
        self.bearer = bearer or WEB_BEARER
        self.lang = lang
        self.retries = max(0, int(retries))
        self._sleep = sleeper
        self.last_status: int = 0

    # —— 头部 ——
    def headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "authorization": f"Bearer {self.bearer}",
            "cookie": cookie_header(self.jar),
            "x-csrf-token": self.jar.get("ct0", ""),
            "user-agent": DEFAULT_UA,
            "accept": "*/*",
            "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
            "x-twitter-active-user": "yes",
            "x-twitter-auth-type": "OAuth2Session",
            "x-twitter-client-language": self.lang,
            "content-type": "application/x-www-form-urlencoded",
        }
        if extra:
            h.update({k.lower(): v for k, v in extra.items() if v is not None})
        return h

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        retries: int | None = None,
    ) -> Any:
        method = method.upper()
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}{urllib.parse.urlencode(clean, doseq=True)}"

        body: bytes | None = None
        hdrs = self.headers(headers)
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs["content-type"] = "application/json"
        elif data is not None:
            body = urllib.parse.urlencode({k: v for k, v in data.items() if v is not None}).encode()

        attempts = self.retries if retries is None else max(0, int(retries))
        last_exc: XError | None = None
        for attempt in range(attempts + 1):
            req = urllib.request.Request(
                url, data=body if method != "GET" else None, headers=hdrs, method=method
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    self.last_status = resp.status
                    return self._parse(resp)
            except urllib.error.HTTPError as exc:
                self.last_status = exc.code
                try:
                    detail = exc.read()[:4000].decode("utf-8", "replace")
                except Exception:  # noqa: BLE001 - 读不到 body 不影响判断
                    detail = ""
                if exc.code in (401, 403):
                    code, message = _error_body(detail)
                    if exc.code == 403 and code and code not in AUTH_ERROR_CODES:
                        # 登录是好的，只是这个操作被拒（例如 "can't block yourself"）
                        raise ApiError(
                            f"HTTP 403：{message or '操作被拒'}（code {code}）",
                            status=403,
                            payload=detail,
                        ) from None
                    raise AuthError(
                        f"HTTP {exc.code}：{message or 'ck 失效 / ct0 不匹配 / 账号被风控'}。"
                        f"重新导出 cookie 再试。",
                        status=exc.code,
                        payload=detail,
                    ) from None
                if exc.code == 429:
                    reset = exc.headers.get("x-rate-limit-reset") if exc.headers else None
                    raise RateLimited(
                        "HTTP 429：被限速，等窗口重置再来。",
                        reset_at=float(reset) if reset else None,
                        status=429,
                        payload=detail,
                    ) from None
                if exc.code >= 500 and attempt < attempts:
                    last_exc = ApiError(f"HTTP {exc.code}", status=exc.code, payload=detail)
                    self._sleep(1.5 * (attempt + 1))
                    continue
                raise ApiError(
                    f"HTTP {exc.code}：{detail[:300]}", status=exc.code, payload=detail
                ) from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_exc = NetworkError(f"网络失败：{exc}")
                if attempt < attempts:
                    self._sleep(1.5 * (attempt + 1))
                    continue
                raise last_exc from None
        raise last_exc or NetworkError("未知网络错误")

    @staticmethod
    def _parse(resp) -> Any:
        raw = resp.read()
        ctype = (resp.headers.get("content-type") or "") if resp.headers else ""
        text = raw.decode("utf-8", "replace")
        if "json" in ctype or text[:1] in "[{":
            if not text.strip():
                return {}
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        return text

    # —— 便捷方法 ——
    def get_json(self, url: str, **kw) -> Any:
        return self.request("GET", url, **kw)

    def post_form(self, url: str, data: dict[str, Any], **kw) -> Any:
        return self.request("POST", url, data=data, **kw)
