"""真机验证（B 站）：拿真实视频页跑一遍，看每条评论有没有胶囊。

    python tools/verify_bili_real.py [BV号]

和 tools/verify_bili.py 的分工：
  · verify_bili.py      —— 本地 mock 页，结构改坏了立刻能发现，不需要网络；
  · verify_bili_real.py —— 真的去 bilibili.com 打开视频页，注入同一份
                           extension/content.js（不用装扩展），滚到评论区，
                           等胶囊画出来，把每条评论的正文/胶囊/脱敏读回来。

退出码 0 = 至少一条评论、且每条都有胶囊。
"""
from __future__ import annotations

import json
import sys
import time

import cdp

BV = sys.argv[1] if len(sys.argv) > 1 else "BV1ER1XzLEWP"
URL = f"https://www.bilibili.com/video/{BV}/"

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
JS = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")

TRAP = """
window.__warns = []; window.__errs = [];
window.addEventListener('error', function(e){ window.__errs.push(String(e.message||e)); });
var _w = console.warn;
console.warn = function(){ try{ window.__warns.push(Array.prototype.join.call(arguments,' ')); }catch(e){} return _w.apply(console, arguments); };
"""

PROBE = r"""
(function(){
  function deep(root, sel, depth){
    if (!root || (depth||0) > 10) return [];
    var out = [];
    try { out.push.apply(out, root.querySelectorAll(sel)); } catch(e){}
    var kids = root.querySelectorAll('*');
    for (var i = 0; i < kids.length; i++){
      if (kids[i].shadowRoot) out.push.apply(out, deep(kids[i].shadowRoot, sel, (depth||0)+1));
    }
    return out;
  }
  function raw(el, depth){
    if (!el || (depth||0) > 10) return '';
    var out = '', list = [];
    for (var i = 0; i < el.childNodes.length; i++) list.push(el.childNodes[i]);
    if (el.shadowRoot) for (var j = 0; j < el.shadowRoot.childNodes.length; j++) list.push(el.shadowRoot.childNodes[j]);
    for (var k = 0; k < list.length; k++){
      var n = list[k];
      if (n.nodeType === 3) out += n.nodeValue;
      else if (n.nodeType === 1 && ['SCRIPT','STYLE','TEMPLATE'].indexOf(n.tagName) < 0) out += raw(n, (depth||0)+1);
    }
    return out;
  }
  var cards = deep(document.body, 'bili-comment-renderer', 0);
  var rows = cards.map(function(card){
    var root = card.shadowRoot || card;
    var rich = deep(root, 'bili-rich-text', 0)[0];
    var body = (rich && rich.shadowRoot && deep(rich.shadowRoot, '#contents', 0)[0]) || rich || null;
    var badge = deep(root, '.maggot-badge', 0)[0] || null;
    var mask = deep(root, '.maggot-mask-row', 0)[0] || null;
    return {
      id: card.getAttribute('data-id') || '',
      text: body ? raw(body, 0).replace(/\s+/g, ' ').trim() : '',
      badge: badge ? (badge.textContent || '').replace(/\s+/g, ' ').trim() : '',
      masked: !!mask
    };
  });
  return JSON.stringify({
    url: location.href,
    cards: cards.length,
    rows: rows,
    diag: (window.__warns || []).filter(function(s){ return s.indexOf('B站诊断') >= 0; }).slice(-1)[0] || '',
    version: ((document.getElementById('fuck-maggot-panel') || {}).textContent || '').slice(0, 30)
  });
})()
"""


def main() -> int:
    info = {}
    with cdp.Browser(port=9343, headless=True) as br:
        pg = br.new_page("about:blank")
        pg.call("Page.enable")
        pg.inject(TRAP)
        pg.inject(JS)
        pg.goto(URL)
        # 视频页的评论区是懒加载的：滚到位置才会请求 + 渲染
        time.sleep(6)
        for _ in range(24):
            pg.eval("window.scrollBy(0, 1000)")
            time.sleep(1.2)
            info = json.loads(pg.eval(PROBE) or "{}")
            rows = info.get("rows") or []
            if rows and all(r.get("badge") for r in rows):
                break

    rows = info.get("rows") or []
    fails = []
    if not rows:
        fails.append("页面上没找到任何评论（可能是懒加载没触发，或被风控挡了）")
    for r in rows:
        if not r.get("text"):
            fails.append(f"{r.get('id') or '(无id)'}：没取到正文")
        if not r.get("badge"):
            fails.append(f"{r.get('id') or '(无id)'}：没有胶囊")

    print(f"真机 {info.get('url', '')}")
    print(f"面板：{info.get('version', '')}")
    print(f"评论 {len(rows)} 条，失败 {len(fails)} 项")
    for r in rows:
        print(f"  · {(r.get('text') or '')[:40]}")
        print(f"    胶囊：{r.get('badge') or '—'} | 脱敏：{'是' if r.get('masked') else '否'}")
    if info.get("diag"):
        print(f"诊断：{info['diag']}")
    for f in fails:
        print(f"[FAIL] {f}")
    return 0 if rows and not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
