#!/usr/bin/env python3
"""把安装包传到 Shadowmoon 网盘（pan.ezv.cc）。

用法：
    PAN_KEY=rp_xxx python scripts/pan-upload.py apps/todo/src-tauri/target/.../Todo_Setup.exe

流程：创建分片会话 → 逐片 PUT → complete（进入审核）。
审核通过前文件不能公开下载，这是服务端的规则，不是我们没传完。

注意：
- 必须带浏览器 User-Agent，否则 Cloudflare 直接 403 (error code: 1010)
- 本机代理会导致偶发 502，脚本对分片做了重试
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

BASE = "https://pan.ezv.cc"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def _call(method: str, path: str, *, data: bytes | None = None, ctype: str | None = None,
          timeout: int = 120) -> dict:
    key = os.environ.get("PAN_KEY")
    if not key:
        raise SystemExit("缺少环境变量 PAN_KEY")

    headers = {"Authorization": f"Bearer {key}", "User-Agent": UA, "Accept": "application/json"}
    if ctype:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            body = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise SystemExit(f"{method} {path} -> HTTP {e.code}: {detail}") from None

    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise SystemExit(f"{method} {path} 返回非 JSON：{body[:200]}") from None


def create_session(name: str, size: int) -> dict:
    payload = json.dumps({"name": name, "size": size, "maxOverageCents": 0}).encode()
    res = _call("POST", "/api/pan/uploads", data=payload, ctype="application/json")
    data = res.get("data") or res
    upload_id = data.get("uploadId") or data.get("id")
    if not upload_id:
        raise SystemExit(f"创建会话失败：{json.dumps(res, ensure_ascii=False)[:300]}")
    return {
        "uploadId": upload_id,
        "chunkBytes": int(data.get("chunkBytes") or data.get("partSize") or 8 * 1024 * 1024),
    }


def put_part(upload_id: str, index: int, blob: bytes, retries: int = 3) -> None:
    last = ""
    for attempt in range(1, retries + 1):
        try:
            _call(
                "PUT",
                f"/api/pan/uploads/{upload_id}/parts/{index}",
                data=blob,
                ctype="application/octet-stream",
                timeout=300,
            )
            return
        except SystemExit as e:
            last = str(e)
            if attempt < retries:
                time.sleep(1.5 * attempt)
    raise SystemExit(f"分片 {index} 上传失败：{last}")


def complete(upload_id: str) -> dict:
    res = _call("POST", f"/api/pan/uploads/{upload_id}/complete", data=b"", ctype="application/json")
    return res.get("data") or res


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("用法：PAN_KEY=... python scripts/pan-upload.py <文件路径>")

    path = sys.argv[1]
    if not os.path.isfile(path):
        raise SystemExit(f"文件不存在：{path}")

    size = os.path.getsize(path)
    name = os.path.basename(path)
    print(f"文件：{name}  {size / 1024 / 1024:.1f} MB")

    session = create_session(name, size)
    upload_id = session["uploadId"]
    chunk = session["chunkBytes"]
    print(f"会话：{upload_id}  分片：{chunk / 1024 / 1024:.0f} MB  共 {(size + chunk - 1) // chunk} 片")

    sent = 0
    with open(path, "rb") as f:
        index = 0
        while True:
            blob = f.read(chunk)
            if not blob:
                break
            put_part(upload_id, index, blob)
            sent += len(blob)
            pct = sent * 100 // max(size, 1)
            print(f"  part {index}  {pct}%  ({sent / 1024 / 1024:.1f} MB)", flush=True)
            index += 1

    result = complete(upload_id)
    file_id = result.get("fileId") or result.get("id")
    print("完成，进入审核")
    print(json.dumps({"name": name, "fileId": file_id, "size": size, "uploadId": upload_id},
                     ensure_ascii=False))
    if file_id:
        print(f"下载（审核通过后）：{BASE}/api/pan/files/{file_id}/download")


if __name__ == "__main__":
    main()
