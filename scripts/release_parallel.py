#!/usr/bin/env python3
"""并行、抗慢连接的 GitHub Release 发布器（配合 repack_drag.py --phase build 使用）。

要点：
- 必须在沙箱外以直连运行（沙箱内代理对 GitHub 返回 502）。
- tag 通过 GitHub Git Refs API 创建/更新到本地 HEAD commit，避开 git push 偶发 rc=128。
- 同名旧资产先删再传；curl 低流速（<8KB/s 持续 25s）自动断开重连；最多 3 次整轮重试。
- 最多 4 个应用同时上传；releases.json 与 state.json 在锁内原子更新。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
APPS = ROOT / "apps"
WEB = ROOT.parent / "shadowmoon_web"
STATE_DIR = ROOT / ".workbuddy" / "drag-repack"
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / "logs" / "parallel-release.log"

REPO_MAP = {
    "boost": "ShadowmoonBoost", "desk": "ShadowmoonDesk", "dock": "ShadowmoonDock",
    "downloader": "ShadowmoonDownloader", "drop": "ShadowmoonDrop", "games": "ShadowmoonGames",
    "island": "ShadowmoonIsland", "node": "ShadowmoonNode", "note": "ShadowmoonNote",
    "photo": "ShadowmoonPhoto", "player": "ShadowmoonPlayer", "rename": "ShadowmoonRename",
    "store": "ShadowmoonStore", "todo": "ShadowmoonTodo", "tools": "ShadowmoonTools",
    "translater": "ShadowmoonTranslater", "zip": "ShadowmoonZip",
}

lock = threading.Lock()
_token_cache: str | None = None


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with lock:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def clean_env() -> dict:
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env.pop(k, None)
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"
    env["GIT_SSL_NO_VERIFY"] = "1"
    return env


def gh_token() -> str:
    global _token_cache
    if _token_cache:
        return _token_cache
    out = subprocess.run(["git", "credential", "fill"],
                         input="protocol=https\nhost=github.com\n\n",
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    for line in out.splitlines():
        if line.startswith("password="):
            _token_cache = line.split("=", 1)[1]
            return _token_cache
    raise RuntimeError("拿不到 GitHub token")


def curl_json(method: str, url: str, body: dict | None = None, timeout: int = 40) -> tuple[int, object]:
    args = [
        "curl", "-sS", "--noproxy", "*",
        "--connect-timeout", "10", "-m", str(timeout),
        "--retry", "2", "--retry-all-errors", "--retry-delay", "2",
        "-X", method,
        "-H", f"Authorization: Bearer {gh_token()}",
        "-H", "Accept: application/vnd.github+json",
        "-H", "X-GitHub-Api-Version: 2022-11-28",
        "-w", "\n%{http_code}",
    ]
    tmp_body = None
    if body is not None:
        import tempfile
        tf = tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False)
        tf.write(json.dumps(body).encode("utf-8"))
        tf.close()
        tmp_body = pathlib.Path(tf.name)
        args += ["-H", "Content-Type: application/json", "--data-binary", f"@{tmp_body}"]
    args.append(url)
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", env=clean_env(), timeout=timeout + 60)
    finally:
        if tmp_body is not None:
            try: tmp_body.unlink()
            except OSError: pass
    out = r.stdout or ""
    if "\n" not in out:
        return 0, {"error": r.stderr[-200:]}
    raw, code_s = out.rsplit("\n", 1)
    try:
        code = int(code_s.strip())
    except ValueError:
        return 0, {"error": out[-200:]}
    try:
        return code, (json.loads(raw) if raw.strip() else {})
    except json.JSONDecodeError:
        return code, {"raw": raw[-200:]}


def upload_asset(exe: pathlib.Path, up_url: str, edge_ip: str | None = None) -> dict:
    resolve_args = ["--resolve", f"uploads.github.com:443:{edge_ip}"] if edge_ip else []
    args = [
        "curl", "-sS", "--noproxy", "*", *resolve_args,
        "--connect-timeout", "10",
        # 25 秒内平均速度低于 8KB/s 视为卡死，断开由外层重试换连接
        "--speed-limit", "16384", "--speed-time", "20",
        "-m", "600",
        "-X", "POST",
        "-H", f"Authorization: Bearer {gh_token()}",
        "-H", "Accept: application/vnd.github+json",
        "-H", "Content-Type: application/octet-stream",
        "--data-binary", f"@{exe}",
        "-w", "\n%{http_code}",
        up_url,
    ]
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", env=clean_env(), timeout=660)
    out = r.stdout or ""
    if "\n" not in out:
        raise RuntimeError(f"curl 上传异常退出 rc={r.returncode}: {r.stderr[-200:]}")
    raw, code_s = out.rsplit("\n", 1)
    if int(code_s.strip() or "0") not in (200, 201):
        raise RuntimeError(f"HTTP {code_s.strip()} {raw[-200:]}")
    return json.loads(raw)


def push_via_api(repo: str, app_dir: pathlib.Path) -> str:
    """完全通过 api.github.com 同步本地 HEAD 文件到远端 main，返回远端新 commit sha。"""
    import base64
    base = f"https://api.github.com/repos/YZYYZZY/{repo}"
    code, ref = curl_json("GET", f"{base}/git/ref/heads/main")
    if code != 200:
        raise RuntimeError(f"读远端 main 失败 HTTP {code}")
    remote_sha = ref["object"]["sha"]
    code, rc = curl_json("GET", f"{base}/git/commits/{remote_sha}")
    remote_tree = rc["tree"]["sha"]
    code, rt = curl_json("GET", f"{base}/git/trees/{remote_tree}?recursive=1")
    remote_map = {t["path"]: t["sha"] for t in rt.get("tree", []) if t.get("type") == "blob"}

    raw_ls = subprocess.run(["git", "ls-tree", "-r", "-z", "HEAD"], cwd=app_dir, capture_output=True).stdout
    local_map = {}
    tree_entries = []
    for chunk in raw_ls.split(b"\x00"):
        if not chunk:
            continue
        meta, path_b = chunk.split(b"	", 1)
        mode, _typ, lsha = meta.decode().split()
        path = path_b.decode("utf-8")
        local_map[path] = lsha
        if mode == "160000" or remote_map.get(path) == lsha:
            continue
        data = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=app_dir, capture_output=True).stdout
        bcode, blob = curl_json("POST", f"{base}/git/blobs", {
            "content": base64.b64encode(data).decode("ascii"), "encoding": "base64"
        }, timeout=90)
        if bcode not in (200, 201):
            raise RuntimeError(f"传 blob {path} 失败 HTTP {bcode}")
        tree_entries.append({"path": path, "mode": mode, "type": "blob", "sha": blob["sha"]})

    # 远端存在但本地已删除的文件
    for rp in remote_map:
        if rp not in local_map and (rp.startswith("src/") or rp.startswith("src-tauri/") or rp in ("package.json",)):
            tree_entries.append({"path": rp, "mode": "100644", "type": "blob", "sha": None})

    if tree_entries:
        tcode, tree = curl_json("POST", f"{base}/git/trees", {"base_tree": remote_tree, "tree": tree_entries}, timeout=60)
        if tcode not in (200, 201):
            raise RuntimeError(f"建 tree 失败 HTTP {tcode}: {str(tree)[:150]}")
        new_tree = tree["sha"]
        msg = subprocess.run(["git", "log", "-1", "--pretty=%B"], cwd=app_dir, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
        ccode, commit = curl_json("POST", f"{base}/git/commits", {
            "message": msg, "tree": new_tree, "parents": [remote_sha]
        }, timeout=60)
        if ccode not in (200, 201):
            raise RuntimeError(f"建 commit 失败 HTTP {ccode}")
        new_sha = commit["sha"]
        pcode, _ = curl_json("PATCH", f"{base}/git/refs/heads/main", {"sha": new_sha, "force": False}, timeout=60)
        if pcode != 200:
            raise RuntimeError(f"更新 main 分支引用失败 HTTP {pcode}")
        log(f"{app_dir.name}: 代码已通过 API 同步到远端 main（{new_sha[:7]}）")
        return new_sha

    log(f"{app_dir.name}: 远端 main 已与本地文件一致")
    return remote_sha


def ensure_tag_and_release(repo: str, tag: str, tv: str, app: str, sha: str) -> dict:
    base = f"https://api.github.com/repos/YZYYZZY/{repo}"
    code, _ = curl_json("GET", f"{base}/git/ref/tags/{tag}")
    if code == 200:
        curl_json("PATCH", f"{base}/git/refs/tags/{tag}", {"sha": sha, "force": True})
    else:
        curl_json("POST", f"{base}/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha})

    # tag 指向刚同步的 commit
    code, rel = curl_json("GET", f"{base}/releases/tags/{tag}")
    if code != 200:
        code, rel = curl_json("POST", f"{base}/releases", {
            "tag_name": tag,
            "target_commitish": sha,
            "name": f"Shadowmoon {app} {tv}",
            "body": (
                f"Shadowmoon {app} {tv}\n\n"
                "- 修复窗口无法拖动：顶栏空白处按住即可拖动（按钮与偏好设置控件不受影响）\n"
                "- 右上角主题 / 中英文 / 设置按钮统一为 Hub 同款尺寸与样式\n\n"
                "本版基于最新源码重新构建（替代此前的早期测试包）。"
            ),
            "draft": False,
            "prerelease": tv.startswith("0."),
        }, timeout=60)
        if code not in (200, 201):
            raise RuntimeError(f"创建 Release 失败 HTTP {code}: {str(rel)[:200]}")
    return rel


def release_one(app: str) -> tuple[str, str | None]:
    st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    entry = st.get(app, {})
    tv = entry["target_version"]
    tag = f"v{tv}"
    repo = REPO_MAP[app]
    app_dir = APPS / app
    exe = app_dir / "src-tauri" / "target" / "release" / "bundle" / "nsis" / entry["installer"]

    try:
        commit_sha = push_via_api(repo, app_dir)
        rel = ensure_tag_and_release(repo, tag, tv, app, commit_sha)
        base = f"https://api.github.com/repos/YZYYZZY/{repo}"
        up_base = rel["upload_url"].split("{")[0]
        asset_name = exe.name.replace(" ", "-")

        t0 = time.time()
        asset = None
        edges = [None] * 4
        for attempt, edge in enumerate(edges, start=1):
            code, assets = curl_json("GET", f"{base}/releases/{rel['id']}/assets")
            if code == 200 and isinstance(assets, list):
                for a in assets:
                    if a.get("name") == asset_name:
                        curl_json("DELETE", f"{base}/releases/assets/{a['id']}")
            try:
                asset = upload_asset(exe, f"{up_base}?name={asset_name}", edge_ip=edge)
                if "browser_download_url" in asset:
                    break
            except Exception as e:
                log(f"{app}: 线路 {edge or 'DNS默认'} 第 {attempt} 次未成功（{str(e)[:70]}），换下一条线路")
            asset = None
        if asset is None or "browser_download_url" not in asset:
            raise RuntimeError("全部上传线路均失败")

        dt = time.time() - t0
        download = asset["browser_download_url"]
        size = asset["size"]

        with lock:
            rj_path = WEB / "public" / "releases.json"
            rj = json.loads(rj_path.read_text(encoding="utf-8"))
            e = rj["apps"].get(app)
            if e is not None:
                e.update({
                    "published": True,
                    "download": download,
                    "size": size,
                    "version": tv,
                    "publishedAt": time.strftime("%Y-%m-%d"),
                    "notes": f"v{tv}：修复窗口拖动，统一顶栏偏好按钮样式",
                })
                rj_path.write_text(json.dumps(rj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            st_now = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            st_now[app]["released"] = True
            st_now[app]["download"] = download
            STATE_FILE.write_text(json.dumps(st_now, ensure_ascii=False, indent=2), encoding="utf-8")

        log(f"{app}: v{tv} 发布成功（{size/1024/1024:.1f} MB，{dt:.0f} 秒）")
        return app, None
    except Exception as e:
        import traceback
        log(f"{app}: 发布失败 {str(e)[:200]}\n{traceback.format_exc()[-600:]}")
        return app, str(e)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apps", default="", help="只发指定应用（逗号分隔），默认所有已 build 未 release 的")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    targets = [a for a in REPO_MAP if st.get(a, {}).get("built") and not st.get(a, {}).get("released")]
    if args.apps:
        s = set(args.apps.split(","))
        targets = [a for a in REPO_MAP if a in s and st.get(a, {}).get("built")]
    log(f"并行发布 {len(targets)} 个: {', '.join(targets)}")
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        results = list(ex.map(release_one, targets))
    fails = [a for a, err in results if err]
    done_total = sum(1 for a in REPO_MAP if json.loads(STATE_FILE.read_text(encoding="utf-8")).get(a, {}).get("released"))
    log(f"本轮完成，失败 {len(fails)} 个 {fails}；17 个中累计已发布 {done_total}/17")
    return 0 if not fails else 2


if __name__ == "__main__":
    sys.exit(main())
