"""popup 回归：用假 chrome API 加载 popup.html，看渲染和命令对不对。"""
from __future__ import annotations

import http.server
import json
import pathlib
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import cdp  # noqa: E402

EXT = ROOT / "extension"

STUB = r"""
window.__calls = [];
const fakeState = {
  version: '4.1.0', platform: 'bilibili', port: 8766, connected: true, authOk: true,
  error: '', auto: true, seen: 12, uploaded: 9, pending: 3,
  shieldOn: true, shieldMode: 'local',
  shield: { hidden: 2, safe: 10, active: 0, queued: 0 },
  llmReady: true, llm: null, notice: '', eligible: true
};
const fakeCfg = { enabled: true, base_url: 'https://api.deepseek.com/v1',
  api_key: 'sk-test', model: 'deepseek-flash', auto_ai: false };
window.chrome = {
  tabs: {
    query: () => Promise.resolve([{ id: 7, url: 'https://www.bilibili.com/video/BV1test/' }]),
    sendMessage: (id, msg) => {
      window.__calls.push(['tabs', msg.type, msg.cmd || '', msg.payload || null]);
      if (msg.type === 'maggot-ui-state') return Promise.resolve({ ok: true, state: fakeState });
      if (msg.type === 'maggot-ui-cmd') {
        if (msg.cmd === 'items') return Promise.resolve({ ok: true, items: [{ id: 'a', text: 'x' }] });
        return Promise.resolve({ ok: true, message: 'ok:' + msg.cmd });
      }
      return Promise.resolve({});
    }
  },
  runtime: {
    sendMessage: (msg) => {
      window.__calls.push(['runtime', msg.type, msg.action || '', !!msg.config]);
      if (msg.type === 'maggot-llm-config') {
        return Promise.resolve(msg.config ? { ok: true } : { ok: true, config: fakeCfg });
      }
      if (msg.type === 'maggot-llm') {
        return Promise.resolve({ ok: true, models: ['deepseek-flash', 'deepseek-chat'] });
      }
      return Promise.resolve({ ok: true });
    }
  }
};
"""


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        name = self.path.lstrip("/") or "popup.html"
        p = EXT / name
        if not p.exists():
            self.send_response(404)
            self.end_headers()
            return
        body = p.read_bytes()
        ctype = "text/html; charset=utf-8" if name.endswith(".html") else "application/javascript; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main() -> int:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fails: list[str] = []
    try:
        with cdp.Browser(port=9392) as br:
            pg = br.new_page("about:blank")
            pg.call("Page.enable")
            pg.call("Page.addScriptToEvaluateOnNewDocument", source=STUB)
            pg.goto(f"http://127.0.0.1:{port}/popup.html")
            time.sleep(1.5)
            checks = {
                "status": pg.eval("document.getElementById('status').textContent"),
                "ver": pg.eval("document.getElementById('ver').textContent"),
                "shield": pg.eval("document.getElementById('shield').checked"),
                "mode": pg.eval("document.getElementById('shieldMode').value"),
                "llmBase": pg.eval("document.getElementById('llmBase').value"),
                "llmModel": pg.eval("document.getElementById('llmModel').value"),
                "llmState": pg.eval("document.getElementById('llmState').textContent"),
            }
            print(json.dumps(checks, ensure_ascii=False))
            if "已连接" not in checks["status"] or "遮住" not in checks["status"]:
                fails.append("状态没渲染出来：" + checks["status"])
            if checks["ver"] != "v4.1.0":
                fails.append("版本号不对：" + checks["ver"])
            if not checks["shield"] or checks["mode"] != "local":
                fails.append("防网暴开关状态不对")
            if checks["llmBase"] != "https://api.deepseek.com/v1" or checks["llmState"] != "已就绪":
                fails.append("大模型配置没回填")
            # 点一下防网暴开关 → 应该发 setShield 命令
            pg.eval("document.getElementById('shield').click()")
            time.sleep(0.6)
            calls = json.loads(pg.eval("JSON.stringify(window.__calls)"))
            if not any(c[2] == "setShield" for c in calls):
                fails.append("点防网暴开关没发命令：" + json.dumps(calls))
            # 获取模型
            pg.eval("document.getElementById('getModels').click()")
            time.sleep(0.8)
            n = int(pg.eval("document.querySelectorAll('#llmModels option').length") or 0)
            if n != 2:
                fails.append(f"获取模型没填进 datalist（{n} 条）")
    finally:
        srv.shutdown()
    if fails:
        print("失败：")
        for f in fails:
            print("  ✗", f)
        return 1
    print("popup OK：状态、开关、大模型配置、命令都通")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
