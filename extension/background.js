/* 后台 service worker：帮内容脚本做两件页面上做不到的事。
 *
 * 1. 读 cookie —— auth_token / SESSDATA 是 HttpOnly，页面的 document.cookie 读不到；
 *    扩展有 "cookies" 权限，可以读。顺便让「自动同步登录状态」继续可用。
 * 2. 删 B 站评论 —— 需要 SESSDATA + bili_jct（csrf），还得带 Referer，
 *    在后台 fetch 一次最省事，也不用给页面开额外的跨域口子。
 *
 * 这个 worker 只在用户点「删除」时发写请求；平时不发任何写请求。
 */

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
