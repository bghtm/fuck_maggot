"""X（推特）回复流程的自测页：结构照抄 x.com 的 inline 回复框。

真实站点靠 graphql 和历史记录，没法脱机跑；这里只复刻**回复这一条链路**
需要的 DOM：article + tweetText + reply 按钮 + 点开后挂出来的
tweetTextarea_0 / tweetButtonInline（只有收到 input/paste 才变可点）。
"""

X_MOCK = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Home / X</title>
<style>
  body{background:#000;color:#e7e9ea;font:15px/1.5 system-ui,sans-serif;margin:0;padding:20px}
  article{border:1px solid #2f3336;border-radius:12px;padding:12px;margin:0 0 16px;max-width:620px}
  [data-testid="tweetText"]{margin:6px 0}
  .act{color:#71767b;font-size:13px;margin-right:14px;cursor:pointer}
  .box{margin-top:8px;border:1px solid #2f3336;border-radius:10px;padding:8px}
  .ed{min-height:48px;outline:none;background:#0a0a0a;border:1px solid #333;border-radius:6px;padding:6px}
  .send{display:inline-block;margin-top:6px;padding:4px 14px;border-radius:999px;background:#1d9bf0;color:#fff;cursor:pointer}
  .send[aria-disabled="true"]{opacity:.5;cursor:not-allowed}
</style></head><body>
<article data-testid="tweet" role="article">
  <div><b>someone</b> <a href="/someone/status/1900000000000000001">2h</a></div>
  <div data-testid="tweetText" lang="zh" dir="auto">跨性别女性不是女性这种话也有人信</div>
  <div>
    <span class="act" data-testid="reply" role="button">回复</span>
    <span class="act" data-testid="like" role="button">喜欢</span>
  </div>
</article>

<script>
  window.__sent = null;
  var article = document.querySelector('article[data-testid="tweet"]');
  article.querySelector('[data-testid="reply"]').addEventListener('click', function () {
    if (article.querySelector('.box')) return;   // 已经打开了
    var box = document.createElement('div');
    box.className = 'box';
    box.innerHTML =
      '<div data-testid="tweetTextarea_0">' +
      '  <div class="ed" role="textbox" contenteditable="true" data-contents="true"></div>' +
      '</div>' +
      '<div class="send" data-testid="tweetButtonInline" role="button" aria-disabled="true">回复</div>';
    article.appendChild(box);
    var ed = box.querySelector('.ed');
    var btn = box.querySelector('[data-testid="tweetButtonInline"]');
    function sync() {
      var has = (ed.textContent || '').trim().length > 0;
      btn.setAttribute('aria-disabled', has ? 'false' : 'true');
    }
    ed.addEventListener('input', sync);
    ed.addEventListener('paste', function (e) {
      e.preventDefault();
      var text = (e.clipboardData || window.clipboardData).getData('text/plain');
      ed.textContent = text;
      sync();
    });
    btn.addEventListener('click', function () {
      if (btn.getAttribute('aria-disabled') === 'true') return;
      window.__sent = ed.textContent;
      box.remove();
    });
    ed.focus();
  });
</script>
</body></html>
"""
