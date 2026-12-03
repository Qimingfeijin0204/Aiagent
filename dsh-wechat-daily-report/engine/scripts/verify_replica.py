# -*- coding: utf-8 -*-
"""真实微信链路验证脚本：health → list_groups → fetch_messages（只读，不发作消息）.

默认取今天 00:00 ~ 现在 的窗口，取第一个群（或 --group 指定的群）的消息。
输出做了脱敏：群名保留前 2 个字，发送者名字保留前 2 个字，正文截断。

用法::

    .venv\\Scripts\\python.exe scripts\\verify_replica.py
    .venv\\Scripts\\python.exe scripts\\verify_replica.py --group 内部 --limit 30
    .venv\\Scripts\\python.exe scripts\\verify_replica.py --json output\\verify.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from wdr.wechat import build_source  # noqa: E402
from wdr.wechat.base import WeChatSourceError  # noqa: E402


def mask_name(name: str, keep: int = 2) -> str:
    name = name or ""
    if len(name) <= keep:
        return name
    return name[:keep] + "*" * min(3, len(name) - keep)


def mask_text(text: str, keep: int = 24) -> str:
    text = " ".join((text or "").split())
    if len(text) <= keep:
        return text
    return text[:keep] + "…"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="验证真实微信只读链路")
    parser.add_argument("--group", default="", help="群名（模糊匹配），留空取第一个群")
    parser.add_argument("--limit", type=int, default=20, help="最多打印多少条消息")
    parser.add_argument("--json", default="", help="把完整结果写到该 JSON 文件")
    parser.add_argument("--today", action="store_true", default=True,
                        help="取今天 [00:00, 现在)（默认）")
    parser.add_argument("--workdir", default="",
                        help="解密缓存目录（默认用 wechatauto 的 TEMP；"
                             "受限环境可指向项目内可写目录）")
    args = parser.parse_args(argv)

    if args.workdir:
        os.environ["WDR_WECHAT_WORKDIR"] = args.workdir

    cfg = {"source": "replica"}
    src = build_source(cfg)

    print("== 1. health ==")
    health = src.health()
    for key, value in health.items():
        print("  %-14s: %s" % (key, value))
    if not health.get("ok"):
        print("\nhealth 未通过，停止。按上面 detail 的提示处理。")
        return 1

    print("\n== 2. list_groups ==")
    try:
        groups = src.list_groups()
    except WeChatSourceError as exc:
        print("读取群列表失败：%s" % exc)
        return 1
    print("共 %d 个群。前 15 个（脱敏）：" % len(groups))
    for g in groups[:15]:
        print("  - %-12s 成员 %-4s %s" % (
            mask_name(g.name), g.member_count, g.username[:18] + "…"))
    if not groups:
        print("没有群可验证。")
        return 1

    target = None
    if args.group:
        for g in groups:
            if args.group in g.name or args.group in g.remark:
                target = g
                break
        if target is None:
            print("找不到群 %r；可用群见上面列表。" % args.group)
            return 1
    else:
        target = groups[0]

    now = datetime.now().astimezone()
    since = now.replace(hour=0, minute=0, second=0, microsecond=0)
    print("\n== 3. fetch_messages ==")
    print("群：%s（%s）" % (mask_name(target.name), target.username))
    print("窗口：%s ~ %s" % (since.isoformat(timespec="seconds"),
                            now.isoformat(timespec="seconds")))
    try:
        msgs = src.fetch_messages(target, since, now)
    except WeChatSourceError as exc:
        print("读取消息失败：%s" % exc)
        return 1
    print("消息数：%d" % len(msgs))
    for m in msgs[: args.limit]:
        print("  %s [%s] %s: %s" % (
            m.timestamp, m.type, mask_name(m.sender), mask_text(m.text)))

    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "health": health,
            "groups": [g.to_dict() for g in groups],
            "target": target.to_dict(),
            "window": [since.isoformat(), now.isoformat()],
            "messages": [m.to_dict() for m in msgs],
        }
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print("\n完整结果已写入：%s" % out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
