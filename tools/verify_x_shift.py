"""验证：胶囊出现后卡片高度不变（不占文档流），且仍在 @handle 右边同一行。"""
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

BODY = X_MOCK.encode("utf-8")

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
    var br = badge.getBoundingClientRect();
    var hr = handle ? handle.getBoundingClientRect() : null;
    // handle 后面紧跟着「· 时间」：胶囊必须放在时间后面，不能压住它
    var timeEl = c.querySelector('time');
    var tr = timeEl ? (timeEl.closest('a') || timeEl).getBoundingClientRect() : null;
    res.push({
      hasBadge: true,
      position: getComputedStyle(badge).position,
      sameLine: hr ? Math.abs(br.top - hr.top) < 14 : null,
      afterHandle: hr ? br.left >= hr.right - 2 : null,
      clearsTime: tr ? br.left >= tr.right - 2 : null
    });
  }
  return JSON.stringify(res);
})()"""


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
                if int(pg.eval("document.querySelectorAll('.maggot-badge').length") or 0) >= 2:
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
            for c in checks:
                if c["position"] != "absolute":
                    fails.append(f"胶囊不是绝对定位: {c}")
                if c["sameLine"] is False or c["afterHandle"] is False:
                    fails.append(f"胶囊位置不对: {c}")
                if c.get("clearsTime") is False:
                    fails.append(f"胶囊压住了时间: {c}")
            print("胶囊检查:", checks)
    finally:
        srv.shutdown()
    if fails:
        for f in fails:
            print("  ✗", f)
        return 1
    print("X 胶囊不再撑高卡片（高度 0 变化），位置仍在 @handle 右边")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
