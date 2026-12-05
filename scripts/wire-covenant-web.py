#!/usr/bin/env python3
"""把 CovenantGate 接到各应用的前端入口（main.tsx）。

为什么挂在 main.tsx 而不是 App.tsx：
弹窗是 position: fixed 的浮层，不依赖 App 的 JSX 结构。
各应用的 App 根元素千差万别（有的 return 在 45 行、有的在 445 行），
但入口文件是同一个模子倒出来的，改这里最稳。

用法：
    python scripts/wire-covenant-web.py
    python scripts/wire-covenant-web.py todo zip
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_DIR = ROOT / "apps"

DEFAULT_APPS = [
    "store", "translater", "zip", "drop", "player", "photo", "rename",
    "downloader", "node", "tools", "desk", "dock", "island", "todo",
]

IMPORT_BLOCK = """
import { CovenantGate } from "../../../packages/covenant/Covenant";
import "../../../packages/covenant/covenant.css";
"""


def patch(app: Path) -> str:
    p = app / "src" / "main.tsx"
    if not p.exists():
        return "!! 没有 main.tsx"
    s = p.read_text(encoding="utf-8")
    notes: list[str] = []

    if "CovenantGate" not in s:
        # 1. import：插在最后一个 import 之后
        lines = s.split("\n")
        last_import = max(i for i, ln in enumerate(lines) if ln.startswith("import "))
        lines.insert(last_import + 1, IMPORT_BLOCK.rstrip("\n"))
        s = "\n".join(lines)
        notes.append("import 已加")

        # 2. 渲染：<App /> 之后挂一个兄弟节点
        marker = "<App />"
        idx = s.find(marker)
        if idx < 0:
            return "!! 渲染里找不到 <App />"
        s = s[: idx + len(marker)] + "\n    <CovenantGate />" + s[idx + len(marker) :]
        notes.append("组件已挂")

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
