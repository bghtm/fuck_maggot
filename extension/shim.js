
// 扩展环境没有 GM_*，这里补最小实现，让脚本原样跑
(function () {
  const PREFIX = 'maggot_gm_';
  window.GM_getValue = function (key, fallback) {
    try {
      const raw = localStorage.getItem(PREFIX + key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch (e) {
      return fallback;
    }
  };
  window.GM_setValue = function (key, value) {
    try {
      localStorage.setItem(PREFIX + key, JSON.stringify(value));
    } catch (e) {
      /* 隐私模式写不了就算了 */
    }
  };
  window.GM_setClipboard = function (text) {
    try {
      navigator.clipboard.writeText(text);
    } catch (e) {
      /* ignore */
    }
  };
  console.log('[fuck_maggot] 扩展环境，GM 垫片已就位');
})();
