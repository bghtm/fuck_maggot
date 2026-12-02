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
// ★ 别把测试抓到的评论真的写进用户的库：先关掉「自动同步」再让 content.js 读配置
try {
  localStorage.setItem('fuck_maggot_capture_v3_cfg', JSON.stringify({
    port: 8765, token: 'maggot-local', auto: false, pos: null, min: false
  }));
} catch (e) {}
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
  // 卡片 = 顶层评论 + 楼中楼（两者是不同标签，漏一个就漏一半）
  var cards = deep(document.body, 'bili-comment-renderer, bili-comment-reply-renderer', 0);
  var dbgRows = (window.__maggotDebug ? (window.__maggotDebug().rows || []) : []);
  var rows = cards.map(function(card, i){
    var root = card.shadowRoot || card;
    var rich = deep(root, 'bili-rich-text', 0)[0];
    var inner = rich && rich.shadowRoot && deep(rich.shadowRoot, '#contents', 0)[0];
    var body = inner || rich || null;
    var badge = deep(root, '.maggot-badge', 0)[0] || null;
    var mask = deep(root, '.maggot-mask-row', 0)[0] || null;
    var rpid = (card.__data && (card.__data.rpid_str || card.__data.rpid)) || '';
    var dbg = dbgRows[i] || {};
    return {
      kind: card.tagName.toLowerCase(),
      id: String(rpid || dbg.id || ''),
      text: body ? raw(body, 0).replace(/\s+/g, ' ').trim() : '',
      badge: badge ? (badge.textContent || '').replace(/\s+/g, ' ').trim() : '',
      masked: !!mask,
      avatar: dbg.avatar || '',
      url: dbg.url || ''
    };
  });
  return JSON.stringify({
    url: location.href,
    cards: cards.length,
    rows: rows,
    threads: deep(document.body, 'bili-comment-thread-renderer', 0).length,
    diag: (window.__warns || []).filter(function(s){ return s.indexOf('B站诊断') >= 0; }).slice(-1)[0] || '',
    version: ((document.getElementById('fuck-maggot-panel') || {}).textContent || '').slice(0, 30)
  });
})()
"""

# 楼中楼默认是折叠的（「共 N 条回复」），要点开才会渲染出
# bili-comment-reply-renderer。这里把能点到的「共 N 条回复」都点一遍。
EXPAND = r"""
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
  var hit = 0;
  var nodes = deep(document.body, 'div, span, button, a', 0);
  for (var i = 0; i < nodes.length; i++){
    var el = nodes[i];
    if (el.tagName === 'A' && el.getAttribute('href')) continue;
    var t = (el.textContent || '').replace(/\s+/g, '').trim();
    if (!/^(共)?\d*条回复$|^点击查看|^展开/.test(t)) continue;
    if (t.length > 12) continue;
    if (el.dataset.maggotClicked) continue;
    el.dataset.maggotClicked = '1';
    try { el.click(); hit++; } catch(e){}
  }
  return hit;
})()
"""


def load_jar() -> dict:
    """有 secrets/cookies_bilibili.json 就带上 —— 登录后能看到全部评论，
    未登录只给前 20 条，测不出「有些评论」那些问题。"""
    path = ROOT / "secrets" / "cookies_bilibili.json"
    if not path.exists():
        return {}
    try:
        from fuck_maggot.cookies import parse_cookie_text

        return parse_cookie_text(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return {}


def set_cookies(pg, jar: dict) -> None:
    if not jar:
        return
    pg.call("Network.enable")
    for name, value in jar.items():
        if not name or value is None:
            continue
        try:
            pg.call(
                "Network.setCookie",
                name=name,
                value=str(value),
                domain=".bilibili.com",
                path="/",
                secure=str(name).lower() in ("sessdata", "bili_jct", "buvid3", "sid", "buvid_fp")
                or True,
                httpOnly=str(name).lower() == "sessdata",
            )
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    jar = load_jar()
    info = {}
    with cdp.Browser(port=9343, headless=True) as br:
        pg = br.new_page("about:blank")
        pg.call("Page.enable")
        set_cookies(pg, jar)
        pg.inject(TRAP)
        pg.inject(JS)
        pg.goto(URL)
        # 视频页的评论区是懒加载的：滚到位置才会请求 + 渲染
        time.sleep(7)
        for _ in range(30):
            pg.eval("window.scrollBy(0, 1200)")
            time.sleep(1.2)
            info = json.loads(pg.eval(PROBE) or "{}")
            rows = info.get("rows") or []
            if rows and all(r.get("badge") for r in rows):
                break
        # 楼中楼默认折叠，点开「共 N 条回复」再验一遍
        for _ in range(6):
            try:
                hit = pg.eval(EXPAND)
            except Exception:  # noqa: BLE001
                hit = 0
            time.sleep(1.5)
            pg.eval("window.scrollBy(0, 400)")
            info = json.loads(pg.eval(PROBE) or "{}")
            rows = info.get("rows") or []
            if any(r.get("kind") == "bili-comment-reply-renderer" for r in rows):
                time.sleep(2.5)  # 等它把胶囊补上
                info = json.loads(pg.eval(PROBE) or "{}")
                break

    rows = info.get("rows") or []
    fails = []
    if not rows:
        fails.append("页面上没找到任何评论（可能是懒加载没触发，或被风控挡了）")
    blank = 0
    for r in rows:
        what = f"{r.get('kind')}/{r.get('id') or '(无id)'}"
        if not r.get("text"):
            # 纯图片评论 / 已删除 / 折叠占位：没有正文就不采集，也不该有胶囊。
            # 这是设计行为（以前会把页脚当成正文），单独计数，不算失败。
            blank += 1
            continue
        if not r.get("badge"):
            fails.append(f"{what}：没有胶囊")
        av = r.get("avatar") or ""
        if not av:
            fails.append(f"{what}：没取到头像")
        elif "/bfs/face/" not in av:
            fails.append(f"{what}：头像取错了 —— {av}")
        # 链接：不能带 ?spm_id_from=...，且必须带 #reply<rpid>
        url = r.get("url") or ""
        rid = r.get("id") or ""
        if "?" in url or "spm_id_from" in url:
            fails.append(f"{what}：链接还带查询参数 —— {url}")
        if not rid.isdigit():
            fails.append(f"{what}：主键不是 rpid（{rid}）")
        elif not url.endswith("#reply" + rid):
            fails.append(f"{what}：链接没带 #reply{rid} —— {url}")

    top = [r for r in rows if r.get("kind") == "bili-comment-renderer"]
    sub = [r for r in rows if r.get("kind") == "bili-comment-reply-renderer"]
    print(f"真机 {info.get('url', '')}")
    print(f"面板：{info.get('version', '')}")
    print(f"登录态：{'有 ck（' + str(len(jar)) + ' 项）' if jar else '无 ck（只会有前 20 条）'}")
    print(f"评论 {len(rows)} 条（顶层 {len(top)} / 楼中楼 {len(sub)}），失败 {len(fails)} 项")
    for r in rows[:12]:
        kind = "楼中楼" if r.get("kind") == "bili-comment-reply-renderer" else "顶层"
        print(f"  · [{kind}] {(r.get('text') or '')[:36]}")
        print(f"    胶囊：{r.get('badge') or '—'} | 头像：{(r.get('avatar') or '—')[-30:]}")
        print(f"    链接：{r.get('url') or '—'}")
    if len(rows) > 12:
        print(f"  …… 还有 {len(rows) - 12} 条没逐条打印")
    if not sub:
        print("[!] 这次没展开出楼中楼（可能是没有楼中楼，或按钮文案变了）")
    if blank:
        print(f"[i] 有 {blank} 条卡片没有正文（纯图片 / 已删除 / 折叠占位）—— 按设计不采集")
        if blank > max(3, len(rows) // 3):
            fails.append(f"没正文的卡片太多（{blank}/{len(rows)}），正文提取可能又坏了")
    if info.get("diag"):
        print(f"诊断：{info['diag']}")
    for f in fails[:15]:
        print(f"[FAIL] {f}")
    if len(fails) > 15:
        print(f"[FAIL] …… 还有 {len(fails) - 15} 项")
    return 0 if rows and not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
