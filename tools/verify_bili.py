"""B 站评论区回归测试：用真实的多层 shadow 结构跑一遍扩展的内容脚本。

    python tools/verify_bili.py

它做三件事：
  1. 把 tools/bili_mock.py 里的自测页写到临时文件（结构必须和线上一致 ——
     正文只在 bili-rich-text 的 shadowRoot 里，外层 #content 的
     textContent / innerText 都是空的）；
  2. 在无头 Edge 里注入 extension/content.js（完全脱机，服务端 API 一律失败）；
  3. 逐条检查：有没有取到正文、有没有画出胶囊、脱敏有没有生效。

退出码 0 = 全绿。只要有一条评论没胶囊，就会把该卡片的关键信息打出来。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import http.server  # noqa: E402
import threading  # noqa: E402

import cdp  # noqa: E402
from bili_mock import BILI_MOCK  # noqa: E402

# 在页面里按真实结构重新走一遍：卡片 = bili-comment-renderer
PROBE = r"""
(function(){
  function deep(root, sel, depth){
    if (!root || (depth||0) > 8) return [];
    var out = [];
    out.push.apply(out, root.querySelectorAll(sel));
    var kids = root.querySelectorAll('*');
    for (var i = 0; i < kids.length; i++){
      if (kids[i].shadowRoot) out.push.apply(out, deep(kids[i].shadowRoot, sel, (depth||0)+1));
    }
    return out;
  }
  function raw(el, depth){
    if (!el || (depth||0) > 8) return '';
    var out = '';
    var list = [];
    for (var i = 0; i < el.childNodes.length; i++) list.push(el.childNodes[i]);
    if (el.shadowRoot) for (var j = 0; j < el.shadowRoot.childNodes.length; j++) list.push(el.shadowRoot.childNodes[j]);
    for (var k = 0; k < list.length; k++){
      var n = list[k];
      if (n.nodeType === 3) out += n.nodeValue;
      else if (n.nodeType === 1 && ['SCRIPT','STYLE','TEMPLATE'].indexOf(n.tagName) < 0) out += raw(n, (depth||0)+1);
    }
    return out;
  }
  // 卡片 = 顶层评论 + 楼中楼（两者是不同标签，漏一个就漏一半）
  var cards = deep(document.body, 'bili-comment-renderer, bili-comment-reply-renderer', 0);
  // 头像要从扩展自己的 __maggotDebug() 里拿 —— 那才是真正会送进软件的值
  var dbgRows = (window.__maggotDebug ? (window.__maggotDebug().rows || []) : []);
  var avatars = dbgRows.map(function(r){ return r.avatar || ''; });
  var urls = dbgRows.map(function(r){ return r.url || ''; });
  var rows = cards.map(function(card, i){
    var root = card.shadowRoot || card;
    var rich = deep(root, 'bili-rich-text', 0)[0];
    var inner = rich && rich.shadowRoot && deep(rich.shadowRoot, '#contents', 0)[0];
    var body = inner || rich || null;
    var badge = deep(root, '.maggot-badge', 0)[0] || null;
    var name = deep(root, '#user-name', 0)[0];
    var maskRow = deep(root, '.maggot-mask-row', 0)[0] || null;
    return {
      kind: card.tagName.toLowerCase(),
      id: card.getAttribute('data-id') || '',
      name: name ? raw(name, 0).trim() : '',
      text: body ? raw(body, 0).replace(/\s+/g, ' ').trim() : '',
      badge: badge ? (badge.textContent || '').replace(/\s+/g, ' ').trim() : '',
      masked: !!maskRow,
      avatar: avatars[i] || '',
      url: urls[i] || ''
    };
  });
  return JSON.stringify({
    cards: cards.length,
    rows: rows,
    // 面板已经搬去工具栏弹窗（popup），这里改用调试钩子判断脚本有没有跑起来
    panel: typeof window.__maggotDebug === 'function',
    version: (window.__maggotDebug ? window.__maggotDebug().version || '' : '')
  });
})()
"""


def main() -> int:
    # ★ 必须让页面真的来自 www.bilibili.com：
    # content.js 是按 location.hostname 判平台的，file:// 打开时 hostname 为空，
    # 会被当成 X —— 那样测的是一段根本不会在 B 站跑的代码（本地全绿/真机全红）。
    # 做法：本地起一个 HTTP 服务，再用 --host-resolver-rules 把域名指到 127.0.0.1。
    body = BILI_MOCK.encode("utf-8")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # 别把访问日志刷到终端
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    url = f"http://www.bilibili.com:{port}/video/BV1ER1XzLEWP/"
    content_js = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")

    try:
        with cdp.Browser(
            port=9341,
            extra_args=[
                "--host-resolver-rules=MAP www.bilibili.com 127.0.0.1",
                # 走系统代理时请求会被代理接走（域名根本没解析），页面白屏
                "--no-proxy-server",
            ],
        ) as browser:
            page = browser.new_page("about:blank")
            try:
                page.call("Page.enable")
                page.inject(content_js)
                page.goto(url)
                # boot() 会先 await discover()（探 8765… 几个端口，全失败也要几秒），
                # 之后才 scanNow()，所以这里必须等够，不能只等 1～2 秒。
                for _ in range(120):
                    info = json.loads(page.eval(PROBE) or "{}")
                    if info.get("rows") and all(r.get("badge") for r in info["rows"]):
                        break
                    time.sleep(0.25)
            finally:
                page.close()
    finally:
        server.shutdown()

    rows = info.get("rows") or []
    fails = []
    if not info.get("panel"):
        fails.append("content.js 没跑起来（__maggotDebug 不存在）")
    if not rows:
        fails.append("一条评论卡片都没找到")
    # 顶层评论和楼中楼必须都在 —— 楼中楼是另一个标签，最容易漏
    if rows and not any(r.get("kind") == "bili-comment-renderer" for r in rows):
        fails.append("没找到顶层评论（bili-comment-renderer）")
    if rows and not any(r.get("kind") == "bili-comment-reply-renderer" for r in rows):
        fails.append("没找到楼中楼（bili-comment-reply-renderer）")
    for r in rows:
        tag = f"{r.get('name') or '(无名)'}/{r.get('id') or '(无id)'}"
        if not r.get("text"):
            fails.append(f"{tag}：没取到正文")
        if not r.get("badge"):
            fails.append(f"{tag}：没有胶囊")

    # 词表要在扩展里同样生效：「只要不叛国就行」必须打上粉蛆
    for r in rows:
        if "叛国" in (r.get("text") or "") and "粉蛆" not in (r.get("badge") or ""):
            fails.append(f"{r.get('name')}：底线话术没打上粉蛆（胶囊是「{r.get('badge')}」）")

    # 头像必须是用户头像（/bfs/face/），不能是等级图标 level_6.svg
    for r in rows:
        av = r.get("avatar") or ""
        if not av:
            fails.append(f"{r.get('name')}：没取到头像")
        elif "/bfs/face/" not in av:
            fails.append(f"{r.get('name')}：头像取错了 —— {av}")

    # 链接：不要 spm_id_from 之类的跟踪参数，且要带 #reply<rpid> 能直接定位
    for r in rows:
        url = r.get("url") or ""
        if not url:
            fails.append(f"{r.get('name')}：没有链接")
            continue
        if "?" in url or "spm_id_from" in url:
            fails.append(f"{r.get('name')}：链接里还带着查询参数 —— {url}")
        rid = r.get("id") or ""
        if rid and not rid.startswith("h") and not url.endswith("#reply" + rid):
            fails.append(f"{r.get('name')}：链接没带 #reply{rid} —— {url}")

    print(f"卡片 {len(rows)} 条，失败 {len(fails)} 项")
    for r in rows:
        kind = "楼中楼" if r.get("kind") == "bili-comment-reply-renderer" else "顶层"
        print(f"  · [{kind}] {r.get('name') or '(无名)'} 正文 {len(r.get('text') or '')} 字"
              f" | 胶囊：{r.get('badge') or '—'} | 脱敏：{'是' if r.get('masked') else '否'}")
        print(f"    正文：{(r.get('text') or '')[:60]}")
    for f in fails:
        print(f"[FAIL] {f}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
