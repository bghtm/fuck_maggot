/* 工具栏弹窗：状态 + 开关 + 大模型配置。
 * 页面里不再有悬浮面板 —— 需要什么点扩展图标看这里。
 * 读页面状态走 content script 的消息（maggot-ui-state / maggot-ui-cmd），
 * 大模型配置存在 background 的 chrome.storage.local（和页面无关）。
 */

const $ = (id) => document.getElementById(id);
let tabId = null;
let state = null;

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}

function setMsg(text, isErr) {
  const el = $("msg");
  el.textContent = text || "";
  el.className = "msg" + (isErr ? " err" : "");
}

async function activeTab() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs && tabs[0] ? tabs[0] : null;
}

function supported(url) {
  return /^https:\/\/(x\.com|twitter\.com|www\.bilibili\.com|bilibili\.com)\//.test(url || "");
}

async function send(cmd, payload) {
  if (tabId == null) throw new Error("当前标签不支持");
  const res = await chrome.tabs.sendMessage(tabId, {
    type: "maggot-ui-cmd",
    cmd,
    payload,
  });
  return res || { ok: true };
}

async function pullState() {
  if (tabId == null) return null;
  try {
    const res = await chrome.tabs.sendMessage(tabId, { type: "maggot-ui-state" });
    return res && res.state ? res.state : null;
  } catch (e) {
    return null;
  }
}

async function refresh() {
  const tab = await activeTab();
  const url = tab ? tab.url || "" : "";
  if (!tab || !supported(url)) {
    $("status").innerHTML =
      '<span class="dot-warn">●</span> 当前页面不是推特 / B 站，切到对应页面再打开。';
    tabId = null;
    return;
  }
  tabId = tab.id;
  const s = await pullState();
  state = s;
  if (!s) {
    $("status").innerHTML =
      '<span class="dot-err">✕</span> 这个页面还没加载扩展（刷新一下页面）';
    return;
  }
  renderStatus(s);
  renderControls(s);
  if (s.notice) setMsg(s.notice);
}

function renderStatus(s) {
  let dot = '<span class="dot-warn">…</span>';
  let conn = "探测端口";
  if (s.error) {
    dot = '<span class="dot-err">✕</span>';
    conn = "未连接";
  } else if (s.authOk === false) {
    dot = '<span class="dot-warn">●</span>';
    conn = "连上了，口令不对";
  } else if (s.connected) {
    dot = '<span class="dot-ok">●</span>';
    conn = "已连接";
  }
  const shield = s.shieldOn
    ? `<br>🛡 防网暴 · ${s.shieldMode === "local" ? "本地" : s.shieldMode === "ai" ? "AI" : "双模式"}` +
      ` · 遮住 <b>${s.shield.hidden}</b> · 放开 <b>${s.shield.safe}</b>` +
      (s.shield.active ? ` · 打分中 ${s.shield.active}` : "")
    : "";
  $("status").innerHTML =
    `${dot} ${conn} <span style="opacity:.5">:${esc(s.port)}</span>` +
    `<br>${esc(s.platform === "bilibili" ? "B站" : "推特")} · 采到 <b>${s.seen}</b> · 送走 <b>${s.uploaded}</b>` +
    (s.pending ? ` · 待送 <b style="color:#ffc466">${s.pending}</b>` : "") +
    shield +
    (s.error ? `<br><span class="dot-err">${esc(s.error)}</span>` : "");
}

function renderControls(s) {
  $("ver").textContent = "v" + (s.version || "");
  $("auto").checked = !!s.auto;
  $("shield").checked = !!s.shieldOn;
  $("shieldMode").value = s.shieldMode || "local";
  $("port").value = s.port || "";
}

