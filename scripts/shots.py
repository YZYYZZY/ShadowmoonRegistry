"""
一次性截图全部应用。

为什么不用后台常驻的预览服务：这个环境里后台 shell 会被中断，
服务一挂，截图就全废。改成脚本自己起 18 个本地服务、截完即关，
整个过程在一个进程里闭环，不依赖任何常驻资源。

用法：
    python scripts/shots.py            # 截全部
    python scripts/shots.py hub zip    # 只截指定应用
"""

import functools
import http.server
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_DIR = ROOT / "apps"
OUT_DIR = ROOT.parent / "shadowmoon_web" / "public" / "shots"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

# 顺序就是官网的展示顺序
APPS = [
    "hub", "store", "translater", "zip", "drop", "player", "photo",
    "rename", "downloader", "node", "tools", "desk", "dock", "island",
    "todo", "note", "games", "boost",
]
BASE_PORT = 4310

# 默认视口；小窗应用（停靠栏 / 小岛 / 桌面格子）用贴近实际的比例，
# 否则截出来 99% 是背景，作为介绍页配图毫无意义
DEFAULT = (1440, 900)
SIZES = {
    "island": (480, 300),
    "dock":   (800, 500),
    "desk":   (520, 460),
}


class Quiet(http.server.SimpleHTTPRequestHandler):
    """安静一点的静态服务：不往控制台刷日志"""

    def log_message(self, *args):
        pass


def serve_all(slugs):
    """在 BASE_PORT 起若干个服务，返回 {slug: (server, port)}"""
    out = {}
    for i, slug in enumerate(slugs):
        dist = APPS_DIR / slug / "dist"
        if not (dist / "index.html").exists():
            print(f"  跳过 {slug}：没有 dist")
            continue
        port = BASE_PORT + i
        handler = functools.partial(Quiet, directory=str(dist))
        socketserver.TCPServer.allow_reuse_address = True
        srv = socketserver.ThreadingTCPServer(("127.0.0.1", port), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        out[slug] = (srv, port)
    return out


def shoot(slug, port):
    """用 Edge 无头模式截一张，尺寸按应用定，等 JS 渲染完"""
    w, h = SIZES.get(slug, DEFAULT)
    dst = OUT_DIR / f"{slug}.png"
    cmd = [
        EDGE,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        "--window-size=%d,%d" % (w, h),
        # 虚拟时间：让 JS 跑一会儿再截，否则截到白屏
        "--virtual-time-budget=6000",
        f"--screenshot={dst}",
        f"http://127.0.0.1:{port}/",
    ]
    r = subprocess.run(cmd, capture_output=True, timeout=90)
    if dst.exists() and dst.stat().st_size > 5_000:
        return True, (dst.stat().st_size, w, h)
    return False, len(r.stderr)


def main():
    only = sys.argv[1:]
    slugs = [s for s in APPS if (not only or s in only)]
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    servers = serve_all(slugs)
    print(f"服务已起 {len(servers)} 个\n")
    time.sleep(1.2)

    ok, fail = [], []
    for slug in slugs:
        if slug not in servers:
            continue
        srv, port = servers[slug]
        okflag, info = shoot(slug, port)
        if okflag:
            ok.append(slug)
            print(f"  {slug:12} ✓ {info[0] / 1024:.0f} KB  {info[1]}x{info[2]}")
        else:
            fail.append(slug)
            print(f"  {slug:12} ✗ {info}")

    for srv, _ in servers.values():
        srv.shutdown()

    print(f"\n成功 {len(ok)} / {len(slugs)}")
    if fail:
        print("失败:", ", ".join(fail))


if __name__ == "__main__":
    main()
