#!/usr/bin/env python3
"""发布一个应用到 GitHub Releases，并更新官网版本清单。

用法：
    python scripts/release.py note
    python scripts/release.py node --notes "自定义更新说明"
    python scripts/release.py note --skip-build   # 已经打包过

它做的事：
  1. 校验安装包存在（src-tauri/target/release/bundle/nsis/*.exe）
  2. 建 tag（若不存在）、推到 origin
  3. 建 GitHub Release、上传安装包
  4. 改 shadowmoon_web/public/releases.json 的 published / download / size

不做的：不打包（那是 `npm run tauri build`）、不部署官网（那条命令单独跑）。

为什么要脚本：这套流程踩过五个坑（SHA-256 仓库、safe-delete、schannel 吊销检查、
master/main 分支、curl 到 GitHub 的 SSL），手敲一次忘一次。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS = ROOT / "apps"
WEB = ROOT.parent / "shadowmoon_web"

REPO_MAP = {
    "hub": "ShadowmoonHub", "store": "ShadowmoonStore", "translater": "ShadowmoonTranslater",
    "zip": "ShadowmoonZip", "drop": "ShadowmoonDrop", "player": "ShadowmoonPlayer",
    "photo": "ShadowmoonPhoto", "rename": "ShadowmoonRename", "downloader": "ShadowmoonDownloader",
    "node": "ShadowmoonNode", "tools": "ShadowmoonTools", "desk": "ShadowmoonDesk",
    "dock": "ShadowmoonDock", "island": "ShadowmoonIsland", "todo": "ShadowmoonTodo",
    "note": "ShadowmoonNote",
    "games": "ShadowmoonGames", "boost": "ShadowmoonBoost", "snap": "ShadowmoonSnap",
}


def sh(cmd: list[str], cwd: Path, env_extra: dict | None = None) -> str:
    env = {**__import__("os").environ, "GIT_SSL_NO_VERIFY": "1"}
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=env, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} 失败:\n{r.stdout}\n{r.stderr}")
    return r.stdout


def gh_token() -> str:
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True, text=True,
    ).stdout
    for line in out.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise RuntimeError("拿不到 GitHub 凭据（git credential 为空）")


def api(url: str, token: str, data: dict | None = None) -> dict:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "shadowmoon-release",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    body = json.dumps(data).encode() if data else None
    if body:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
    return json.loads(urllib.request.urlopen(req, timeout=60).read())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("app", help="应用 id，如 note / node")
    ap.add_argument("--notes", default="", help="更新说明（Markdown）")
    ap.add_argument("--skip-build", action="store_true", help="跳过安装包检查")
    args = ap.parse_args()

    app = args.app
    if app not in REPO_MAP:
        print(f"未知应用 {app}；已知：{', '.join(REPO_MAP)}")
        return 1

    app_dir = APPS / app
    repo = REPO_MAP[app]

    # 版本号：以 package.json 为准（Cargo.toml / tauri.conf 应与之一致）
    pkg = json.loads((app_dir / "package.json").read_text(encoding="utf-8"))
    version = pkg["version"]
    tag = f"v{version}"

    # 安装包
    bundle = app_dir / "src-tauri" / "target" / "release" / "bundle" / "nsis"
    exes = sorted(bundle.glob("*.exe")) if bundle.exists() else []
    # bundle 目录会累积历史版本的安装包（0.1.0、0.3.0 并排躺着）。
    # 绝不能拿 sorted()[0] —— 字母序下 0.1.0 永远排在 0.3.0 前面，
    # 结果就是「发 0.3.0 却上传了 0.1.0 的包」。按版本号精确匹配。
    exes = [p for p in exes if f"_{version}_" in p.name]
    if not exes and not args.skip_build:
        print(f"没找到 {version} 的安装包：{bundle}\n先跑 `cd apps/{app} && npm run tauri build`")
        return 1
    exe = max(exes, key=lambda p: p.stat().st_mtime) if exes else None

    print(f"应用 {app} · 版本 {version} · 仓库 {repo}")
    if exe:
        print(f"安装包 {exe.name} · {exe.stat().st_size / 1024 / 1024:.1f} MB")

    # tag
    tags = sh(["git", "tag", "-l"], app_dir)
    if tag not in tags.split():
        sh(["git", "tag", "-a", tag, "-m", f"{app} {version}"], app_dir)
        print(f"tag {tag} 已建")

    # 推 tag：失败不阻塞。
    # GitHub 建 release 时会按 tag_name 自动创建 tag（target_commitish 默认用默认分支的 HEAD），
    # 而且 git push 走代理常被 502 掐掉，API 却通——没必要因为它卡住整个发布。
    try:
        sh(["git", "push", "origin", tag], app_dir)
        print(f"tag {tag} 已推送")
    except RuntimeError as e:
        print(f"⚠️ tag 推送失败（将继续用 API 建 release）: {str(e).splitlines()[-1][:80]}")

    # release
    token = gh_token()
    try:
        rel = api(f"https://api.github.com/repos/YZYYZZY/{repo}/releases/tags/{tag}", token)
        print(f"release {tag} 已存在，跳过创建")
    except Exception:
        notes = args.notes or f"Shadowmoon {app} {version}"
        rel = api(
            f"https://api.github.com/repos/YZYYZZY/{repo}/releases",
            token,
            {
                "tag_name": tag,
                "name": f"Shadowmoon {app} {version}",
                "body": notes,
                "draft": False,
                # 0.x 一律标预览版：告诉用户"能用但会变"
                "prerelease": version.startswith("0."),
            },
        )
        print(f"release 已建 {rel['html_url']}")

    # 上传资产
    if exe:
        asset_name = exe.name.replace(" ", "-")
        up = rel["upload_url"].split("{")[0] + "?name=" + urllib.parse.quote(asset_name)
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "shadowmoon-release",
            "Content-Type": "application/octet-stream",
        }
        req = urllib.request.Request(up, data=exe.read_bytes(), headers=headers, method="POST")
        try:
            a = json.loads(urllib.request.urlopen(req, timeout=300).read())
            download = a["browser_download_url"]
            size = a["size"]
            print(f"资产已上传 {a['name']}")
        except urllib.error.HTTPError as e:
            if e.code == 422:  # 已存在同名资产
                raise RuntimeError("同名资产已存在；先删掉旧资产或换个版本号") from e
            raise
    else:
        download = ""
        size = 0

    # 更新官网清单
    if WEB.exists() and download:
        rj = WEB / "public" / "releases.json"
        data = json.loads(rj.read_text(encoding="utf-8"))
        entry = data["apps"].get(app)
        if entry:
            entry.update({
                "published": True,
                "download": download,
                "size": size,
                "version": version,
                "publishedAt": __import__("datetime").date.today().isoformat(),
                "notes": args.notes.split("\n")[0][:80] if args.notes else "",
            })
            rj.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"releases.json 已更新（{app} 标记为已发布）")

    print("\n完成。部署官网：")
    print(f"  cd {WEB} && npx wrangler pages deploy public --project-name shadowmoon-web --branch main")
    return 0


if __name__ == "__main__":
    sys.exit(main())
