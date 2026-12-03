# -*- coding: utf-8 -*-
"""临时探测脚本：枚举 Weixin.exe 进程并测试能否 OpenProcess/ReadProcessMemory。

只读，不修改微信任何数据。用法：
    .venv\\Scripts\\python.exe scripts\\probe_process.py
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def main() -> int:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.ReadProcessMemory.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
    ]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value:
        print("CreateToolhelp32Snapshot 失败 err=%s" % ctypes.get_last_error())
        return 1
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    total = 0
    pids = []
    ok = k32.Process32FirstW(snap, ctypes.byref(entry))
    while ok:
        total += 1
        if "weixin" in entry.szExeFile.lower():
            pids.append((entry.th32ProcessID, entry.szExeFile))
        ok = k32.Process32NextW(snap, ctypes.byref(entry))
    k32.CloseHandle(snap)
    print("快照进程总数: %d" % total)
    print("Weixin 进程: %r" % (pids,))
    for pid, name in pids:
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not h:
            print("  pid=%d OpenProcess 失败 err=%s" % (pid, ctypes.get_last_error()))
            continue
        buf = ctypes.create_string_buffer(64)
        br = ctypes.c_size_t(0)
        addr = ctypes.c_void_p(0x10000)  # 试探读一个低地址
        okr = k32.ReadProcessMemory(h, addr, buf, 64, ctypes.byref(br))
        print("  pid=%d OpenProcess OK, ReadProcessMemory=%s read=%d err=%s"
              % (pid, bool(okr), br.value, ctypes.get_last_error()))
        if okr and br.value:
            print("    head=%r" % buf.raw[:16])
        k32.CloseHandle(h)
    return 0


if __name__ == "__main__":
    sys.exit(main())
