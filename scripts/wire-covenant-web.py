#!/usr/bin/env python3
"""把 mountCovenant() 接到各应用的前端入口（main.tsx）。

为什么是纯函数调用而不是 React 组件：
packages/covenant 被 15 个应用共用，如果它 import react，
各应用会解析出**不同的 React 副本** → 两份实例 → 白屏。
纯 DOM 版本没有这个问题，接入方也只需要调一次函数。

用法：
    python scripts/wire-covenant-web.py
    python scripts/wire-covenant-web.py node todo
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_DIR = ROOT / "apps"

DEFAULT_APPS = [
    "hub", "store", "translater", "zip", "drop", "player", "photo", "rename",
    "downloader", "node", "tools", "desk", "dock", "island", "todo",
]

IMPORT_LINE = 'import { mountCovenant } from "../../../packages/covenant/Covenant";'
CSS_LINE = 'import "../../../packages/covenant/covenant.css";'
CALL_LINE = "void mountCovenant();"

# 旧版（React 版）留下的痕迹，需要清掉
LEGACY_IMPORT = re.compile(r'^import \{ CovenantGate \} from "\.\./\.\./\.\./packages/covenant/Covenant";\n', re.M)
LEGACY_JSX = re.compile(r'\n\s*<CovenantGate />\s*(?=\n)')


def patch(app: Path) -> str:
    p = app / "src" / "main.tsx"
    if not p.exists():
        return "!! 没有 main.tsx"
    s = p.read_text(encoding="utf-8")
    notes: list[str] = []

    # 清掉旧版接入
    if LEGACY_IMPORT.search(s):
        s = LEGACY_IMPORT.sub("", s)
        notes.append("清掉旧 import")
    if LEGACY_JSX.search(s):
        s = LEGACY_JSX.sub("", s)
        notes.append("清掉旧 JSX")

    if "mountCovenant" not in s:
        # import：放在最后一个 import 之后
        lines = s.split("\n")
        idxs = [i for i, ln in enumerate(lines) if ln.startswith("import ")]
        insert_at = (max(idxs) + 1) if idxs else 0
        lines.insert(insert_at, IMPORT_LINE)
        if "covenant.css" not in s:
            lines.insert(insert_at + 1, CSS_LINE)
        s = "\n".join(lines)
        notes.append("import 已加")

        # 调用：追加到文件末尾（render(...) 的 `);` 之后）
        m = re.search(r"\n\);\s*$", s)
        if not m:
            return "!! 找不到 render 结尾"
        s = s[: m.end()] + "\n\n// 年度整活契约：用满 3 次才问，浏览器预览下自动跳过\nvoid mountCovenant();\n" + s[m.end() :]
        notes.append("调用已加")

    p.write_text(s, encoding="utf-8")
    return " / ".join(notes) or "已接过"


def main() -> None:
    targets = sys.argv[1:] or DEFAULT_APPS
    for name in targets:
        app = APPS_DIR / name
        if not app.exists():
            print(f"{name:12} !! 目录不存在")
            continue
        try:
            print(f"{name:12} {patch(app)}")
        except Exception as e:  # noqa: BLE001
            print(f"{name:12} !! {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
