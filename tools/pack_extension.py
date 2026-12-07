"""把 extension/ 重新打包成 extension.zip（内部路径带 extension/ 前缀，跟旧包一致）。"""
import zipfile
from pathlib import Path

root = Path("extension")
files = sorted(p for p in root.iterdir() if p.is_file())
with zipfile.ZipFile("extension.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("extension/", "")
    for path in files:
        z.write(path, f"extension/{path.name}")
print("打包", len(files), "个文件 ->", Path("extension.zip").stat().st_size, "bytes")
for p in files:
    print("  ", p.name, p.stat().st_size)
