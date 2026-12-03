"""确定性模拟消息源：无需微信，供演示、单测和日报渲染测试使用.

设计目标：

* **确定性**：同一日期 + 固定种子 → 每次运行产生完全相同的消息（可写断言）；
* **覆盖全类型**：text/image/voice/video/file/link/quote/redpacket/system/other
  都会出现，方便验证日报渲染器对各类型的处理；
* **跨一整天**：消息时间从 08:00 铺到 22:xx（小时内可跨），便于验证
  ``[since, until)`` 时间窗口过滤；
* **两个群**：名称固定，便于配置里直接写。

用法::

    wechat:
      source: mock
      groups: ["产品研发群", "运营协作群"]
"""
from __future__ import annotations

import hashlib
import random
from datetime import datetime, timedelta, timezone
from typing import Any

from wdr.models import GroupInfo, Message
from wdr.wechat.base import WeChatSource, WeChatSourceError

# 固定数据（不要随时间漂移，测试依赖它）
MOCK_GROUPS: tuple[GroupInfo, ...] = (
    GroupInfo(
        name="产品研发群",
        username="12345678901@chatroom",
        member_count=9,
        remark="",
    ),
    GroupInfo(
        name="运营协作群",
        username="12345678902@chatroom",
        member_count=6,
        remark="运营",
    ),
)

_PRODUCT_SENDERS = ("张伟", "李娜", "王强", "赵敏", "陈晨")
_OPS_SENDERS = ("刘洋", "周平", "吴桐", "郑爽")

_PRODUCT_TEXTS = (
    "今天把登录页的埋点补上了，晚点发测试环境",
    "接口联调发现分页参数有问题，已提单给后端",
    "需求评审纪要整理好了，放在共享文档里",
    "明天上午 10 点站会，同步一下进度",
    "这个弹窗的文案再确认下，感觉有点长",
    "灰度发布 10%，目前没有异常日志",
    "UI 稿更新到 v3 了，颜色换成主色 #2F6BFF",
    "数据库迁移脚本已经 review 完，等待执行窗口",
)
_OPS_TEXTS = (
    "本周活动海报设计稿已出，麻烦看下",
    "公众号推文排期调整到周四下午",
    "社群新增 120 人，转化率比上周高 3%",
    "直播活动的物料清单我发群里了",
    "投放数据日报已生成，ROI 1.8",
    "明天下午的复盘会改成线上",
)

# 非文本消息的展示文本 / 类型；按固定顺序铺开以保证每种类型都出现
_EXTRA_MESSAGES: tuple[tuple[str, str], ...] = (
    ("image", "[图片] 登录页改版对比.png"),
    ("voice", "[语音] 12″"),
    ("file", "需求评审纪要-v3.docx"),
    ("link", "微信 4.x 数据库结构解析 https://example.com/article/1"),
    ("quote", "引用「李娜」：这是回复的那条消息"),
    ("video", "演示录屏.mp4"),
    ("redpacket", "恭喜发财，大吉大利"),
    ("system", "「陈晨」邀请「新同学」加入了群聊"),
    ("other", "[动画表情]"),
)


def _day_of(dt: datetime) -> datetime:
    """返回 ``dt`` 当天 00:00（保留 tzinfo）。"""
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _local_tz():
    return datetime.now(timezone.utc).astimezone().tzinfo


