"""极简 Chrome DevTools Protocol 客户端（纯标准库，含最小 WebSocket 实现）。

用途：自动打开 Edge、注入脚本、跑 JS、截图 —— 用来验证采集器在真实浏览器里的渲染。

    python tools/cdp.py shot --url http://127.0.0.1:8766/notifications \
        --script userscript/fuck_maggot_capture.user.js \
        --wait ".maggot-badge" --out .out/mock.png
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
)


def find_browser() -> str:
    for path in EDGE_CANDIDATES:
        if Path(path).exists():
            return path
    raise SystemExit("[!] 没找到 Edge/Chrome")


# ———————————————————————— WebSocket（够用就行）————————————————————————
class WebSocket:
    def __init__(self, url: str, timeout: float = 20.0):
        # ws://127.0.0.1:9333/devtools/page/XXXX
        rest = url.split("://", 1)[1]
        host_port, _, path = rest.partition("/")
        host, _, port = host_port.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        key = base64.b64encode(uuid.uuid4().bytes).decode()
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("WebSocket 握手失败")
            head += chunk
        if b"101" not in head.split(b"\r\n", 1)[0]:
            raise OSError(f"WebSocket 握手被拒: {head[:120]!r}")
        self._buf = head.split(b"\r\n\r\n", 1)[1]

    def send(self, text: str) -> None:
        payload = text.encode()
        header = bytearray([0x81])  # FIN + text
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = uuid.uuid4().bytes[:4]
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("连接断了")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def recv(self) -> str:
        while True:
            first, second = self._read_exact(2)
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            data = self._read_exact(length)
            if opcode == 0x8:
                raise OSError("服务端关闭了 WebSocket")
            if opcode == 0x9:  # ping → pong
                self.sock.sendall(b"\x8a\x80" + uuid.uuid4().bytes[:4])
                continue
            if opcode in (0x1, 0x0):
                return data.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# ———————————————————————— CDP ————————————————————————
class Browser:
    def __init__(
        self,
        port: int = 9333,
        profile: str | None = None,
        headless: bool = True,
        extra_args: list[str] | None = None,
    ):
        self.port = port
        self.profile = profile or tempfile.mkdtemp(prefix="maggot-cdp-")
        self.proc = None
        self.headless = headless
        self.extra_args = list(extra_args or [])

    def __enter__(self) -> "Browser":
        args = [
            find_browser(),
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self.profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--window-size=800,900",
        ]
        if self.headless:
            args.append("--headless=new")
        args.extend(self.extra_args)
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._wait_port()
        return self

    def __exit__(self, *exc) -> None:
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def _wait_port(self, seconds: float = 15) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=1):
                    return
            except OSError:
                time.sleep(0.2)
        raise OSError("CDP 端口没起来")

    def new_page(self, url: str = "about:blank") -> "Page":
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/json/new?{url}", method="PUT"
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            info = json.load(resp)
        return Page(info["webSocketDebuggerUrl"])


class Page:
    def __init__(self, ws_url: str):
        self.ws = WebSocket(ws_url)
        self._id = 0

    def call(self, method: str, **params):
        self._id += 1
        msg_id = self._id
        self.ws.send(json.dumps({"id": msg_id, "method": method, "params": params}))
        while True:
            raw = self.ws.recv()
            data = json.loads(raw)
            if data.get("id") == msg_id:
                if "error" in data:
                    raise RuntimeError(f"{method} 失败: {data['error']}")
                return data.get("result", {})

    def eval(self, expression: str):
        result = self.call(
            "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True
        )
        return result.get("result", {}).get("value")

    def inject(self, source: str) -> None:
        self.call("Page.addScriptToEvaluateOnNewDocument", source=source)

    def goto(self, url: str) -> None:
        self.call("Page.navigate", url=url)

    def wait_for(self, selector: str, seconds: float = 10) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.eval(f"!!document.querySelector({json.dumps(selector)})"):
                return True
            time.sleep(0.25)
        return False

    def screenshot(self, path: str) -> str:
        data = self.call("Page.captureScreenshot", format="png")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(base64.b64decode(data["data"]))
        return path

    def close(self) -> None:
        self.ws.close()


# ———————————————————————— CLI ————————————————————————
def main(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="用 CDP 驱动 Edge 验证采集器渲染")
    sub = parser.add_subparsers(dest="cmd", required=True)

    shot = sub.add_parser("shot", help="打开页面、注入脚本、等选择器出现、截图")
    shot.add_argument("--url", required=True)
    shot.add_argument("--script", default=None, help="要注入的 js 文件")
    shot.add_argument("--wait", default=".maggot-badge", help="等这个选择器出现")
    shot.add_argument("--out", default=".out/mock.png")
    shot.add_argument("--port", type=int, default=9333)
    shot.add_argument("--headless", action="store_true", default=True)
    shot.add_argument("--timeout", type=float, default=12)

    run = sub.add_parser("run", help="打开页面并执行一段 JS，打印结果")
    run.add_argument("--url", required=True)
    run.add_argument("--js", required=True)
    run.add_argument("--port", type=int, default=9333)

    args = parser.parse_args(argv)

    with Browser(port=args.port, headless=True) as browser:
        page = browser.new_page("about:blank")
        try:
            if args.cmd == "shot":
                if args.script:
                    page.call("Page.enable")
                    page.inject(Path(args.script).read_text(encoding="utf-8"))
                page.goto(args.url)
                found = page.wait_for(args.wait, args.timeout)
                time.sleep(0.6)
                path = page.screenshot(args.out)
                print(f"[{'ok' if found else '等待超时'}] {path}")
                print("badges =", page.eval("document.querySelectorAll('.maggot-badge').length"))
                return 0 if found else 1
            page.goto(args.url)
            time.sleep(1.5)
            print(page.eval(args.js))
            return 0
        finally:
            page.close()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
