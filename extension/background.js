/* 后台 service worker：只干一件事 —— 帮内容脚本读 x.com 的 cookie。
 *
 * 为什么需要它：auth_token 是 HttpOnly，页面的 document.cookie 读不到；
 * 扩展有 "cookies" 权限，可以读。顺便让「自动同步登录状态」继续可用。
 */

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || message.type !== "maggot-cookies") return undefined;
  const url = message.url || "https://x.com/";
  chrome.cookies.getAll({ url }, (list) => {
    const jar = {};
    (list || []).forEach((cookie) => {
      if (cookie && cookie.name) jar[cookie.name] = cookie.value;
    });
    sendResponse({ jar });
  });
  return true; // 异步 sendResponse
});
