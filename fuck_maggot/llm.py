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
    "不要让它看出来你是ai：{text}"
)


class LlmError(RuntimeError):
    pass


def _endpoint(base_url: str) -> str:
    url = (base_url or "").rstrip("/")
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def chat(cfg, messages: list[dict], *, temperature: float | None = None,
         max_tokens: int | None = None) -> str:
    llm = cfg.llm
    if not llm.ready:
        raise LlmError("大模型没配置好：设置里打开开关，填接口地址 / API Key / 模型名")
    payload = {
        "model": llm.model,
        "messages": messages,
        "temperature": llm.temperature if temperature is None else temperature,
        "max_tokens": llm.max_tokens if max_tokens is None else max_tokens,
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
        hint = ""
        if exc.code in (401, 403):
            hint = "（API Key 不对或没权限）"
        elif exc.code == 404:
            hint = "（接口地址不对：通常要填到 /v1 为止，比如 https://api.deepseek.com/v1）"
        elif exc.code == 405:
            hint = "（接口地址不对：这不是 chat 接口，通常要填到 /v1 为止）"
        elif exc.code == 429:
            hint = "（限流或余额不足）"
        looks_html = "<html" in body[:120].lower() or "<!doctype" in body[:120].lower()
        if looks_html and not hint:
            hint = "（返回的是网页，不是接口：地址多半不对）"
        snippet = "" if looks_html else body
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
        return str(data["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError(f"返回格式看不懂：{json.dumps(data, ensure_ascii=False)[:200]}") from exc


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
            {"role": "system", "content": "你只用一条简短的中文回复，不要加引号或解释。"},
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
