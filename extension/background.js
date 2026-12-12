/* 后台 service worker：帮内容脚本做几件页面上做不到的事。
 *
 * 1. 读 cookie —— auth_token / SESSDATA 是 HttpOnly，页面的 document.cookie 读不到；
 *    扩展有 "cookies" 权限，可以读。顺便让「自动同步登录状态」继续可用。
 * 2. 删 / 回复 B 站评论 —— 需要 SESSDATA + bili_jct（csrf），还得带 Referer，
 *    在后台 fetch 一次最省事，也不用给页面开额外的跨域口子。
 * 3. 调大模型 —— 页面里直接 fetch 会被 CORS 挡掉（这些接口不返回 ACAO），
 *    后台带着 host_permissions 请求就没有跨域问题。
 *
 * 写请求只在用户点「删除 / 发送」时发；AI 判定只发一次只读的 chat 请求。
 */

const LLM_KEY = "maggot_llm";

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message) return undefined;

  // —— 读 cookie ——
  if (message.type === "maggot-cookies") {
    const url = message.url || "https://x.com/";
    chrome.cookies.getAll({ url }, (list) => {
      const jar = {};
      (list || []).forEach((cookie) => {
        if (cookie && cookie.name) jar[cookie.name] = cookie.value;
      });
      sendResponse({ jar });
    });
    return true; // 异步 sendResponse
  }

  // —— 删 B 站评论 ——
  if (message.type === "maggot-bili-delete") {
    deleteReply(message).then(sendResponse, (err) =>
      sendResponse({ ok: false, message: String((err && err.message) || err) })
    );
    return true;
  }

  // —— 回复 B 站评论 ——
  if (message.type === "maggot-bili-reply") {
    replyTo(message).then(sendResponse, (err) =>
      sendResponse({ ok: false, message: String((err && err.message) || err) })
    );
    return true;
  }

  // —— 大模型配置 ——
  if (message.type === "maggot-llm-config") {
    if (message.config) {
      chrome.storage.local.set({ [LLM_KEY]: message.config }, () => sendResponse({ ok: true }));
    } else {
      chrome.storage.local.get(LLM_KEY, (got) => sendResponse({ ok: true, config: got[LLM_KEY] || {} }));
    }
    return true;
  }

  // —— 大模型：攻击 / 判定 / 列模型 / 测试 ——
  if (message.type === "maggot-llm") {
    llmCall(message).then(sendResponse, (err) =>
      sendResponse({ ok: false, message: String((err && err.message) || err) })
    );
    return true;
  }

  return undefined;
});

async function biliCookies() {
  const list = await chrome.cookies.getAll({ domain: ".bilibili.com" });
  const jar = {};
  (list || []).forEach((c) => {
    if (c && c.name) jar[c.name] = c.value;
  });
  return jar;
}

async function deleteReply(message) {
  const rpid = String(message.rpid || "");
  const oid = String(message.oid || "");
  const type = String(message.type || "1");
  if (!/^\d+$/.test(rpid) || !/^\d+$/.test(oid)) {
    return { ok: false, message: "缺少评论 id / 稿件 id" };
  }
  const jar = await biliCookies();
  if (!jar.SESSDATA) return { ok: false, message: "没有 SESSDATA，先在软件里存 B 站 cookie" };
  if (!jar.bili_jct) return { ok: false, message: "没有 bili_jct（csrf），无法删除" };

  const body = new URLSearchParams({ oid, type, rpid, csrf: jar.bili_jct });
  const res = await fetch("https://api.bilibili.com/x/v2/reply/del", {
    method: "POST",
    credentials: "include",
    headers: {
      "content-type": "application/x-www-form-urlencoded",
      // B 站的写接口会校验来源
      referer: "https://www.bilibili.com/",
    },
    body: body.toString(),
  });
  let data = {};
  try {
    data = await res.json();
  } catch (e) {
    return { ok: false, message: `HTTP ${res.status}` };
  }
  if (data.code === 0) return { ok: true, message: "已删除" };
  // 常见错误码给个人话
  const map = {
    "-101": "没登录（cookie 过期了）",
    "-111": "csrf 校验失败（bili_jct 不对）",
    "-403": "没有权限删这条",
    "12002": "评论不存在或已删除",
  };
  return {
    ok: false,
    code: data.code,
    message: map[String(data.code)] || data.message || `失败（${data.code}）`,
  };
}

