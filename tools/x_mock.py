"""X（推特）回复流程的自测页：结构照抄 x.com 的 inline 回复框。

真实站点靠 graphql 和历史记录，没法脱机跑；这里只复刻**回复这一条链路**
需要的 DOM：
  · article[data-testid=tweet] + [data-testid=reply]（就是卡片下面那个气泡）
  · 点开后挂出 [data-testid=tweetTextarea_0] > [contenteditable]
  · [data-testid=tweetButtonInline]，**只有收到 paste/input 才可点**
第二篇推文的回复框是**一开始就开着的** —— 用来验证「不要再去点 reply」
（真站上再点一次会把已经开着的框收起来）。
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

<article data-testid="tweet" role="article" data-n="1">
  <div data-testid="User-Name">
    <div><a href="/someone"><b>someone</b></a></div>
    <div><a href="/someone">@someone</a> ·
      <a href="/someone/status/1900000000000000001"><time datetime="2026-12-03T10:00:00Z">2h</time></a></div>
  </div>
  <div data-testid="tweetText" lang="zh" dir="auto">跨性别女性不是女性这种话也有人信</div>
  <div>
    <span class="act" data-testid="reply" role="button">回复</span>
    <span class="act" data-testid="like" role="button">喜欢</span>
  </div>
</article>

<article data-testid="tweet" role="article" data-n="2">
  <div><b>another</b> <a href="/another/status/1900000000000000002">3h</a></div>
  <div data-testid="tweetText" lang="zh" dir="auto">第二条推文，回复框一开始就是开着的</div>
  <div>
    <span class="act" data-testid="reply" role="button">回复</span>
  </div>
</article>

<script>
  window.__sent = null;
  window.__sent2 = null;
  window.__replyClicks = 0;

  function mount(article, onSend) {
    if (article.querySelector('.box')) return article;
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
      btn.setAttribute('aria-disabled', (ed.textContent || '').trim().length > 0 ? 'false' : 'true');
    }
    ed.addEventListener('input', sync);
    ed.addEventListener('paste', function (e) {
      e.preventDefault();
      ed.textContent = (e.clipboardData || window.clipboardData).getData('text/plain');
      sync();
    });
    ed.addEventListener('keyup', sync);
    btn.addEventListener('click', function () {
      if (btn.getAttribute('aria-disabled') === 'true') return;
      onSend(ed.textContent);
      box.remove();
    });
    return article;
  }

  [].forEach.call(document.querySelectorAll('article[data-testid="tweet"]'), function (article) {
    var n = article.getAttribute('data-n');
    article.querySelector('[data-testid="reply"]').addEventListener('click', function () {
      window.__replyClicks += 1;
      mount(article, n === '1' ? function (t) { window.__sent = t; }
                               : function (t) { window.__sent2 = t; });
    });
  });

  // 第二篇：一开始就开着（模拟用户已经点开回复框）
  var second = document.querySelector('article[data-n="2"]');
  mount(second, function (t) { window.__sent2 = t; });
</script>
</body></html>
"""

# —— 串起来的对话：主帖 → 父推文 → 敌方回复 ——
# 用来验证「攻击时把上下文一起发给 AI」：父推文、主帖都要能收上来。
X_THREAD = r"""
<article data-testid="tweet" role="article" data-n="thread-1">
  <div data-testid="User-Name"><b>rootuser</b>
    <a href="/rootuser">@rootuser</a>
    <a href="/rootuser/status/1900000000000000010">2h</a></div>
  <div data-testid="tweetText" lang="zh" dir="auto">主帖：跨性别女性就是女性 这条没什么可争的</div>
  <div><span class="act" data-testid="reply" role="button">回复</span></div>
</article>

<article data-testid="tweet" role="article" data-n="thread-2">
  <div data-testid="User-Name"><b>parentuser</b>
    <a href="/parentuser">@parentuser</a>
    <a href="/parentuser/status/1900000000000000011">1h</a></div>
  <div>Replying to <a href="/rootuser">@rootuser</a></div>
  <div data-testid="tweetText" lang="zh" dir="auto">父推文：生理上改不了吧 别自欺欺人</div>
  <div><span class="act" data-testid="reply" role="button">回复</span></div>
</article>

<article data-testid="tweet" role="article" data-n="thread-3">
  <div data-testid="User-Name"><b>enemyuser</b>
    <a href="/enemyuser">@enemyuser</a>
    <a href="/enemyuser/status/1900000000000000012">30m</a></div>
  <div>Replying to <a href="/parentuser">@parentuser</a></div>
  <div data-testid="tweetText" lang="zh" dir="auto">敌方：你脑子坏了才这么想</div>
  <div><span class="act" data-testid="reply" role="button">回复</span></div>
</article>
"""

