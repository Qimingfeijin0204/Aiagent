# -*- coding: utf-8 -*-
"""临时探测脚本 3：对 Weixin.exe PID 尝试 OpenProcess / ReadProcessMemory。

只读，不改任何微信数据。用法：
    .venv\\Scripts\\python.exe scripts\\probe_weixin_mem.py 18884
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000


def try_open(pid: int, access: int, label: str) -> bool:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    h = k32.OpenProcess(access, False, pid)
    if not h:
        print("OpenProcess(%s) pid=%d 失败 err=%s" % (label, pid, ctypes.get_last_error()))
        return False
    print("OpenProcess(%s) pid=%d OK handle=%s" % (label, pid, h))
    k32.CloseHandle(h)
    return True


def try_read(pid: int) -> None:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.ReadProcessMemory.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
    ]
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        print("读写句柄 OpenProcess 失败 err=%s" % ctypes.get_last_error())
        return
    try:
        # 读 PE 头（模块基址通常 0x140000000，先试 0x10000）
        for addr in (0x10000, 0x140000000, 0x7FF6C0000000):
            buf = ctypes.create_string_buffer(64)
            br = ctypes.c_size_t(0)
            ok = k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, 64,
                                       ctypes.byref(br))
            print("ReadProcessMemory addr=0x%X ok=%s read=%d err=%s head=%r"
                  % (addr, bool(ok), br.value, ctypes.get_last_error(),
                     buf.raw[:16]))
    finally:
        k32.CloseHandle(h)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("用法: python scripts/probe_weixin_mem.py <weixin_pid>")
        return 2
    pid = int(argv[1])
    try_open(pid, PROCESS_QUERY_INFORMATION, "QUERY_INFORMATION")
    try_open(pid, PROCESS_VM_READ, "VM_READ")
    try_read(pid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
