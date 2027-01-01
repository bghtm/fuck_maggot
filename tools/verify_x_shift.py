"""验证：胶囊出现后卡片高度不变（不占文档流），且始终跟住 @handle / 时间。"""
import http.server
import json
import pathlib
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import cdp  # noqa: E402
from x_mock import X_MOCK  # noqa: E402

# 详情页主楼：<time> 不在 User-Name 头部，而是和「查看」数挤在正文下面一行。
# 胶囊不能跟这个时间绑（会压住查看数），要回退到 @handle。
DETAIL_CARD = """
<article data-testid="tweet" role="article" data-n="detail">
  <div data-testid="User-Name">
    <div><a href="/detailuser"><b>detailuser</b></a></div>
    <div><a href="/detailuser">@detailuser</a></div>
  </div>
  <div data-testid="tweetText" lang="zh" dir="auto">详情页帖子：时间在正文下面，和查看数在同一行</div>
  <div class="meta">
    <a href="/detailuser/status/1900000000000000003/history">上次编辑 <time datetime="2026-12-21T14:53:38Z">下午10:53 · 2026年12月21日</time></a> ·
    <a href="/detailuser/status/1900000000000000003/analytics">2.1万 查看</a>
  </div>
  <div><span class="act" data-testid="reply" role="button">回复</span></div>
</article>
"""

# 详情弹层/晚加载：一开始只有正文和时间，User-Name 过一会儿才挂出来。
# 胶囊先锚 <time>，头部补齐后必须自己改挂到 @handle。
LATE_CARD = """
<article data-testid="tweet" role="article" data-n="late">
  <div data-testid="tweetText" lang="zh" dir="auto">详情弹层先出正文，头像和 User-Name 后到</div>
  <div class="meta">
    <a href="/lateuser/status/1900000000000000004"><time datetime="2026-12-22T21:38:00Z">下午9:38 · 2026年12月22日</time></a> ·
    <a href="/lateuser/status/1900000000000000004/analytics">5 查看</a>
  </div>
  <div><span class="act" data-testid="reply" role="button">回复</span></div>
</article>
"""

# 新版 X（2026 年底）：没有 data-testid="User-Name"，也没有 <time>；
# 头部 @handle 是文本为 @xxx、href 为单段 /xxx 的链接。
NEW_UI_CARD = """
<article data-testid="tweet" role="article" data-n="newui">
  <div class="head">
    <a href="/newuser"><b>newuser</b></a>
    <a href="/newuser">@newuser</a>
  </div>
  <div data-testid="tweetText" lang="zh" dir="auto">新版 X：没有 User-Name，也没有 time 元素</div>
  <div><a href="/newuser/status/1900000000000000005">21:38 · 2026年12月22日</a></div>
</article>
"""

BODY = X_MOCK.replace("</body></html>", DETAIL_CARD + LATE_CARD + NEW_UI_CARD + "</body></html>").encode("utf-8")

MEASURE = """(function(){
  var arts = document.querySelectorAll('article[data-testid="tweet"]');
  var out = [];
  for (var i = 0; i < arts.length; i++) {
    var r = arts[i].getBoundingClientRect();
    out.push({i: i, top: Math.round(r.top), h: Math.round(r.height)});
  }
  return JSON.stringify({docH: document.documentElement.scrollHeight, rows: out});
})()"""

CHECK = """(function(){
  var arts = document.querySelectorAll('article[data-testid="tweet"]');
  var res = [];
  for (var i = 0; i < arts.length; i++) {
    var c = arts[i];
    var badge = c.querySelector('.maggot-badge');
    if (!badge) continue;
    var name = c.querySelector('[data-testid="User-Name"]');
    var handle = null;
    if (name) {
      var links = name.querySelectorAll('a[href^="/"]');
      for (var j = 0; j < links.length; j++) {
        if (/^@[A-Za-z0-9_]+$/.test((links[j].textContent || '').trim())) { handle = links[j]; break; }
      }
    }
    if (!handle) {
      var allLinks = c.querySelectorAll('a[href^="/"]');
      for (var k = 0; k < allLinks.length; k++) {
        var label = (allLinks[k].textContent || '').trim();
        var href = allLinks[k].getAttribute('href') || '';
        if (/^@[A-Za-z0-9_]+$/.test(label) && href.charAt(0) === '/' && /^[A-Za-z0-9_]+$/.test(href.slice(1))) {
          handle = allLinks[k];
          break;
        }
      }
    }
    var br = badge.getBoundingClientRect();
    var hr = handle ? handle.getBoundingClientRect() : null;
    // handle 后面紧跟着「· 时间」：胶囊必须放在时间后面，不能压住它。
    // 详情页主楼的时间在正文下面（和查看数一行），这时胶囊跟 handle，
    // 不在同一行，所以只在「同时间一行」时要求 clearsTime。
    var timeEl = c.querySelector('time');
    var tr = timeEl ? (timeEl.closest('a') || timeEl).getBoundingClientRect() : null;
    var textEl = c.querySelector('[data-testid="tweetText"]');
    var txr = textEl ? textEl.getBoundingClientRect() : null;
    var viewsEl = c.querySelector('a[href*="/analytics"]');
    var vr = viewsEl ? viewsEl.getBoundingClientRect() : null;
    var timeOnLine = !!(tr && Math.abs(br.top - tr.top) < 14);
    var overlapsViews = !!(vr && br.left < vr.right - 2 && br.right > vr.left + 2 && br.top < vr.bottom - 2 && br.bottom > vr.top + 2);
    res.push({
      n: c.getAttribute('data-n'),
      hasBadge: true,
      position: getComputedStyle(badge).position,
      hasHandle: !!handle,
      sameLine: hr ? Math.abs(br.top - hr.top) < 14 : null,
      afterHandle: hr ? br.left >= hr.right - 2 : null,
      // 没有 User-Name 的卡片只能跟 <time>；详情页时间跟查看同一行时先躲到正文。
      nearAnchor: hr ? Math.abs(br.top - hr.top) < 14 : (tr ? Math.abs(br.top - tr.top) < 14 : null),
      nearText: txr ? Math.abs(br.top - txr.top) < 14 : null,
      clearsTime: tr ? (timeOnLine ? br.left >= tr.right - 2 : null) : null,
      timeOnLine: timeOnLine,
      overlapsViews: overlapsViews
    });
  }
  return JSON.stringify(res);
})()"""


