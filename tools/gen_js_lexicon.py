"""把 Python 词表导出成 JS，嵌进油猴脚本（让脚本能完全脱离本机软件工作）。

Python 那份是唯一真相来源；这个脚本把它变成 `const LEXICON = [...]` 写进
userscript/fuck_maggot_capture.user.js 的标记块里。

改完词表一定要重跑一次：
    python tools/gen_js_lexicon.py
测试会检查两边是否一致（tests/test_js_lexicon.py）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fuck_maggot.classify import DEFAULT_WEIGHTS  # noqa: E402
from fuck_maggot.lexicon import (  # noqa: E402
    CATEGORY_LABELS,
    DEFAULT_ENTRIES,
    LABEL_ORDER,
    label_of,
    parse_entries,
)

TARGET = ROOT / "userscript" / "fuck_maggot_capture.user.js"
START = "// ==MAGGOT-LEXICON-START=="
END = "// ==MAGGOT-LEXICON-END=="


def js(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def build_block() -> str:
    entries, _warnings = parse_entries(DEFAULT_ENTRIES)
    rows = []
    for entry in entries:
        rows.append(
            {
                "i": entry.id,
                "c": entry.category,
                "t": entry.tier,
                "k": entry.kind,
                "p": entry.pattern,
                "w": round(float(entry.weight), 2),
                "l": label_of(entry) or "",
            }
        )
    lines = [START]
    lines.append("// 这段由 tools/gen_js_lexicon.py 自动生成，别手改；改词表后重跑它。")
    lines.append(f"// 共 {len(rows)} 条")
    lines.append("const LEXICON = [")
    for row in rows:
        lines.append("  " + js(row) + ",")
    lines.append("];")
    lines.append("const LEX_LABELS = " + js(list(LABEL_ORDER)) + ";")
    lines.append("const LEX_CATEGORIES = " + js(dict(CATEGORY_LABELS)) + ";")
    lines.append(
        "const LEX_WEIGHTS = "
        + js({key: float(value) for key, value in DEFAULT_WEIGHTS.items()})
        + ";"
    )
    lines.append(END)
    return "\n".join(lines)


def main() -> int:
    text = TARGET.read_text(encoding="utf-8")
    if START not in text or END not in text:
        print(f"[!] 脚本里找不到标记块 {START} … {END}")
        return 1
    head, _, rest = text.partition(START)
    _, _, tail = rest.partition(END)
    block = build_block()
    TARGET.write_text(head + block + tail, encoding="utf-8")
    count = block.count("\n  {")
    print(f"[ok] 已写入 {count} 条词条 → {TARGET.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
