"""大模型（OpenAI 兼容接口）——判定评论是否违规、以及生成「回复」。

只依赖标准库：`POST {base_url}/chat/completions`，key 从 `secrets/llm.json`
（界面上填的）或 config.toml 的 `[llm]` 读。

两类用途：
1. classify()：判断一条评论属于哪几类（粉蛆 / 顺蛆 / 劳保 / 自恨跨 / 仇恨）并给分。
2. attack()：按固定提示词，以「网友」身份写一句刻薄回复。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

UA = "fuck-maggot/2.2 (+local)"

# 和 Python 规则引擎的标签一致
LABELS = ("顺蛆", "劳保", "自恨跨", "仇恨", "粉蛆")

CLASSIFY_PROMPT = """你是一个中文网络评论审核助手。判断下面这条评论是否属于以下类别（可多选，没有就给空数组）：

- 顺蛆：反跨性别、对跨性别者的辱骂/去人化（如「跨畜」「人妖」「你永远是男的」「变不成女人」）
- 劳保：保守派立场、terf / gender critical 那套论调（但没有人身攻击）
- 自恨跨：自恨跨 / truscum / transmed 一类内部贬低
- 仇恨：泛化的辱骂、威胁、诅咒（不属于上面几类）
- 粉蛆：极端民族主义话术、反华扣帽（如「汉奸」「殖人」「不叛国就行」）

还要给一个 0~10 的危险度分数：0 = 完全正常，2 分以上算可疑，6 分以上算该处理。

只输出一个 JSON 对象，不要任何解释、不要 markdown 代码块：
{"labels": ["顺蛆"], "score": 5.0, "reason": "一句话说明命中点"}

