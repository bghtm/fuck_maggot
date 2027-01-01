"""防网暴模式回归：开了以后先全遮住，本地打分，只自动放出「安全」的。

    python tools/verify_shield.py

检查：
  1. 每张卡片都有 *** 遮罩（或已判安全的已展开）
  2. 骂人的那条保持遮住，正常的那条自动展开
  3. 点 *** 能展开
退出码 0 = 全绿。
"""

from __future__ import annotations

import http.server
import pathlib
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import cdp  # noqa: E402
from x_mock import X_MOCK, X_THREAD  # noqa: E402

BODY = X_MOCK.replace("</body></html>", X_THREAD + "</body></html>").encode("utf-8")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, *a):
        pass


def main() -> int:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    content_js = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    failures: list[str] = []
    try:
        with cdp.Browser(
            port=9395,
            extra_args=["--host-resolver-rules=MAP x.com 127.0.0.1", "--no-proxy-server"],
        ) as browser:
            page = browser.new_page("about:blank")
            page.call("Page.enable")
            page.goto(f"http://x.com:{port}/home")
            page.eval(
                "localStorage.setItem('fuck_maggot_capture_v3_cfg', JSON.stringify("
                "{auto:false, shield:true, shieldMode:'local'}))"
            )
            page.eval(content_js)

            for _ in range(60):
                time.sleep(0.5)
                chips = int(page.eval("document.querySelectorAll('.maggot-badge').length") or 0)
                if chips >= 3:
                    break
            time.sleep(1.5)

            state = page.eval(
                """(function(){
                  var out = [];
                  var cards = document.querySelectorAll('article[data-testid="tweet"]');
                  for (var i = 0; i < cards.length; i++) {
                    var c = cards[i];
                    var t = c.querySelector('[data-testid="tweetText"]');
                    var chip = c.querySelector('.m-shield-chip');
                    out.push({
                      text: (t ? t.textContent : '').slice(0, 18),
                      shielded: !!chip,
                      transparent: t ? getComputedStyle(t).color.replace(/\\s/g, '') === 'rgba(0,0,0,0)' : false
                    });
                  }
                  return JSON.stringify(out);
                })()"""
            )
            import json as _json

            print("shield 状态:", page.eval("JSON.stringify(window.__maggotDebug().shield)"))
            rows = _json.loads(state or "[]")
            print("卡片状态：")
            for row in rows:
                print(
                    f"  {row['text']!r:24s} 遮罩={'是' if row['shielded'] else '否'} 透明={'是' if row['transparent'] else '否'}"
                )

            shielded = [r for r in rows if r["shielded"]]
            visible = [r for r in rows if not r["shielded"]]
            if not shielded:
                failures.append("一条都没遮住")
            if not visible:
                failures.append("没有任何一条被自动放开（安全的不该遮）")
            # 骂人的那条必须遮着（「你脑子坏了」命中 2.5 分）
            abuse = [r for r in rows if "敌方" in r["text"]]
            if abuse and not abuse[0]["shielded"]:
                failures.append("骂人的那条没遮住")
            # 正常内容应该自动放开
            ok_rows = [r for r in rows if "第二条推文" in r["text"] or "主帖" in r["text"]]
            if ok_rows and all(r["shielded"] for r in ok_rows):
                failures.append("正常内容全被遮住了（应该自动放开）")

            # X 二次渲染：React 可能把插进去的「*** 点击展开」冲掉、把正文 inline style
            # 清空。这时必须自己恢复，否则只剩透明字（深色页上看起来就是黑块）。
            page.eval(
                """(function(){
                  var a = [].find.call(document.querySelectorAll('article'), function(x){
                    return (x.innerText || '').indexOf('敌方') >= 0;
                  });
                  if (!a) return;
                  var c = a.querySelector('.m-shield-chip');
                  if (c) c.remove();
                  var t = a.querySelector('[data-testid="tweetText"]') || a.querySelector('div[dir="auto"][lang]');
                  if (t) { t.style.color = ''; t.style.textShadow = ''; }
                })()"""
            )
            time.sleep(2.8)
            recovered = page.eval(
                """(function(){
                  var a = [].find.call(document.querySelectorAll('article'), function(x){
                    return (x.innerText || '').indexOf('敌方') >= 0;
                  });
                  var t = a ? (a.querySelector('[data-testid="tweetText"]') || a.querySelector('div[dir="auto"][lang]')) : null;
                  var c = t ? getComputedStyle(t) : null;
                  return JSON.stringify({
                    chip: !!(a && a.querySelector('.m-shield-chip')),
                    transparent: c ? c.color.replace(/\\s/g, '') === 'rgba(0,0,0,0)' : false
                  });
                })()"""
            )
            rec = _json.loads(recovered or "{}")
            print("二次渲染冲掉 *** 后:", rec)
            if not rec.get("chip") or not rec.get("transparent"):
                failures.append("X 二次渲染把 *** 冲掉后没有重新遮住")

            # React 直接把正文节点整个换掉。
            page.eval(
                """(function(){
                  var a = [].find.call(document.querySelectorAll('article'), function(x){
                    return (x.innerText || '').indexOf('敌方') >= 0;
                  });
                  if (!a) return;
                  var t = a.querySelector('[data-testid="tweetText"]') || a.querySelector('div[dir="auto"][lang]');
                  if (!t) return;
                  var clone = t.cloneNode(true);
                  clone.removeAttribute('style');
                  t.parentNode.replaceChild(clone, t);
                })()"""
            )
            time.sleep(2.8)
            swapped = page.eval(
                """(function(){
                  var a = [].find.call(document.querySelectorAll('article'), function(x){
                    return (x.innerText || '').indexOf('敌方') >= 0;
                  });
                  var t = a ? (a.querySelector('[data-testid="tweetText"]') || a.querySelector('div[dir="auto"][lang]')) : null;
                  var c = t ? getComputedStyle(t) : null;
                  return JSON.stringify({
                    chip: !!(a && a.querySelector('.m-shield-chip')),
                    transparent: c ? c.color.replace(/\\s/g, '') === 'rgba(0,0,0,0)' : false
                  });
                })()"""
            )
            sw = _json.loads(swapped or "{}")
            print("正文节点被换掉后:", sw)
            if not sw.get("chip") or not sw.get("transparent"):
                failures.append("正文节点被 React 换掉后没有重新遮住")

            # 点 *** 能展开
            if shielded:
                page.eval("document.querySelector('.m-shield-chip').click()")
                time.sleep(0.4)
                left = int(page.eval("document.querySelectorAll('.m-shield-chip').length") or 0)
                if left >= len(shielded):
                    failures.append("点 *** 没有展开")
    finally:
        server.shutdown()

    if failures:
        print("失败：")
        for f in failures:
            print("  ✗", f)
        return 1
    print("防网暴模式 OK：默认遮住 → 本地打分 → 只放开安全的 → 点 *** 能展开")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
