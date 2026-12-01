"""把扩展按「外部扩展」方式装进 Edge（写注册表，不点任何按钮）。

原理：Chromium 支持从注册表读外部扩展
    HKCU\\Software\\Microsoft\\Edge\\Extensions\\<扩展ID>
        path    = 本地 .crx 路径
        version = 版本号
下次启动 Edge 时会静默安装（可能弹一次「已添加扩展」）。
扩展 ID = SHA-256(公钥 SPKI DER) 前 16 字节，每个 nibble 映射到 a-p。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


# ———————— 最小 DER 解析：从 .pem 里掏出 RSA 的 n / e ————————
def _tlv(data: bytes, pos: int) -> tuple[int, int, int]:
    """返回 (tag, value_start, value_end)。"""
    tag = data[pos]
    pos += 1
    length = data[pos]
    pos += 1
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[pos : pos + count], "big")
        pos += count
    return tag, pos, pos + length


def _children(data: bytes, start: int, end: int) -> list[tuple[int, int, int]]:
    out = []
    pos = start
    while pos < end:
        tag, s, e = _tlv(data, pos)
        out.append((tag, s, e))
        pos = e
    return out


def _int_bytes(data: bytes, start: int, end: int) -> bytes:
    """去掉 DER INTEGER 的正负号填充 0x00，得到裸字节。"""
    raw = data[start:end]
    return raw.lstrip(b"\x00") or b"\x00"


def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _der_int(raw: bytes) -> bytes:
    if raw[0] & 0x80:
        raw = b"\x00" + raw
    return b"\x02" + _der_len(len(raw)) + raw


def _der_seq(body: bytes) -> bytes:
    return b"\x30" + _der_len(len(body)) + body


def public_key_from_pem(pem_path: Path) -> bytes:
    text = pem_path.read_text(encoding="ascii")
    body = "".join(
        line for line in text.splitlines() if line and not line.startswith("-----")
    )
    import base64

    der = base64.b64decode(body)
    # PKCS#8 → OCTET STRING 里是 PKCS#1
    _, s, e = _tlv(der, 0)
    items = _children(der, s, e)
    outer = der[items[2][1] : items[2][2]]  # OCTET STRING 内容
    _, s2, e2 = _tlv(outer, 0)
    rsa = _children(outer, s2, e2)
    n = _int_bytes(outer, rsa[1][1], rsa[1][2])
    exp = _int_bytes(outer, rsa[2][1], rsa[2][2])

    alg = _der_seq(b"\x06\x09\x2a\x86\x48\x86\xf7\x0d\x01\x01\x01\x05\x00")
    pub = _der_seq(_der_int(n) + _der_int(exp))
    bit_string = b"\x03" + _der_len(len(pub) + 1) + b"\x00" + pub
    return _der_seq(alg + bit_string)


def extension_id(spki_der: bytes) -> str:
    digest = hashlib.sha256(spki_der).hexdigest()[:32]
    return "".join(chr(ord("a") + int(ch, 16)) for ch in digest)


# ———————— 安装 ————————
def install(crx: Path, pem: Path, version: str) -> str:
    ext_id = extension_id(public_key_from_pem(pem))
    key = rf"Software\Microsoft\Edge\Extensions\{ext_id}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
        winreg.SetValueEx(handle, "path", 0, winreg.REG_SZ, str(crx))
        winreg.SetValueEx(handle, "version", 0, winreg.REG_SZ, version)
    return ext_id


def main() -> int:
    base = Path(os.path.expandvars(r"%LOCALAPPDATA%")) / "fuck_maggot"
    crx, pem = base / "edge-ext.crx", base / "edge-ext.pem"
    if not crx.exists() or not pem.exists():
        print("[!] 还没打包，先跑：msedge --pack-extension=<edge-ext 目录>")
        return 1

    manifest = json.loads((base / "edge-ext" / "manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]

    ext_id = install(crx, pem, version)
    print(f"[ok] 已写入注册表：HKCU\\Software\\Microsoft\\Edge\\Extensions\\{ext_id}")
    print(f"     path = {crx}")
    print(f"     version = {version}")
    print()
    print("现在**重启 Edge**（完全退出再打开），扩展会自动装上。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