评论：
"""

ATTACK_PROMPT = (
    "你是一位网友，指出它的错误，用简短刻薄的语言攻击回复他，"
    "不要让它看出来你是ai，避免使用中文逗号，避免使用中文句号，"
    "语气更像人类：{text}"
)


class LlmError(RuntimeError):
    pass


def _endpoint(base_url: str) -> str:
    url = (base_url or "").rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def normalize_base(base: str) -> str:
    """常见手误：DeepSeek 只填到域名。官方两种都接受，统一补成 /v1。"""
    url = (base or "").strip().rstrip("/")
    if url and re.fullmatch(r"https?://[^/]+", url) and "api.deepseek.com" in url:
        return url + "/v1"
    return url


def _get_json(url: str, api_key: str, timeout: float = 20.0) -> dict:
    """GET 一个 JSON 接口，错误一律翻译成人话。"""
    req = urllib.request.Request(
        url,
        headers={"authorization": f"Bearer {api_key}", "user-agent": UA, "accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")[:200]
        hint = ""
        if exc.code in (401, 403):
            hint = "（API Key 不对或没权限）"
        elif exc.code == 404:
            hint = "（接口地址不对：通常要填到 /v1 为止）"
        raise LlmError(f"HTTP {exc.code}{hint}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise LlmError(f"连不上：{exc}") from exc
    if not (body or "").strip():
        raise LlmError(f"接口返回空内容（HTTP {status}）")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        head = re.sub(r"\s+", " ", body)[:120]
        raise LlmError(f"返回的不是 JSON（HTTP {status}）：{head}") from None
    return data if isinstance(data, dict) else {}


def list_models(cfg, base_url: str = "", api_key: str = "") -> list[str]:
    """GET {base}/models —— 让界面把模型名做成下拉，别让人手打错。"""
    llm = cfg.llm
    base = normalize_base(base_url or llm.base_url)
    key = (api_key or llm.api_key or "").strip()
    if not base:
        raise LlmError("先填接口地址")
    if not key:
        raise LlmError("先填 API Key（拉模型列表要鉴权）")
    data = _get_json(base + "/models", key, timeout=min(20.0, llm.timeout))
    rows = data.get("data")
    if not isinstance(rows, list):
        rows = data.get("models") if isinstance(data.get("models"), list) else []
    ids: list[str] = []
    for row in rows:
        if isinstance(row, dict):
            mid = row.get("id") or row.get("name") or row.get("model")
            if mid:
                ids.append(str(mid))
        elif isinstance(row, str):
            ids.append(row)
    ids = sorted({x for x in ids if x})
    if not ids:
        raise LlmError("接口没返回任何模型（有些服务不支持 /models，可以直接手填模型名）")
    return ids


def chat(cfg, messages: list[dict], *, temperature: float | None = None,
         max_tokens: int | None = None) -> str:
    """发一次 chat，返回正文。

    ★ 推理模型（deepseek-flash / v4-pro 这些）会把 max_tokens 先花在
    `reasoning_content` 上：额度不够时 finish_reason=length、content 是空的。
    表现就是「点了攻击，模型什么都没返回」。所以这里遇到空正文就自动
    加大额度重试，最多三次；还不行才报错说明原因。
    """
    budget = max_tokens or cfg.llm.max_tokens or 500
    last_finish = ""
    last_reasoning = ""
    for attempt in range(3):
        body, finish, reasoning = _chat_once(cfg, messages, temperature, budget)
        if body.strip():
            return body
        last_finish, last_reasoning = finish, reasoning
        if finish == "length" and attempt < 2:
            budget = min(max(budget * 3, 900), 4096)
            continue
        break
    if last_reasoning and not body.strip():
        raise LlmError(
            "模型把额度全用在「思考」上了，正文是空的"
            f"（finish={last_finish or '?'}，思考 {len(last_reasoning)} 字）。"
            "换个非推理模型，或在设置里把 max_tokens 调大"
        )
    raise LlmError(f"模型没返回正文（finish={last_finish or '?'}），换个模型或用「测试连接」看看")


def _chat_once(cfg, messages: list[dict], temperature, budget: int) -> tuple[str, str, str]:
    """返回 (正文, finish_reason, 思考内容)。"""
    llm = cfg.llm
    if not llm.ready:
        raise LlmError("大模型没配置好：设置里打开开关，填接口地址 / API Key / 模型名")
    payload = {
        "model": llm.model,
        "messages": messages,
        "temperature": llm.temperature if temperature is None else temperature,
        "max_tokens": budget,
        "stream": False,
    }
    req = urllib.request.Request(
        _endpoint(llm.base_url),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "content-type": "application/json",
            "authorization": f"Bearer {llm.api_key}",
            "user-agent": UA,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=llm.timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        # 先把服务端自己的错误话说出来 —— 中转站常见的是
        # "upstream service error"，那跟地址无关，是模型在那边不可用
        upstream_msg = ""
        try:
            info = json.loads(body)
            err = info.get("error")
            upstream_msg = str(
                (err.get("message") if isinstance(err, dict) else err)
                or info.get("message")
                or ""
            )
        except (json.JSONDecodeError, TypeError, AttributeError):
            upstream_msg = ""
        looks_html = "<html" in body[:120].lower() or "<!doctype" in body[:120].lower()
        hint = ""
        if upstream_msg and re.search(
            r"upstream|model|模型|unavailable|not\s*found|no\s*such", upstream_msg, re.I
        ):
            hint = "（这个模型在当前服务上不可用，换个模型试试）"
        elif exc.code in (401, 403):
            hint = "（API Key 不对或没权限）"
        elif exc.code in (404, 405):
            hint = "（接口地址不对：通常要填到 /v1 为止，比如 https://api.deepseek.com/v1）"
        elif exc.code == 429:
            hint = "（限流或余额不足）"
        elif looks_html:
            hint = "（返回的是网页，不是接口：地址多半不对）"
        snippet = upstream_msg[:160] or ("" if looks_html else body[:160])
        raise LlmError(f"HTTP {exc.code}{hint} {snippet}".strip()) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise LlmError(f"连不上大模型：{exc}") from exc

    # ★ 不能直接 json.loads：地址填错时很多服务回的是 HTML 错误页/空 body，
    #   json.loads 会抛 JSONDecodeError，界面上就变成「内部错误：Expecting value…」。
    if not (body or "").strip():
        raise LlmError(f"接口返回空内容（HTTP {status}）：检查接口地址是不是填到了 /v1")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        head = re.sub(r"\s+", " ", body)[:160]
        raise LlmError(
            f"接口返回的不是 JSON（HTTP {status}）：{head} —— "
            "多半是地址不对，填到 /v1 为止，例如 https://api.deepseek.com/v1"
        ) from None
    if not isinstance(data, dict):
        raise LlmError(f"接口返回格式看不懂：{str(data)[:160]}")
    if data.get("error"):
        err = data["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise LlmError(f"接口报错：{msg}")
    try:
        choice = data["choices"][0]
        message = choice.get("message") or {}
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError(f"返回格式看不懂：{json.dumps(data, ensure_ascii=False)[:200]}") from exc
    return (
        str(message.get("content") or ""),
        str(choice.get("finish_reason") or ""),
        str(message.get("reasoning_content") or ""),
    )


def _parse_json(text: str) -> dict:
    """模型有时候会套一层 ```json 或者多说两句 —— 尽量把 JSON 抠出来。"""
    raw = (text or "").strip()
    raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        got = json.loads(raw)
        if isinstance(got, dict):
            return got
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            got = json.loads(raw[start : end + 1])
            if isinstance(got, dict):
                return got
        except json.JSONDecodeError:
            pass
    return {}


def classify(cfg, text: str) -> dict:
    """返回 {labels: [...], score: float, reason: str}；标签只保留已知那几类。"""
    text = (text or "").strip()
    if not text:
        return {"labels": [], "score": 0.0, "reason": "空文本"}
    reply = chat(
        cfg,
        [
            {"role": "system", "content": "你只输出 JSON，不输出别的内容。"},
            {"role": "user", "content": CLASSIFY_PROMPT + text[:1500]},
        ],
        temperature=0.1,
        max_tokens=300,
    )
    data = _parse_json(reply)
    labels = data.get("labels")
    if not isinstance(labels, list):
        labels = []
    clean = []
    for item in labels:
        name = str(item).strip()
        if name in LABELS and name not in clean:
            clean.append(name)
    try:
        score = float(data.get("score", 0))
    except (TypeError, ValueError):
        score = 0.0
    score = max(0.0, min(10.0, score))
    reason = str(data.get("reason") or "").strip()[:200]
    return {"labels": clean, "score": round(score, 1), "reason": reason}


def attack(cfg, text: str) -> str:
    """按固定提示词生成一句回复（攻击按钮）。"""
    text = (text or "").strip()
    if not text:
        raise LlmError("没有可攻击的内容")
    return chat(
        cfg,
        [
            {"role": "system", "content": "你只用一条简短的中文回复，不要加引号或解释。避免使用中文逗号，语气要像真人随手打的。"},
            {"role": "user", "content": ATTACK_PROMPT.format(text=text[:800])},
        ],
        temperature=0.9,
        max_tokens=200,
    ).strip()


def test_connection(cfg) -> dict:
    """点「测试连接」用：真的发一次最小的 chat 请求。"""
    try:
        reply = chat(
            cfg,
            [{"role": "user", "content": "只回复两个字：在线"}],
            temperature=0,
            max_tokens=16,
        )
    except LlmError as exc:
        return {"ok": False, "message": str(exc)}
    return {"ok": True, "message": f"连接正常，模型回复：{reply.strip()[:40]}"}


# —— 配置读写（界面上填的存 secrets/llm.json）——
def config_path(root: Path) -> Path:
    return Path(root) / "secrets" / "llm.json"


def load_saved(root: Path) -> dict:
    path = config_path(root)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def save_config(root: Path, values: dict) -> Path:
    path = config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load_saved(root)
    data.update({k: v for k, v in values.items() if v is not None})
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path