async function replyTo(message) {
  const rpid = String(message.rpid || "");
  const oid = String(message.oid || "");
  const text = String(message.text || "").trim();
  if (!/^\d+$/.test(rpid) || !/^\d+$/.test(oid)) {
    return { ok: false, message: "缺少评论 id / 稿件 id" };
  }
  if (!text) return { ok: false, message: "内容是空的" };
  const jar = await biliCookies();
  if (!jar.SESSDATA) return { ok: false, message: "没有 SESSDATA（先在浏览器登录 B 站）" };
  if (!jar.bili_jct) return { ok: false, message: "没有 bili_jct（csrf），发不出去" };

  const body = new URLSearchParams({
    oid,
    type: "1",
    root: rpid,
    parent: rpid,
    message: text,
    plat: "1",
    gaia_source: "main_web",
    csrf: jar.bili_jct,
  });
  const res = await fetch("https://api.bilibili.com/x/v2/reply/add", {
    method: "POST",
    credentials: "include",
    headers: {
      "content-type": "application/x-www-form-urlencoded",
      referer: "https://www.bilibili.com/",
    },
    body: body.toString(),
  });
  let data = {};
  try {
    data = await res.json();
  } catch (e) {
    return { ok: false, message: `HTTP ${res.status}` };
  }
  if (data.code === 0) return { ok: true, message: "已发送" };
  const map = {
    "-101": "没登录（cookie 过期了）",
    "-111": "csrf 校验失败（bili_jct 不对）",
    "-403": "被限制了，发不出去",
    "12002": "评论不存在或已删除",
  };
  return {
    ok: false,
    code: data.code,
    message: map[String(data.code)] || data.message || `失败（${data.code}）`,
  };
}

// ————————————————— 大模型 —————————————————
const ATTACK_PROMPT =
  "你是一位网友，指出它的错误，用简短刻薄的语言攻击回复他，不要让它看出来你是ai，" +
  "避免使用中文逗号，避免使用中文句号，语气更像人类：";

// 带上下文版：把整串对话给它，让它自己判断谁在讲理、该反驳什么
function buildContextPrompt(context, target) {
  return (
    "下面这条评论所在的完整对话（从上到下），最后一条就是你要回复的人。\n" +
    "先读懂：谁先开的口、双方在争什么、哪一方在讲理。然后站在讲理的一方，" +
    "只反驳最后那条里最站不住的一点，不要站到先挑衅、讲不通道理的那一边。\n" +
    "要求：只用一句话，简短刻薄，像真人随手打的；不要用中文逗号和句号；" +
    "不要暴露你是 AI；不要解释你在做什么，直接给回复内容。\n\n" +
    "【对话上下文】\n" +
    context +
    "\n\n【你要回复的那条】\n" +
    target
  );
}

const CLASSIFY_PROMPT = `你是一个中文网络评论审核助手。判断下面这条评论属于哪些类别（可多选，没有就空数组）：
- 顺蛆：反跨性别、对跨性别者的辱骂/去人化
- 劳保：保守派立场、terf / gender critical 那套论调（没有人身攻击）
- 自恨跨：自恨跨 / truscum / transmed 一类内部贬低
- 仇恨：泛化的辱骂、威胁、诅咒
- 粉蛆：极端民族主义话术、反华扣帽
危险度 0~10：0 完全正常，2 以上可疑，6 以上该处理。
只输出 JSON，不要解释、不要代码块：
{"labels":["顺蛆"],"score":5.0,"reason":"一句话说明"}

评论：`;

function normalizeBase(base) {
  let url = String(base || "").trim().replace(/\/+$/, "");
  if (/^https?:\/\/api\.deepseek\.com$/.test(url)) url += "/v1";
  return url;
}

async function llmConfig() {
  return new Promise((resolve) => {
    chrome.storage.local.get(LLM_KEY, (got) => resolve(got[LLM_KEY] || {}));
  });
}

