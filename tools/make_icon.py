"""生成 assets/maggot.ico（纯标准库，无 Pillow）。

图形：一个红色「禁止」符号（圆环 + 斜杠）——正好对应这个工具干的事。
多尺寸 16/32/48/64，PNG 压缩，支持透明背景。
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

RED = (229, 72, 77)  # #e5484d


def _inside_ring(x: float, y: float, size: int) -> float:
    """返回 0..1 的覆盖率权重（做 4x4 超采样，边缘才不锯齿）。"""
    c = size / 2
    r = math.hypot(x - c, y - c) / (size / 2)
    return 1.0 if 0.70 <= r <= 0.96 else 0.0


def _inside_slash(x: float, y: float, size: int) -> float:
    c = size / 2
    # 45° 斜杠：|x - y| 距离中心线的垂直距离
    dx = (x - c) - (y - c)
    dist = abs(dx) / math.sqrt(2)
    if dist > size * 0.085:
        return 0.0
    # 只画在圆环内部
    r = math.hypot(x - c, y - c) / (size / 2)
    return 1.0 if r <= 0.72 else 0.0


def render(size: int) -> bytes:
    """返回 RGBA 像素（top-down）。"""
    ss = 4  # 超采样
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            acc = 0.0
            for sy in range(ss):
                for sx in range(ss):
                    x = px + (sx + 0.5) / ss
                    y = py + (sy + 0.5) / ss
                    acc += max(_inside_ring(x, y, size), _inside_slash(x, y, size))
            alpha = int(round(255 * acc / (ss * ss)))
            row += bytes((RED[0], RED[1], RED[2], alpha))
        rows.append(bytes(row))
    return b"".join(rows)


def png(size: int) -> bytes:
    raw = render(size)
    # 每行前面加 filter=0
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


def write_ico(path: Path, sizes: tuple[int, ...] = (16, 32, 48, 64)) -> Path:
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
    out = write_ico(Path(__file__).resolve().parents[1] / "assets" / "maggot.ico")
    print(f"[ok] {out}  {out.stat().st_size} bytes")
