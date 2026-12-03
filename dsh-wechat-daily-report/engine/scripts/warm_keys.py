# -*- coding: utf-8 -*-
"""在外面（普通终端）运行一次，把微信数据库密钥缓存下来。

背景：微信 4.x 的 SQLCipher 库密钥只存在于 ``Weixin.exe`` 进程内存里，需要
以「与微信同权限的普通用户进程」读取进程内存后派生。DSH 沙箱里的进程是
**低完整性（Low Integrity）**，``OpenProcess(PROCESS_VM_READ)`` 会被系统拒绝
（错误码 5），因此沙箱内无法首次提取密钥。

在项目根目录的普通 PowerShell / cmd 窗口里执行一次：

    .venv\\Scripts\\python.exe scripts\\warm_keys.py

成功后会写入 ``%LOCALAPPDATA%\\wechatauto_keys\\<账号>.json``（DPAPI 加密），
同时 ``%TEMP%\\wechatauto_db\\<账号>\\keys.json`` 也有工作缓存。之后即使微信
关闭（密钥仍在缓存里），普通进程或沙箱进程都能读库（缓存是当前 Windows 用户
加密的，同一用户即可解密）。

要求：微信 4.x 正在运行并已登录；若微信以管理员身份运行，本脚本也需管理员权限。

可选参数：
    --json     stdout 只输出一个 JSON（供自动化/Agent 读取结果）
    --workdir  DIR  指定解密缓存目录（受限环境可指向可写目录）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _print(msg: str, as_json: bool) -> None:
    if not as_json:
        print(msg)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="提取并缓存微信 4.x 数据库密钥")
    parser.add_argument("--json", action="store_true", help="stdout 只输出 JSON")
    parser.add_argument("--workdir", default="", help="解密缓存目录（默认 wechatauto 的 TEMP）")
    args = parser.parse_args(argv)
    as_json = bool(args.json)

    try:
        from wechatauto.db import WeChatDB
    except Exception as exc:  # noqa: BLE001
        msg = "导入 wechatauto 失败：%s: %s" % (type(exc).__name__, exc)
        if as_json:
            print(json.dumps({"ok": False, "error": {"code": "IMPORT_FAILED", "message": msg}},
                             ensure_ascii=False))
        else:
            _print(msg, as_json)
            _print("请先安装依赖：.venv\\Scripts\\python.exe -m pip install -r requirements.txt", as_json)
        return 2

    # 让 wechatauto 复用 WDR 的 PID 探测：受限终端里 tasklist 被拒时也能拿到
    # Weixin.exe 的 PID（否则会误报「未检测到 Weixin.exe」）。
    try:
        from wdr.wechat.replica_source import (
            _install_weixin_pid_shim,
            detect_wechat_version,
            find_weixin_pids,
        )

        _install_weixin_pid_shim(WeChatDB)
        pids, version = find_weixin_pids(), detect_wechat_version("")
    except Exception:  # noqa: BLE001 - 只是增强提示，失败不影响取 key
        pids, version = [], ""
    if pids:
        _print("检测到 Weixin.exe 进程：%s（客户端 %s）" % (pids, version or "?"), as_json)
    else:
        _print("未检测到 Weixin.exe 主进程——请先打开并登录微信后再运行本脚本。", as_json)

    kwargs = {}
    if args.workdir:
        workdir = str(Path(args.workdir).expanduser())
        os.makedirs(workdir, exist_ok=True)
        kwargs["workdir"] = workdir
    try:
        db = WeChatDB(**kwargs)
    except Exception as exc:  # noqa: BLE001
        msg = "打开微信数据库失败：%s: %s" % (type(exc).__name__, exc)
        hint = ("→ 请确认微信 4.x 已登录并保持运行；若微信以管理员身份运行，"
                "本脚本也需同等权限（管理员 PowerShell）。")
        if as_json:
            print(json.dumps({"ok": False, "error": {"code": "DB_OPEN_FAILED",
                                                     "message": msg, "action": hint}},
                             ensure_ascii=False))
        else:
            _print(msg, as_json)
            _print(hint, as_json)
        return 1

    total = len(db._db_files)
    ok = sum(1 for rel, _, _ in db._db_files if db._key_works(rel))
    unkeyed = list(getattr(db, "unkeyed", None) or [])
    try:
        stable = db._stable_key_file()
    except Exception:  # noqa: BLE001
        stable = None
    try:
        from importlib.metadata import version as _pkg_version

        wa_version = _pkg_version("wechatauto-replica")
    except Exception:  # noqa: BLE001
        wa_version = ""

    if not as_json:
        print("账号：%s（wxid %s）" % (db.account, db.wxid or "?"))
        print("wechatauto-replica：%s；微信客户端：%s" % (wa_version or "?", version or "?"))
        print("数据库密钥：%d/%d 个库可解密" % (ok, total))
        if stable:
            print("密钥缓存：%s" % stable)
    else:
        print(json.dumps({
            "ok": ok > 0,
            "account": db.account,
            "wxid": db.wxid or "",
            "wechat_version": version,
            "wechatauto_version": wa_version,
            "keys_ok": "%d/%d" % (ok, total),
            "key_ok": ok == total and total > 0,
            "unkeyed": unkeyed,
            "key_cache": stable or "",
            "workdir": db.workdir,
        }, ensure_ascii=False))
    if ok == 0:
        if not as_json:
            print("仍取不到密钥：微信没运行/未登录，或权限不匹配。")
            print("  - 确认微信 4.x 已登录后重试；")
            print("  - 若报 OpenProcess 错误码 5：说明当前进程读不到微信内存，")
            print("    请改用「管理员 PowerShell」重新运行本脚本（当微信以管理员运行时）。")
        return 1
    if ok < total:
        if not as_json:
            print("部分库无密钥（%d/%d）：%s" % (total - ok, total, ", ".join(unkeyed[:5])))
            print("群列表/消息读取可能不完整；建议关掉微信再打开后重试。")
        return 1
    if not as_json:
        print("完成。之后即使微信关闭也能读库；可运行 scripts\\verify_replica.py 验证群/消息。")
        print("下一步：.venv\\Scripts\\python.exe scripts\\wdr_engine.py doctor --json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