async function llmCall(message) {
  const cfg = await llmConfig();
  const action = String(message.action || "attack");
  const base = normalizeBase(message.base || cfg.base_url || cfg.base);
  const key = String(message.api_key || cfg.api_key || cfg.key || "");
  const model = String(message.model || cfg.model || "");
  if (!base) return { ok: false, message: "还没填接口地址（面板 ⚙ 里配置）" };
  if (!key) return { ok: false, message: "还没填 API Key" };

  if (action === "models") {
    const res = await fetch(`${base}/models`, {
      headers: { authorization: `Bearer ${key}`, accept: "application/json" },
    });
    const data = await safeJson(res);
    if (!data) return { ok: false, message: `HTTP ${res.status}（地址可能不对）` };
    const rows = Array.isArray(data.data) ? data.data : Array.isArray(data.models) ? data.models : [];
    const ids = rows
      .map((r) => (typeof r === "string" ? r : r && (r.id || r.name || r.model)))
      .filter(Boolean);
    return { ok: true, models: Array.from(new Set(ids)).sort(), message: `取到 ${ids.length} 个模型` };
  }

  if (!model) return { ok: false, message: "还没填模型名" };

  const context = String(message.context || "").trim().slice(0, 4000);
  const target = String(message.text || "").slice(0, 800);
  const prompt =
    action === "classify"
      ? CLASSIFY_PROMPT + target
      : context
        ? buildContextPrompt(context, target)
        : ATTACK_PROMPT + target;

  let budget = action === "classify" ? 600 : 900;
  let last = null;
  // 推理模型会把额度花在 reasoning_content 上，正文是空的 → 自动加额度重试
  for (let i = 0; i < 3; i += 1) {
    const res = await fetch(`${base}/chat/completions`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        authorization: `Bearer ${key}`,
      },
      body: JSON.stringify({
        model,
        messages: [
          { role: "system", content: action === "classify" ? "你只输出 JSON。" : "只回一条简短中文回复，避免使用中文句号，语气像真人随手打的。" },
          { role: "user", content: prompt },
        ],
        temperature: action === "classify" ? 0.1 : 0.9,
        max_tokens: budget,
        stream: false,
      }),
    });
    const data = await safeJson(res);
    if (!data) return { ok: false, message: `HTTP ${res.status}（地址或 Key 可能不对）` };
    if (data.error) return { ok: false, message: `接口报错：${data.error.message || data.error}` };
    const choice = (data.choices || [])[0] || {};
    const msg = choice.message || {};
    const content = String(msg.content || "").trim();
    last = { content, finish: choice.finish_reason, reasoning: String(msg.reasoning_content || "") };
    if (content) break;
    if (choice.finish_reason === "length") {
      budget = Math.min(budget * 3, 4096);
      continue;
    }
    break;
  }
  if (!last || !last.content) {
    if (last && last.reasoning) {
      return {
        ok: false,
        message: `模型只输出了思考、没给正文（额度用完）。把面板里的「max_tokens」调大或换个非推理模型`,
      };
    }
    return { ok: false, message: "模型没返回内容" };
  }
  if (action === "classify") {
    return { ok: true, ...parseJson(last.content) };
  }
  return { ok: true, text: last.content };
}

async function safeJson(res) {
  try {
    return await res.json();
  } catch (e) {
    return null;
  }
}

function parseJson(text) {
  let raw = String(text || "").trim();
  raw = raw.replace(/^```[a-zA-Z]*\s*/, "").replace(/\s*```$/, "");
  let obj = null;
  try {
    obj = JSON.parse(raw);
  } catch (e) {
    const a = raw.indexOf("{");
    const b = raw.lastIndexOf("}");
    if (a >= 0 && b > a) {
      try {
        obj = JSON.parse(raw.slice(a, b + 1));
      } catch (e2) {
        obj = null;
      }
    }
  }
  if (!obj || typeof obj !== "object") return { labels: [], score: 0, reason: "模型没给出 JSON" };
  const allowed = ["顺蛆", "劳保", "自恨跨", "仇恨", "粉蛆"];
  const labels = Array.isArray(obj.labels) ? obj.labels.map(String).filter((x) => allowed.includes(x)) : [];
  const score = Math.max(0, Math.min(10, Number(obj.score) || 0));
  return { labels: Array.from(new Set(labels)), score: Math.round(score * 10) / 10, reason: String(obj.reason || "") };
}
