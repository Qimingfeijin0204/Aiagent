"""WeChat Daily Report (WDR) — 共享数据模型.

本文件是「微信消息源」与「日报渲染器」之间的唯一契约。
所有结构都必须可 JSON 序列化（`to_dict`），便于落盘审计与后续接入 LLM。

归属：Team Lead 维护。其他模块只读引用，请勿修改字段语义。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# 消息类型归一化枚举（微信原始 local_type 由各 Source 自行映射到这些值）
MESSAGE_TYPES = (
    "text",      # 文本
    "image",     # 图片
    "voice",     # 语音
    "video",     # 视频
    "file",      # 文件
    "link",      # 链接/小程序/视频号等卡片
    "quote",     # 引用/回复
    "redpacket", # 红包/转账
    "system",    # 系统提示（入群、撤回提示等）
    "other",     # 未识别
)


@dataclass
class GroupInfo:
    """一个微信群。"""

    name: str                      # 群显示名（群名或本人设置的备注）
    username: str = ""             # 微信内部 id，形如 12345678@chatroom；未知可留空
    member_count: int | None = None
    remark: str = ""               # 备注/别名，若有

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "GroupInfo":
        return GroupInfo(
            name=str(d.get("name", "")),
            username=str(d.get("username", "")),
            member_count=d.get("member_count"),
            remark=str(d.get("remark", "")),
        )


@dataclass
class Message:
    """一条群消息（已归一化）。"""

    group: str                        # 所属群显示名
    sender: str                       # 发送者显示名（群昵称优先）
    timestamp: str                    # ISO 8601 本地时间，例如 2026-11-09T14:32:01+08:00
    type: str = "text"                # MESSAGE_TYPES 之一
    text: str = ""                    # 可读文本；图片/语音通常为空
    group_username: str = ""
    sender_username: str = ""
    media_path: str = ""              # 媒体文件本地路径（可选，一般留空）
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Message":
        return Message(
            group=str(d.get("group", "")),
            sender=str(d.get("sender", "")),
            timestamp=str(d.get("timestamp", "")),
            type=str(d.get("type", "text")),
            text=str(d.get("text", "")),
            group_username=str(d.get("group_username", "")),
            sender_username=str(d.get("sender_username", "")),
            media_path=str(d.get("media_path", "")),
            extra=dict(d.get("extra") or {}),
        )


@dataclass
class CollectResult:
    """一次采集的完整结果，可直接落盘为 data/collected-<date>.json。"""

    date: str                                   # YYYY-MM-DD
    collected_at: str                           # ISO 8601
    groups: list[GroupInfo] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "collected_at": self.collected_at,
            "groups": [g.to_dict() for g in self.groups],
            "messages": [m.to_dict() for m in self.messages],
            "warnings": list(self.warnings),
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "CollectResult":
        return CollectResult(
            date=str(d.get("date", "")),
            collected_at=str(d.get("collected_at", "")),
            groups=[GroupInfo.from_dict(x) for x in d.get("groups") or []],
            messages=[Message.from_dict(x) for x in d.get("messages") or []],
            warnings=[str(x) for x in d.get("warnings") or []],
        )


@dataclass
class GroupBlock:
    """渲染上下文中的一个群段落：统计 + 原始消息 + 规则生成的摘要文本。"""

    name: str
    stats: dict[str, Any] = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)
    digest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "stats": self.stats,
            "messages": [m.to_dict() for m in self.messages],
            "digest": self.digest,
        }


@dataclass
class RenderContext:
    """交给模板渲染器的完整上下文。"""

    date: str
    generated_at: str
    groups: list[GroupBlock] = field(default_factory=list)
    warn: list[str] = field(default_factory=list)
    variables: dict[str, str] = field(default_factory=dict)   # 模板占位符的额外取值

    @property
    def message_count(self) -> int:
        return sum(len(g.messages) for g in self.groups)

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "generated_at": self.generated_at,
            "groups": [g.to_dict() for g in self.groups],
            "warn": list(self.warn),
            "variables": dict(self.variables),
            "message_count": self.message_count,
        }
