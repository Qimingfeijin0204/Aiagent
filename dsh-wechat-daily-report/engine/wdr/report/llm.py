"""LLM 摘要增强占位接口（默认关闭，禁止联网）.

本项目的日报默认**完全规则化汇总**（见 ``wdr.report.aggregate``），不依赖大模型，
也不会发起任何网络请求。本文件只预留接口形状与配置约定，方便未来接入 LLM：

* ``is_enabled(settings)``：读取配置判断是否启用（默认 ``False``）；
* ``summarize_group(block, settings)``：为一个群生成摘要（当前直接返回规则 digest）；
* ``enhance_digest(digest, settings)``：润色 / 扩写摘要（当前原样返回）；
* ``enrich_context(context, settings)``：渲染前的最后一道增强钩子（当前原样返回，
  启用时仅在 ``context.warn`` 里记录「尚未实现」提示）。

配置约定（config.yaml）::

    llm:
      enabled: false          # 默认关闭；开启后需自行实现下面的函数
      provider: deepseek
      model: deepseek-chat
      api_key: ""             # 建议用环境变量注入，不要提交到仓库
      timeout_seconds: 30

安全约束（未来实现必须遵守）：

1. 默认 ``enabled: false``；占位实现即使被开启也不会联网；
2. 只发送群摘要 / 消息文本，不发送本地路径、密钥等敏感信息；
3. 任何网络调用都必须有超时与异常兜底，失败时回退到规则 digest，绝不中断日报生成。
"""
from __future__ import annotations

from typing import Any, Mapping

from wdr.models import GroupBlock, RenderContext

#: 默认配置。
DEFAULT_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "provider": "",
    "model": "",
    "timeout_seconds": 30,
}

#: 启用占位实现时写入 context.warn 的提示语。
NOT_IMPLEMENTED_NOTICE = "LLM 摘要增强尚未实现（占位），已回退到规则化 digest"


def _llm_config(settings: Mapping[str, Any] | None) -> Mapping[str, Any]:
    """从整体配置或 ``llm`` 子配置中取出 LLM 配置段。"""
    if not settings:
        return {}
    if not isinstance(settings, Mapping):
        return {}
    nested = settings.get("llm")
    if isinstance(nested, Mapping):
        return nested
    return settings


def is_enabled(settings: Mapping[str, Any] | None = None) -> bool:
    """是否启用 LLM 增强（默认 ``False``）。"""
    return bool(_llm_config(settings).get("enabled", False))


def summarize_group(block: GroupBlock, settings: Mapping[str, Any] | None = None) -> str:
    """为一个群生成摘要；占位实现直接返回规则化 digest。

    未来接入 LLM 时在此实现「按群摘要」，失败时返回 ``block.digest``。
    """
    return block.digest


def enhance_digest(digest: str, settings: Mapping[str, Any] | None = None) -> str:
    """润色单段摘要；占位实现原样返回。"""
    return digest


def enrich_context(
    context: RenderContext, settings: Mapping[str, Any] | None = None
) -> RenderContext:
    """渲染前的增强钩子：默认原样返回；显式启用时只追加一条未实现提示。"""
    if is_enabled(settings) and NOT_IMPLEMENTED_NOTICE not in context.warn:
        context.warn.append(NOT_IMPLEMENTED_NOTICE)
    return context


__all__ = [
    "DEFAULT_SETTINGS",
    "NOT_IMPLEMENTED_NOTICE",
    "enhance_digest",
    "enrich_context",
    "is_enabled",
    "summarize_group",
]
