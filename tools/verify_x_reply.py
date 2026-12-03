"""X 回复流程回归：用 tools/x_mock.py 的页面，真跑一遍「回复 → 发送」。

    python tools/verify_x_reply.py

检查三件事：
  1. 卡片上画出了「回复」按钮（胶囊后面那个）
  2. 点它弹出的编辑框能定位到页面的回复框并把字填进去
  3. 点「发送」真的点到了页面的发送按钮（页面记录 window.__sent）

退出码 0 = 全绿。
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import http.server  # noqa: E402

import cdp  # noqa: E402
from x_mock import X_MOCK  # noqa: E402

TEXT = "你这话逻辑不通，先把数据摆出来"


def main() -> int:
    body = X_MOCK.encode("utf-8")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    content_js = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    failures: list[str] = []

    try:
        with cdp.Browser(
            port=9342,
            extra_args=[
                "--host-resolver-rules=MAP x.com 127.0.0.1",
                "--no-proxy-server",
            ],
        ) as browser:
            page = browser.new_page("about:blank")
            page.call("Page.enable")
            page.inject(content_js)
            page.goto(f"http://x.com:{port}/home")
            # boot() 要先探端口（8765/8766…），等够
            has_chip = False
            for _ in range(60):
                time.sleep(0.5)
                has_chip = bool(page.eval("!!document.querySelector('.maggot-badge .m-reply')"))
                if has_chip:
                    break
            if not has_chip:
                failures.append("卡片上没有「回复」按钮")
            else:
                page.eval("document.querySelector('.maggot-badge .m-reply').click()")
                time.sleep(0.8)
                page.eval(
                    "document.querySelector('.m-composer .m-c-text').value = "
                    + json.dumps(TEXT, ensure_ascii=False)
                )
                btn_text = page.eval("document.querySelector('.m-composer .m-send').textContent")
                if btn_text != "发送":
                    failures.append(f"按钮文案不是「发送」而是「{btn_text}」")
                page.eval("document.querySelector('.m-composer .m-send').click()")
                sent = None
                for _ in range(30):
                    time.sleep(0.3)
                    sent = page.eval("window.__sent")
                    if sent:
                        break
                if not sent:
                    msg = page.eval("(document.querySelector('.m-c-msg')||{}).textContent || ''")
                    failures.append(f"没点到发送按钮（弹层提示：{msg}）")
                elif TEXT not in sent:
                    failures.append(f"填进去的文字不对：{sent!r}")
    finally:
        server.shutdown()

    if failures:
        print("失败：")
        for f in failures:
            print("  ✗", f)
        return 1
    print("X 回复全流程 OK：定位回复框 → 粘贴 → 点发送")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
