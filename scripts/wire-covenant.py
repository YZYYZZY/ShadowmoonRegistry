#!/usr/bin/env python3
"""把年度整活契约接到各应用的 Rust 侧（Cargo 依赖 + 命令定义 + handler 注册）。

只改后端的三个位置，前端入口结构各异，交给人工/后续脚本。
脚本幂等：已经接过的应用会被跳过。

用法：
    python scripts/wire-covenant.py            # 全部
    python scripts/wire-covenant.py todo zip   # 指定几个
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_DIR = ROOT / "apps"

DEFAULT_APPS = [
    "store", "translater", "zip", "drop", "player", "photo", "rename",
    "downloader", "node", "tools", "desk", "dock", "island", "todo",
]

DEP_LINE = 'shadowmoon-covenant = { path = "../../../packages/covenant-rs" }'

COMMANDS = """/* ---------------- 年度整活契约 ---------------- */
// 状态存在 %LOCALAPPDATA%\\Shadowmoon\\covenant.json，15 个应用共用一份。
// crate 零依赖，这里用一个 view 结构补上 serde 序列化。

#[derive(serde::Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CovenantView {
    launches: u32,
    answered: bool,
    accepted: bool,
    never_ask: bool,
    should_ask: bool,
    first_seen: String,
}

impl From<shadowmoon_covenant::Covenant> for CovenantView {
    fn from(c: shadowmoon_covenant::Covenant) -> Self {
        Self {
            launches: c.launches,
            answered: c.answered,
            accepted: c.accepted,
            never_ask: c.never_ask,
            should_ask: c.should_ask(),
            first_seen: c.first_seen,
        }
    }
}

#[tauri::command]
fn covenant_launch() -> CovenantView {
    shadowmoon_covenant::bump_launch().into()
}

#[tauri::command]
fn covenant_answer(accepted: bool, never: bool) -> CovenantView {
    shadowmoon_covenant::answer(accepted, never).into()
}

"""


def patch_cargo(app: Path) -> str:
    p = app / "src-tauri" / "Cargo.toml"
    s = p.read_text(encoding="utf-8")
    if "shadowmoon-covenant" in s:
        return "依赖已有"
    if "\n[dependencies]\n" not in s:
        return "!! 找不到 [dependencies]"
    # 插在 [dependencies] 段的最后一行之后（段内第一条空行之前）
    m = re.search(r"\n\[dependencies\]\n((?:.|\n)*?)(\n\[|\Z)", s)
    block = m.group(1)
    s = s[: m.start(1)] + block.rstrip("\n") + "\n" + DEP_LINE + "\n" + s[m.end(1) :]
    p.write_text(s, encoding="utf-8")
    return "依赖已加"


def patch_lib(app: Path) -> str:
    p = app / "src-tauri" / "src" / "lib.rs"
    s = p.read_text(encoding="utf-8")
    notes: list[str] = []

    # 1. 命令定义（插在 run 及其属性之前）
    if "covenant_launch" not in s:
        m = re.search(r"(#\[cfg_attr\(mobile[^\n]*\n)?pub fn run\(", s)
        if not m:
            return "!! 找不到 pub fn run("
        s = s[: m.start()] + COMMANDS + s[m.start() :]
        notes.append("命令已插入")

    # 2. handler 注册
    if not re.search(r"generate_handler!\s*\[[^\]]*covenant_launch", s, re.S):
        m = re.search(r"(generate_handler!\s*\[)([^\]]*?)(\s*\])", s, re.S)
        if not m:
            return "!! 找不到 generate_handler!"
        body = m.group(2).rstrip()
        if not body.endswith(","):
            body += ","
        body += "\n            covenant_launch,\n            covenant_answer\n        "
        s = s[: m.start(2)] + body + s[m.end(2) :]
        notes.append("handler 已注册")

    p.write_text(s, encoding="utf-8")
    return " / ".join(notes) or "无需改动"


def main() -> None:
    targets = sys.argv[1:] or DEFAULT_APPS
    for name in targets:
        app = APPS_DIR / name
        if not (app / "src-tauri").exists():
            print(f"{name:12} !! 目录不存在")
            continue
        try:
            a = patch_cargo(app)
            b = patch_lib(app)
            print(f"{name:12} {a} | {b}")
        except Exception as e:  # noqa: BLE001
            print(f"{name:12} !! {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
