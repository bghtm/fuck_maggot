/* 主世界脚本（manifest 里 world: "MAIN"）。
 *
 * 为什么需要它：扩展的 content.js 跑在**隔离世界**，和页面共享 DOM，但不共享
 * JS 属性。B 站评论区是 Lit 组件，rpid / 昵称 / 头像都挂在 `element.__data`
 * 这个 expando 属性上 —— 隔离世界读到的永远是 undefined。
 * （我一开始用 CDP 直接往页面注入测，注入是主世界，所以一直「能读到」，
 *   真机上就全变成「拿不到 rpid」。）
 *
 * 这个脚本跑在主世界，把 __data 里需要的东西抄成 data-* 属性，属性两边都看得见。
 */
(function () {
  if (window.__maggotMain) return;
  window.__maggotMain = true;

  const TAGS = "bili-comment-renderer, bili-comment-reply-renderer";

  function stamp(el) {
    try {
      const d = el.__data;
      if (!d) return;
      const rpid = d.rpid_str || d.rpid;
      if (!rpid) return;
      // 已经抄过就跳过（MutationObserver 会抖动得很频繁）
      if (el.getAttribute("data-maggot-rpid") === String(rpid)) return;
      el.setAttribute("data-maggot-rpid", String(rpid));
      const oid = d.oid_str || d.oid;
      if (oid) el.setAttribute("data-maggot-oid", String(oid));
      if (d.type) el.setAttribute("data-maggot-type", String(d.type));
      const m = d.member || {};
      if (m.mid) el.setAttribute("data-maggot-mid", String(m.mid));
      if (m.uname) el.setAttribute("data-maggot-uname", String(m.uname));
      if (m.avatar) el.setAttribute("data-maggot-avatar", String(m.avatar));
      // 楼中楼的根 / 直接父级 —— 生成回复时要靠它们把上下文串起来
      const root = d.root_str || d.root;
      const parent = d.parent_str || d.parent;
      if (root) el.setAttribute("data-maggot-root", String(root));
      if (parent) el.setAttribute("data-maggot-parent", String(parent));
    } catch (e) {
      /* 组件内部字段名变了也不能影响页面 */
    }
  }

  function scan(root, depth) {
    if (!root || depth > 8) return;
    try {
      const found = root.querySelectorAll(TAGS);
      for (let i = 0; i < found.length; i++) stamp(found[i]);
    } catch (e) {
      return;
    }
    let all;
    try {
      all = root.querySelectorAll("*");
    } catch (e) {
      return;
    }
    for (let i = 0; i < all.length; i++) {
      const sr = all[i].shadowRoot;
      if (sr) scan(sr, depth + 1);
    }
  }

  function run() {
    try {
      if (document.body) scan(document.body, 0);
    } catch (e) {
      /* 页面刚起，忽略 */
    }
  }

  let pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    setTimeout(() => {
      pending = false;
      run();
    }, 120);
  }

  try {
    new MutationObserver(schedule).observe(document.documentElement || document, {
      childList: true,
      subtree: true,
    });
  } catch (e) {
    /* documentElement 还没出来就靠下面的定时器 */
  }
  document.addEventListener("DOMContentLoaded", run);
  setInterval(run, 1200);
})();
