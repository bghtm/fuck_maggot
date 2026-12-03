"""生成应用图标（纯标准库，无 Pillow）。

图形：深蓝圆角底 + 一条奶油色的蛆（横向、带分节）+ 左边三道薄荷色速度线
（扫过去的感觉）+ 两点扬尘。先画 4 倍分辨率再降采样，16px 也不糊。
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

# —— 配色 ——
BG_TOP = (32, 45, 78)       # #202d4e
BG_BOTTOM = (12, 17, 30)    # #0c111e
BODY = (250, 241, 217)
BODY_DARK = (223, 203, 160)
HEAD = (253, 246, 228)
EYE = (22, 28, 42)
MINT = (86, 224, 167)

SS = 4  # 超采样倍数


def _lerp(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


class Canvas:
    def __init__(self, size: int) -> None:
        self.n = size * SS
        self.tile = bytearray(self.n * self.n)
        self.body = bytearray(self.n * self.n)
        self.dark = bytearray(self.n * self.n)
        self.head = bytearray(self.n * self.n)
        self.eye = bytearray(self.n * self.n)
        self.mint = bytearray(self.n * self.n)

    # —— 画基本形 ——
    def paint_tile(self, margin: float, radius: float) -> None:
        n = self.n
        lo, hi = margin * n, (1 - margin) * n
        r = radius * n
        for y in range(int(lo), min(n, int(hi) + 1)):
            for x in range(int(lo), min(n, int(hi) + 1)):
                cx = min(max(x, lo + r), hi - r)
                cy = min(max(y, lo + r), hi - r)
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    self.tile[y * n + x] = 1

    def paint_disc(self, mask: bytearray, cx: float, cy: float, r: float) -> None:
        n = self.n
        cx, cy, r = cx * n, cy * n, r * n
        x0, x1 = max(0, int(cx - r)), min(n - 1, int(cx + r) + 1)
        y0, y1 = max(0, int(cy - r)), min(n - 1, int(cy + r) + 1)
        r2 = r * r
        for y in range(y0, y1 + 1):
            dy2 = (y - cy) ** 2
            if dy2 > r2:
                continue
            span = math.sqrt(r2 - dy2)
            xs = max(x0, int(cx - span))
            xe = min(x1, int(cx + span))
            row = y * n
            for x in range(xs, xe + 1):
                mask[row + x] = 1

    def paint_bar(self, mask: bytearray, x0: float, y0: float, x1: float, y1: float,
                  width: float) -> None:
        """一段粗线段（两头圆）。"""
        steps = max(2, int(math.hypot(x1 - x0, y1 - y0) * 90))
        for i in range(steps + 1):
            t = i / steps
            self.paint_disc(mask, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, width / 2)

    # —— 出图 ——
    def render(self) -> bytes:
        n = self.n
        out = bytearray()
        for py in range(n // SS):
            for px in range(n // SS):
                ar = ag = ab = aa = 0
                for sy in range(SS):
                    row = (py * SS + sy) * n
                    for sx in range(SS):
                        i = row + px * SS + sx
                        if not self.tile[i]:
                            continue
                        t = (py * SS + sy) / n
                        r, g, b = _lerp(BG_TOP, BG_BOTTOM, (t - 0.02) / 0.96)
                        if self.mint[i]:
                            r, g, b = _lerp((r, g, b), MINT, 0.9)
                        if self.body[i]:
                            r, g, b = BODY
                        if self.dark[i]:
                            r, g, b = BODY_DARK
                        if self.head[i]:
                            r, g, b = HEAD
                        if self.eye[i]:
                            r, g, b = EYE
                        ar += r * 255
                        ag += g * 255
                        ab += b * 255
                        aa += 255
                if aa == 0:
                    out += b"\x00\x00\x00\x00"
                else:
                    out += bytes((ar // aa, ag // aa, ab // aa, aa // (SS * SS)))
        return bytes(out)


def render(size: int) -> bytes:
    c = Canvas(size)
    c.paint_tile(margin=0.015, radius=0.235)

    # 1) 左边两道速度线（扫过去的动感）
    for y, length, w in ((0.47, 0.095, 0.040), (0.60, 0.125, 0.044)):
        c.paint_bar(c.mint, 0.070, y, 0.070 + length, y, w)

    # 2) 蛆身：沿着轻微起伏的曲线叠一串圆
    steps = 72
    for i in range(steps + 1):
        t = i / steps
        x = 0.205 + 0.585 * t
        y = 0.535 + 0.032 * math.sin(2 * math.pi * t - 0.8)
        # 尾部收细
        taper = 0.78 + 0.22 * min(1.0, t / 0.20)
        c.paint_disc(c.body, x, y, 0.108 * taper)

    # 3) 分节：三道细的深色横带（画在身体上）
    for t in (0.33, 0.49, 0.65):
        x = 0.205 + 0.585 * t
        y = 0.535 + 0.032 * math.sin(2 * math.pi * t - 0.8)
        c.paint_bar(c.dark, x, y - 0.086, x, y + 0.086, 0.026)

    # 4) 头 + 眼睛
    hx = 0.205 + 0.585
    hy = 0.535 + 0.032 * math.sin(2 * math.pi - 0.8)
    c.paint_disc(c.head, hx, hy, 0.126)
    c.paint_disc(c.eye, hx + 0.024, hy - 0.018, 0.030)

    # 5) 扬尘：头下方一点
    c.paint_disc(c.mint, 0.78, 0.755, 0.022)

    return c.render()


def png(size: int) -> bytes:
    raw = render(size)
    scan = b"".join(b"\x00" + raw[i * size * 4 : (i + 1) * size * 4] for i in range(size))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(scan, 9))
        + chunk(b"IEND", b"")
    )


def write_ico(path: Path, sizes: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)) -> Path:
    images = [png(s) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = b""
    for size, data in zip(sizes, images):
        entries += struct.pack(
            "<BBBBHHII",
            size if size < 256 else 0,
            size if size < 256 else 0,
            0,
            0,
            1,
            32,
            len(data),
            offset,
        )
        offset += len(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + entries + b"".join(images))
    return path


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    if "--preview" in sys.argv:
        size = int(sys.argv[sys.argv.index("--preview") + 1]) if len(sys.argv) > 2 else 256
        out = root / ".tmp-icon.png"
        out.write_bytes(png(size))
        print(f"[ok] {out} ({size}px)")
    else:
        out = write_ico(root / "assets" / "maggot.ico")
        print(f"[ok] {out}  {out.stat().st_size} bytes")
