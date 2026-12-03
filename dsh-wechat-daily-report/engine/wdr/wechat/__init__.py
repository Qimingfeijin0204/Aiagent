"""微信消息源适配器：真实微信（replica）/ 模拟数据（mock）/ 本地 JSON（json）.

对外唯一入口是 :func:`build_source`；各实现都遵循 :class:`wdr.wechat.base.WeChatSource`
契约（``health`` / ``list_groups`` / ``fetch_messages``），失败统一抛
:class:`WeChatSourceError` 并给出可操作提示。

配置来自 ``wdr.config.WeChatConfig``（也可传等价的 dict / 属性对象）::

    source: replica | mock | json
    db_storage: 微信 db_storage 目录（留空自动探测）
    json_file: data/collected-*.json 路径（json 源用，留空取 data/ 下最新）
"""
from __future__ import annotations

from typing import Any

from wdr.models import GroupInfo, Message
from wdr.wechat.base import WeChatSource, WeChatSourceError

SOURCE_CHOICES = ("replica", "mock", "json")


def _cfg_get(config: Any, key: str, default: Any = None) -> Any:
    """从 dataclass / dict / 任意带属性的配置对象取值。"""
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def build_source(config: Any) -> WeChatSource:
    """按 ``config.source`` 创建消息源。

    Args:
        config: ``wdr.config.WeChatConfig``（或含 ``source`` 等键的 dict）。

    Raises:
        WeChatSourceError: ``source`` 取值未知，或对应实现不可用（如未装
            wechatauto-replica）。真正的微信连接问题留到调用
            ``health()`` / ``list_groups()`` / ``fetch_messages()`` 时再抛，
            这样 ``wdr groups`` 能给出可读提示而不是构造即崩。
    """
    source = str(_cfg_get(config, "source", "replica") or "replica").strip().lower()
    if source == "replica":
        from wdr.wechat.replica_source import ReplicaWeChatSource

        return ReplicaWeChatSource(config)
    if source == "mock":
        from wdr.wechat.mock_source import MockWeChatSource

        return MockWeChatSource(config)
    if source == "json":
        from wdr.wechat.json_source import JsonWeChatSource

        return JsonWeChatSource(config)
    raise WeChatSourceError(
        f"未知的微信消息源：{source!r}，可选值：{' / '.join(SOURCE_CHOICES)}"
        "（改 config.yaml 的 wechat.source）"
    )


__all__ = [
    "SOURCE_CHOICES",
    "GroupInfo",
    "Message",
    "WeChatSource",
    "WeChatSourceError",
    "build_source",
]
