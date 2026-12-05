#!/usr/bin/env python3
"""本地预览静态构建产物。

比 `python -m http.server` 多做三件事，都是踩过坑的：
  1. 不发 Cache-Control → 浏览器缓存旧版本，改了 build 看不到效果
  2. 不返回 CORS 头 → vite 产物带 crossorigin 时 module 脚本被拦
  3. 不解码 .js 的 UTF-8 → 中文文案偶发乱码

用法：
    python scripts/serve.py apps/node/dist 4191
"""

from __future__ import annotations

import functools
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MIME = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Handler(SimpleHTTPRequestHandler):
    def guess_type(self, path):  # noqa: ANN001
        suffix = Path(str(path)).suffix.lower()
        return MIME.get(suffix) or super().guess_type(path)

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()

    def log_message(self, fmt, *args) -> None:  # noqa: ANN001
        # 只打错误，避免刷屏
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)


def main() -> None:
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 4190
    handler = functools.partial(Handler, directory=root)
    print(f"serving {root} on http://127.0.0.1:{port}  (no-cache, CORS on)")
    ThreadingHTTPServer(("127.0.0.1", port), handler).serve_forever()


if __name__ == "__main__":
    main()
