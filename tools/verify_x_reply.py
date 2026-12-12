"""X 回复流程回归：用 tools/x_mock.py 的页面，真跑一遍「回复 → 发送」。

    python tools/verify_x_reply.py

检查：
  1. 卡片上画出了「回复」按钮，弹层主按钮写着「发送」
  2. 第一条推文：点回复 → 挂出编辑框 → 粘贴 → 点发送（页面记录到文字）
  3. 第二条推文：回复框本来就开着 → **不应该再点 reply**（真站会把框收起来）
     → 直接用它 → 粘贴 → 发送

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
from x_mock import X_MOCK, X_THREAD  # noqa: E402

TEXT1 = "你这话逻辑不通，先把数据摆出来"
TEXT2 = "第二条也验一遍粘贴"

PAGE = X_MOCK.replace("</body></html>", X_THREAD + "</body></html>")


def chip_click(page, index: int) -> None:
    page.eval(
        "document.querySelectorAll('.maggot-badge .m-reply')[%d].click()" % index
    )


def fill(page, text: str) -> None:
    time.sleep(0.6)
    page.eval(
        "document.querySelector('.m-composer .m-c-text').value = "
        + json.dumps(text, ensure_ascii=False)
    )


def send(page) -> None:
    page.eval("document.querySelector('.m-composer .m-send').click()")


def wait_value(page, expr: str, seconds: float = 12.0):
    end = time.time() + seconds
    while time.time() < end:
        value = page.eval(expr)
        if value:
            return value
        time.sleep(0.3)
    return None


def main() -> int:
    body = PAGE.encode("utf-8")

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
            port=9343,
            extra_args=[
                "--host-resolver-rules=MAP x.com 127.0.0.1",
                "--no-proxy-server",
            ],
        ) as browser:
            page = browser.new_page("about:blank")
            page.call("Page.enable")
            page.inject(content_js)
            page.goto(f"http://x.com:{port}/home")

            chips = 0
            for _ in range(80):
                time.sleep(0.5)
                chips = int(page.eval("document.querySelectorAll('.maggot-badge .m-reply').length") or 0)
                if chips >= 2:
                    break
            if chips < 2:
                failures.append(f"卡片上只有 {chips} 个「回复」按钮")
            else:
                # —— 第一条：点回复 → 粘贴 → 发送 ——
                chip_click(page, 0)
                fill(page, TEXT1)
                label = page.eval("document.querySelector('.m-composer .m-send').textContent")
                if label != "发送":
                    failures.append(f"按钮文案不是「发送」而是「{label}」")
                send(page)
                sent = wait_value(page, "window.__sent")
                if not sent:
                    msg = page.eval("(document.querySelector('.m-c-msg')||{}).textContent || ''")
                    failures.append(f"第一条没发出去（提示：{msg}）")
                elif TEXT1 not in sent:
                    failures.append(f"第一条文字不对：{sent!r}")

                clicks_before = int(page.eval("window.__replyClicks") or 0)
                # —— 第二条：回复框已开着 ——
                page.eval("document.querySelectorAll('.maggot-badge .m-reply')[1].click()")
                fill(page, TEXT2)
                send(page)
                sent2 = wait_value(page, "window.__sent2")
                clicks_after = int(page.eval("window.__replyClicks") or 0)
                if not sent2:
                    msg = page.eval("(document.querySelector('.m-c-msg')||{}).textContent || ''")
                    failures.append(f"第二条没发出去（提示：{msg}）")
                elif TEXT2 not in sent2:
                    failures.append(f"第二条文字不对：{sent2!r}")
                if clicks_after != clicks_before:
                    failures.append(
                        f"第二条回复框已经开着，却又点了 reply（点击次数 {clicks_before}→{clicks_after}）"
                    )

                # —— 上下文：攻击时要把父推文 / 主帖一起给 AI ——
                idx = page.eval(
                    """(function(){
                      var d = window.__maggotDebug();
                      for (var i = 0; i < d.rows.length; i += 1) {
                        if ((d.rows[i].text || '').indexOf('敌方') >= 0) return i;
                      }
                      return -1;
                    })()"""
                )
                if idx is None or int(idx) < 0:
                    failures.append("找不到「敌方」那张卡片，没法验上下文")
                else:
                    ctx = page.eval(f"window.__maggotThreadContext({int(idx)})") or ""
                    for need, why in (
                        ("生理上改不了吧", "父推文没进上下文"),
                        ("跨性别女性就是女性", "主帖没进上下文"),
                        ("父推文", "没标出父推文角色"),
                    ):
                        if need not in ctx:
                            failures.append(f"{why}：{ctx!r}")
    finally:
        server.shutdown()

    if failures:
        print("失败：")
        for f in failures:
            print("  ✗", f)
        return 1
    print("X 回复全流程 OK：点开回复框 → 粘贴 → 点发送；已开着的框不会再点一次")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