// —— 页面侧命令 ——
$("refresh").addEventListener("click", () => {
  refresh().catch((e) => setMsg(String(e), true));
});
$("scanSend").addEventListener("click", async () => {
  setMsg("扫描并发送中…");
  const r = await send("scanSend").catch((e) => ({ ok: false, message: String(e) }));
  setMsg(r.message || (r.ok ? "已发送" : "失败"), !r.ok);
  await refresh();
});
$("flush").addEventListener("click", async () => {
  setMsg("发送中…");
  const r = await send("flush").catch((e) => ({ ok: false, message: String(e) }));
  setMsg(r.message || (r.ok ? "已发送" : "失败"), !r.ok);
  await refresh();
});
$("pushLogin").addEventListener("click", async () => {
  const r = await send("pushLogin").catch((e) => ({ ok: false, message: String(e) }));
  setMsg(r.message || (r.ok ? "已同步登录状态" : "失败"), !r.ok);
  await refresh();
});
$("auto").addEventListener("change", async () => {
  await send("setAuto", $("auto").checked).catch(() => {});
  await refresh();
});
$("shield").addEventListener("change", async () => {
  await send("setShield", $("shield").checked).catch(() => {});
  await refresh();
});
$("shieldMode").addEventListener("change", async () => {
  await send("setShieldMode", $("shieldMode").value).catch(() => {});
  await refresh();
});
$("savePort").addEventListener("click", async () => {
  const r = await send("setPortToken", { port: $("port").value, token: $("token").value }).catch(
    (e) => ({ ok: false, message: String(e) })
  );
  setMsg(r.ok ? "端口 / 口令已保存" : r.message || "失败", !r.ok);
  await refresh();
});
$("copyAll").addEventListener("click", async () => {
  const res = await send("items").catch((e) => ({ ok: false, message: String(e) }));
  if (!res || !res.ok) {
    setMsg((res && res.message) || "复制失败", true);
    return;
  }
  const text = JSON.stringify(
    { source: "extension", count: (res.items || []).length, items: res.items || [] },
    null,
    2
  );
  try {
    await navigator.clipboard.writeText(text);
    setMsg(`已复制 ${(res.items || []).length} 条`);
  } catch (e) {
    setMsg("复制失败", true);
  }
});
$("clearCache").addEventListener("click", async () => {
  const r = await send("clearCache").catch((e) => ({ ok: false, message: String(e) }));
  setMsg(r.ok ? "已清空本地缓存" : r.message || "失败", !r.ok);
  await refresh();
});

// —— 大模型（存在 background 的 chrome.storage.local）——
async function llmConfig(action, extra) {
  return chrome.runtime.sendMessage(Object.assign({ type: "maggot-llm-config", action }, extra || {}));
}

function renderLlm(cfg) {
  const c = cfg || {};
  $("llmBase").value = c.base_url || "";
  $("llmKey").value = c.api_key || "";
  $("llmModel").value = c.model || "";
  $("llmEnabled").checked = !!c.enabled;
  $("llmAuto").checked = !!c.auto_ai;
  const ready = !!(c.enabled && c.api_key && c.model && c.base_url);
  $("llmState").textContent = ready ? "已就绪" : "未配置";
  $("llmHint").textContent = ready
    ? "AI 判定 / 攻击会用这个模型。"
    : "填好接口地址、Key、模型名，勾上「启用」再保存。";
}

async function loadLlm() {
  try {
    const res = await llmConfig("get");
    renderLlm(res && res.config);
  } catch (e) {
    $("llmState").textContent = "读取失败";
  }
}

$("saveLlm").addEventListener("click", async () => {
  const cfg = {
    enabled: $("llmEnabled").checked,
    base_url: $("llmBase").value.trim().replace(/\/+$/, ""),
    api_key: $("llmKey").value.trim(),
    model: $("llmModel").value.trim(),
    auto_ai: $("llmAuto").checked,
    auto_ai_limit: 15,
  };
  await chrome.runtime.sendMessage({ type: "maggot-llm-config", config: cfg });
  renderLlm(cfg);
  setMsg("大模型配置已保存");
  if (tabId != null) {
    chrome.tabs.sendMessage(tabId, { type: "maggot-ui-cmd", cmd: "llmChanged" }).catch(() => {});
  }
});

$("getModels").addEventListener("click", async () => {
  $("getModels").textContent = "…";
  const res = await chrome.runtime.sendMessage({
    type: "maggot-llm",
    action: "models",
    base: $("llmBase").value.trim(),
    api_key: $("llmKey").value.trim() || undefined,
  });
  $("getModels").textContent = "获取模型";
  if (!res || !res.ok) {
    setMsg("取模型失败：" + ((res && res.message) || "未知"), true);
    return;
  }
  const list = $("llmModels");
  list.innerHTML = "";
  (res.models || []).forEach((m) => {
    const o = document.createElement("option");
    o.value = m;
    list.appendChild(o);
  });
  if (!$("llmModel").value && res.models && res.models.length) $("llmModel").value = res.models[0];
  setMsg(`取到 ${res.models.length} 个模型，下拉里选`);
});

loadLlm();
refresh().catch(() => {});