def _seed_for(day: str, group_username: str) -> int:
    # 不能用内置 hash()：字符串 hash 每进程随机（PYTHONHASHSEED），会破坏确定性
    digest = hashlib.sha256(f"{day}|{group_username}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


class MockWeChatSource(WeChatSource):
    """确定性假消息源。"""

    name = "mock"

    def __init__(self, config: Any = None):
        self.config = config
        self._cache: dict[str, list[Message]] = {}

    # ------------------------------------------------------------------ 数据
    def _build_day(self, day: datetime) -> list[Message]:
        """构造某一天两个群的全部消息（按时间升序，确定性）。"""
        key = day.strftime("%Y-%m-%d")
        if key in self._cache:
            return self._cache[key]

        out: list[Message] = []
        for gi, group in enumerate(MOCK_GROUPS):
            rng = random.Random(_seed_for(key, group.username) + gi)
            senders = _PRODUCT_SENDERS if gi == 0 else _OPS_SENDERS
            texts = _PRODUCT_TEXTS if gi == 0 else _OPS_TEXTS

            # 每个群 18~22 条：先铺满文本，再按顺序插入各类型消息，
            # 保证两种群都覆盖到全部类型。
            count = 18 + rng.randrange(0, 5)
            # 时间：08:05 起，平均每 35~55 分钟一条，最晚不超过 22:40
            t = _day_of(day) + timedelta(hours=8, minutes=5 + rng.randrange(0, 20))
            kinds = list(range(len(_EXTRA_MESSAGES)))  # 每 9 条用掉一个类型
            for i in range(count):
                sender = senders[rng.randrange(len(senders))]
                sender_uid = "wxid_mock_%d_%d" % (gi, senders.index(sender))
                if kinds and i >= 3 and i % 2 == 0:
                    mtype, text = _EXTRA_MESSAGES[kinds.pop(0)]
                else:
                    mtype, text = "text", texts[rng.randrange(len(texts))]
                out.append(
                    Message(
                        group=group.name,
                        sender=sender,
                        timestamp=t.isoformat(timespec="seconds"),
                        type=mtype,
                        text=text,
                        group_username=group.username,
                        sender_username=sender_uid,
                        extra={"mock": True},
                    )
                )
                t += timedelta(minutes=35 + rng.randrange(0, 21))
            # 兜底：类型没铺完（count 太小）时补在最后，避免覆盖不全
            while kinds:
                mtype, text = _EXTRA_MESSAGES[kinds.pop(0)]
                t = min(t, _day_of(day) + timedelta(hours=22, minutes=40))
                out.append(
                    Message(
                        group=group.name,
                        sender=senders[0],
                        timestamp=t.isoformat(timespec="seconds"),
                        type=mtype,
                        text=text,
                        group_username=group.username,
                        sender_username="wxid_mock_%d_0" % gi,
                        extra={"mock": True},
                    )
                )
        out.sort(key=lambda m: (m.timestamp, m.group))
        self._cache[key] = out
        return out

    # ------------------------------------------------------------------ 契约
    def health(self) -> dict:
        return {
            "ok": True,
            "detail": "模拟消息源（确定性假数据，无需微信）",
            "wechat_version": "mock",
            "groups": len(MOCK_GROUPS),
        }

    def list_groups(self, query: str = "") -> list[GroupInfo]:
        q = (query or "").strip().casefold()
        if not q:
            return [GroupInfo(**g.to_dict()) for g in MOCK_GROUPS]
        hit = [
            g
            for g in MOCK_GROUPS
            if q in g.name.casefold()
            or q in g.remark.casefold()
            or q in g.username.casefold()
        ]
        return [GroupInfo(**g.to_dict()) for g in hit]

    def fetch_messages(
        self,
        group: GroupInfo,
        since: datetime,
        until: datetime,
        limit: int = 2000,
    ) -> list[Message]:
        if limit <= 0:
            return []
        if until <= since:
            return []

        # 定位群：优先 username，其次显示名/备注
        target = None
        for g in MOCK_GROUPS:
            if group.username and g.username == group.username:
                target = g
                break
            if group.name and g.name == group.name:
                target = g
                break
            if group.remark and g.remark == group.remark:
                target = g
                break
        if target is None:
            raise WeChatSourceError(
                f"模拟源里没有群 {group.name!r}；可用群：{'、'.join(g.name for g in MOCK_GROUPS)}"
            )

        since_ts = _compare_key(since)
        until_ts = _compare_key(until)
        picked = [
            m
            for m in self._build_day(_day_of(since))
            if m.group == target.name
            and m.group_username == target.username
            and since_ts <= _compare_key(datetime.fromisoformat(m.timestamp)) < until_ts
        ]
        return picked[:limit]


def _compare_key(dt: datetime) -> float:
    """带时区/不带时区都能比较的时间戳。"""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_local_tz()).timestamp()
    return dt.timestamp()


__all__ = ["MOCK_GROUPS", "MockWeChatSource"]
