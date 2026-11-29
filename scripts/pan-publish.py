#!/usr/bin/env python3
"""把 .release/ 下的安装包批量传到网盘，并生成 registry/releases.json。

用法：
    PAN_KEY=rp_xxx python scripts/pan-publish.py            # 上传全部未发布的
    PAN_KEY=rp_xxx python scripts/pan-publish.py --refresh  # 只刷新审核状态

关键事实（都是实测出来的）：
- 必须带浏览器 UA，否则 Cloudflare 403 (error code 1010)
- 匿名下载地址是 https://pan.ezv.cc/d/{fileId}（不是 /api/pan/files/{id}/download，
  那个要 Bearer）。所以客户端不需要内置 API Key
- 审核通过前下载返回 423，通过后 securityStatus 变 normal，visibility 变 public
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://pan.ezv.cc"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

# 必须绕开系统代理：本机代理对 POST 会返回 502（GET 却正常），
# 直连则完全正常。ProxyHandler({}) 表示不使用任何代理。
OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=CTX),
)


def _call(method: str, path: str, *, data: bytes | None = None, ctype: str | None = None,
          timeout: int = 180, retries: int = 4) -> dict:
    key = os.environ.get("PAN_KEY")
    if not key:
        raise SystemExit("缺少环境变量 PAN_KEY")
    headers = {"Authorization": f"Bearer {key}", "User-Agent": UA, "Accept": "application/json"}
    if ctype:
        headers["Content-Type"] = ctype

    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
        try:
            with OPENER.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:200]
            # 4xx 是业务错误（审核中、权限不足），重试没意义
            if 400 <= e.code < 500:
                raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail}")
            last = RuntimeError(f"HTTP {e.code}: {detail}")
        except Exception as e:  # 代理 502、连接超时，这类值得重试
            last = e
        if attempt < retries - 1:
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{method} {path} 重试 {retries} 次仍失败：{last}")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def upload(path: Path) -> dict:
    size = path.stat().st_size
    res = _call(
        "POST", "/api/pan/uploads",
        data=json.dumps({"name": path.name, "size": size, "maxOverageCents": 0}).encode(),
        ctype="application/json",
    )
    data = res.get("data") or res
    upload_id = data.get("uploadId") or data.get("id")
    chunk = int(data.get("chunkBytes") or data.get("partSize") or 8 * 1024 * 1024)
    if not upload_id:
        raise RuntimeError(f"创建会话失败：{json.dumps(res, ensure_ascii=False)[:200]}")

    with path.open("rb") as f:
        index = 0
        while True:
            blob = f.read(chunk)
            if not blob:
                break
            for attempt in range(1, 4):
                try:
                    _call("PUT", f"/api/pan/uploads/{upload_id}/parts/{index}",
                          data=blob, ctype="application/octet-stream", timeout=300)
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    time.sleep(1.5 * attempt)
            index += 1

    done = _call("POST", f"/api/pan/uploads/{upload_id}/complete", data=b"", ctype="application/json")
    result = done.get("data") or done
    file_id = result.get("fileId") or result.get("id")
    if not file_id:
        raise RuntimeError(f"完成上传没拿到 fileId：{json.dumps(done, ensure_ascii=False)[:200]}")
    return {"fileId": file_id, "uploadId": upload_id, "size": size}


def list_files() -> dict[str, dict]:
    res = _call("GET", "/api/pan/files?pageSize=100")
    rows = ((res.get("data") or {}).get("rows")) or []
    return {r.get("fileId"): r for r in rows if r.get("fileId")}


def load_registry() -> dict:
    return json.loads((ROOT / "registry" / "apps.json").read_text(encoding="utf-8"))


def load_releases() -> dict:
    p = ROOT / "registry" / "releases.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"updatedAt": "", "note": "安装包托管在 pan.ezv.cc，匿名下载地址 https://pan.ezv.cc/d/{fileId}", "releases": {}}


def save_releases(doc: dict) -> None:
    doc["updatedAt"] = time.strftime("%Y-%m-%d")
    p = ROOT / "registry" / "releases.json"
    p.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {p.relative_to(ROOT)}")


def match_app(filename: str, apps: list[dict]) -> dict | None:
    for a in apps:
        if filename.startswith(a["name"] + "_"):
            return a
    return None


def publish() -> None:
    reg = load_registry()
    apps = reg["apps"]
    doc = load_releases()
    out = ROOT / ".release"
    files = sorted(out.glob("*.exe")) if out.exists() else []
    if not files:
        raise SystemExit("没有找到 .release/*.exe，先跑 scripts/build-release.ps1")

    for f in files:
        app = match_app(f.name, apps)
        if not app:
            print(f"跳过（匹配不到应用）：{f.name}")
            continue
        if f.name in doc["releases"]:
            print(f"已发布过，跳过：{f.name}")
            continue

        mb = f.stat().st_size / 1024 / 1024
        print(f"上传 {f.name}  {mb:.1f} MB ...", flush=True)
        try:
            info = upload(f)
        except Exception as e:
            # 单个文件失败不该中断整批
            print(f"  失败：{str(e)[:180]}")
            continue
        doc["releases"][f.name] = {
            "app": app["id"],
            "version": app["version"],
            "file": f.name,
            "size": info["size"],
            "sha256": sha256_of(f),
            "fileId": info["fileId"],
            "downloadUrl": f"{BASE}/d/{info['fileId']}",
            "shareUrl": f"{BASE}/f/{info['fileId']}",
            "status": "reviewing",
            "uploadedAt": time.strftime("%Y-%m-%d"),
        }
        save_releases(doc)
        print(f"  fileId={info['fileId']}")


def refresh() -> None:
    doc = load_releases()
    if not doc["releases"]:
        raise SystemExit("releases.json 还是空的")
    remote = list_files()
    changed = 0
    for name, item in doc["releases"].items():
        row = remote.get(item["fileId"])
        if not row:
            print(f"{name}: 远端找不到（可能被回收）")
            continue
        status = row.get("securityStatus") or "unknown"
        vis = row.get("visibility") or ""
        new = "published" if status == "normal" else status
        if item.get("status") != new or item.get("visibility") != vis:
            item["status"] = new
            item["visibility"] = vis
            changed += 1
            print(f"{name}: {new} / {vis}")
    save_releases(doc)
    print(f"刷新完成，{changed} 项有变化")


if __name__ == "__main__":
    if "--refresh" in sys.argv:
        refresh()
    else:
        publish()
