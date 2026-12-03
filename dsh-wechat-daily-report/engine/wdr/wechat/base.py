"""微信消息源适配器契约.

任何消息源（真实微信 / 模拟数据 / 本地 JSON 导出）都实现 ``WeChatSource``。
调用方（pipeline、CLI）只依赖本文件定义的接口。

负责人：wechat-adapter。其余模块请勿修改本文件签名。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from wdr.models import GroupInfo, Message


class WeChatSourceError(RuntimeError):
    """消息源不可用（微信未运行 / 未登录 / 版本不兼容 / 密钥取不到等）。"""


class WeChatSource(ABC):
    """微信群消息源。所有方法失败时应抛 ``WeChatSourceError`` 并带可读原因。"""

    name = "base"

    @abstractmethod
    def health(self) -> dict:
        """自检：返回 {ok, detail, wechat_version?, db_path?, key_ok?, ...}。"""

    @abstractmethod
    def list_groups(self, query: str = "") -> list[GroupInfo]:
        """列出群聊；``query`` 非空时按名称/备注模糊过滤。"""

    @abstractmethod
    def fetch_messages(
        self,
        group: GroupInfo,
        since: datetime,
        until: datetime,
        limit: int = 2000,
    ) -> list[Message]:
        """取 ``group`` 在 [since, until) 内的消息，按时间升序返回。"""


def create_source(config) -> WeChatSource:
    """按配置创建消息源。

    ``config`` 为 ``wdr.config.WeChatConfig``，含 ``source``（replica|mock|json）
    以及各源自己的参数。实现放在 ``wdr/wechat/__init__.py``。
    """
    from wdr.wechat import build_source

    return build_source(config)
