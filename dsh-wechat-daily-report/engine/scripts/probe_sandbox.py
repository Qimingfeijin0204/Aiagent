# -*- coding: utf-8 -*-
"""临时探测脚本 2：检查沙箱进程可见性 + 顶层窗口 + 微信库最新写入时间。

只读。用法：
    .venv\\Scripts\\python.exe scripts\\probe_sandbox.py
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                 wintypes.LPARAM)


def main() -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    titles = []

    def cb(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            titles.append((buf.value, cls.value, pid.value))
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    print("顶层有标题窗口数: %d" % len(titles))
    for t, c, p in titles:
        if any(k in t for k in ("微信", "Weixin", "WeChat")) or "wechat" in c.lower() or "weixin" in c.lower():
            print("  候选窗口: title=%r class=%r pid=%d" % (t, c, p))
    print("全部窗口(前 30):")
    for t, c, p in titles[:30]:
        print("   pid=%-6d class=%-40s title=%r" % (p, c, t[:40]))

    # 微信数据库目录最新写入
    db = r"D:\weixin\xwechat_files\wxid_pgbzks9v1owl22_bb91\db_storage"
    newest = []
    now = time.time()
    for root, _dirs, files in os.walk(db):
        for f in files:
            p = os.path.join(root, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            newest.append((st.st_mtime, p))
    newest.sort(reverse=True)
    print("\n现在: %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    for m, p in newest[:8]:
        print("  %s  %s  (%.0f 秒前)" % (
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m)),
            os.path.relpath(p, db), now - m))
    print("\n本进程 pid=%d 是否为 AppContainer 受限见 whoami /groups" % os.getpid())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