def check_badges(checks: list[dict], fails: list[str], stage: str) -> None:
    for c in checks:
        label = f'{stage} 卡片 {c.get("n") or "?"}'
        if c["position"] != "absolute":
            fails.append(f"{label} 胶囊不是绝对定位: {c}")
        if c["hasHandle"]:
            if c["sameLine"] is False or c["afterHandle"] is False:
                fails.append(f"{label} 胶囊没跟住 @handle: {c}")
        elif not (c.get("nearAnchor") or c.get("nearText")):
            fails.append(f"{label} 胶囊没跟住 <time>/正文: {c}")
        if c.get("clearsTime") is False:
            fails.append(f"{label} 胶囊压住了时间: {c}")
        if c.get("overlapsViews"):
            fails.append(f"{label} 胶囊压住了查看数: {c}")


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, *a):
        pass


def main() -> int:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    js = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    fails: list[str] = []
    try:
        with cdp.Browser(port=9413, extra_args=["--host-resolver-rules=MAP x.com 127.0.0.1", "--no-proxy-server"]) as br:
            pg = br.new_page("about:blank")
            pg.call("Page.enable")
            pg.goto(f"http://x.com:{port}/home")
            time.sleep(1.2)
            before = json.loads(pg.eval(MEASURE))
            pg.eval(js)
            for _ in range(40):
                time.sleep(0.4)
                if int(pg.eval("document.querySelectorAll('.maggot-badge').length") or 0) >= 5:
                    break
            time.sleep(0.8)
            after = json.loads(pg.eval(MEASURE))
            print("注入前:", before)
            print("注入后:", after)
            if before["docH"] != after["docH"]:
                fails.append(f"文档高度变了 {before['docH']} -> {after['docH']}")
            for b, a in zip(before["rows"], after["rows"]):
                if b["h"] != a["h"] or b["top"] != a["top"]:
                    fails.append(f"卡片 {b['i']} 高度/位置变了: {b} -> {a}")
            checks = json.loads(pg.eval(CHECK))
            check_badges(checks, fails, "初始")
            print("胶囊检查:", checks)

            # ① 晚到的 User-Name：必须从 <time> 改挂到 @handle。
            pg.eval("""(function(){
              var late = document.querySelector('article[data-n="late"]');
              if (!late || late.querySelector('[data-testid="User-Name"]')) return;
              var name = document.createElement('div');
              name.setAttribute('data-testid', 'User-Name');
              name.innerHTML =
                '<div><a href="/lateuser"><b>lateuser</b></a></div>' +
                '<div><a href="/lateuser">@lateuser</a></div>';
              late.insertBefore(name, late.firstChild);
            })()""")
            time.sleep(1.8)
            relinked = json.loads(pg.eval(CHECK))
            late = next((c for c in relinked if c.get("n") == "late"), None)
            if not late or not late.get("hasHandle") or late.get("sameLine") is not True:
                fails.append(f"晚到的 User-Name 没有让胶囊改挂 @handle: {late}")
            check_badges(relinked, fails, "User-Name 晚到后")
            print("User-Name 晚到后:", relinked)

            # ② X 二次排版：每张卡片顶部插 90px 占位，锚点行整体下移，
            #    胶囊必须跟着走（否则就会留在旧高度、掉到操作栏上）。
            pg.eval("""(function(){
              document.querySelectorAll('article[data-testid="tweet"]').forEach(function(a){
                var d = document.createElement('div');
                d.className = 'spacer';
                d.style.height = '90px';
                a.insertBefore(d, a.firstChild);
              });
            })()""")
            time.sleep(1.8)
            shifted = json.loads(pg.eval(CHECK))
            check_badges(shifted, fails, "卡片重排后")
            print("卡片重排后:", shifted)
    finally:
        srv.shutdown()
    if fails:
        for f in fails:
            print("  ✗", f)
        return 1
    print("X 胶囊不再撑高卡片（高度 0 变化），并在 User-Name 晚到 / 卡片重排后自动贴回正确位置")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
