"""Markdown / 纯文本渲染器，以及全格式共用的占位符解析逻辑.

占位符语法（Markdown 与 docx 通用）::

    {{date}}            报告日期
    {{generated_at}}    生成时间
    {{message_count}}   消息总数
    {{groups}}          所有群摘要块（群名 / 消息数 / 参与人数 / 时间范围 / 要点）
    {{group:群名}}      指定群的摘要块
    {{messages}}        全部群的消息明细
    {{messages:群名}}   指定群的消息明细
    {{warn}}            采集告警
    {{var:key}}         取 RenderContext.variables[key]

未知占位符不会被删除，而是**原样保留**，并把告警追加到 ``RenderContext.warn``
（不抛异常），保证模板作者能发现拼写问题，同时报告仍可交付。

本文件同时被 ``wdr.report.docx_render`` / ``wdr.report.xlsx_render`` 复用：
``find_placeholders`` / ``render_placeholders`` / ``group_block_text`` 等函数
保证三种格式的占位符语义完全一致。
"""
from __future__ import annotations

import re
from pathlib import Path

from wdr.models import GroupBlock, RenderContext
from wdr.report.aggregate import format_message_line, group_display_name
from wdr.report.base import ReportError, ReportRenderer

#: 占位符正则：``{{ key }}``，允许 key 内含空格（如 ``{{ group:产品研发群 }}``）。
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}\n]+?)\s*\}\}")

#: 未知占位符告警前缀。
UNKNOWN_PLACEHOLDER_PREFIX = "未知占位符已保留原样"

_EMPTY_GROUPS = "（无群数据）"
_EMPTY_MESSAGES = "（本时段无消息）"
_EMPTY_WARN = "无"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def read_template_text(path: Path) -> str:
    """读取文本模板（UTF-8 / UTF-8 BOM / GBK 兜底），失败抛 ``ReportError``。"""
    target = Path(path)
    try:
        raw = target.read_bytes()
    except OSError as exc:
        raise ReportError(f"无法读取模板文件 {target}：{exc}") from exc
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ReportError(f"模板文件编码无法识别（请保存为 UTF-8）：{target}")


def _group_map(context: RenderContext) -> dict[str, GroupBlock]:
    return {block.name: block for block in context.groups}


def find_placeholders(text: str) -> list[str]:
    """按出现顺序返回去重后的占位符 key 列表（不含花括号）。"""
    result: list[str] = []
    for raw in PLACEHOLDER_RE.findall(text or ""):
        key = raw.strip()
        if key and key not in result:
            result.append(key)
    return result


def remember_unknown_placeholders(context: RenderContext, unknown: list[str]) -> None:
    """把未知占位符告警追加到 ``context.warn``（去重）。"""
    for key in unknown:
        warning = f"{UNKNOWN_PLACEHOLDER_PREFIX}：{{{{{key}}}}}"
        if warning not in context.warn:
            context.warn.append(warning)


# ---------------------------------------------------------------------------
# 渲染文本块
# ---------------------------------------------------------------------------
def group_block_text(block: GroupBlock, heading: str = "###") -> str:
    """渲染单个群摘要块：群名、消息数、参与人数、时间范围、要点行。"""
    stats = block.stats or {}
    name = group_display_name(block.name)
    count = int(stats.get("count", len(block.messages)) or 0)
    senders = int(stats.get("senders", 0) or 0)
    top_senders = list(stats.get("top_senders") or [])
    time_text = (stats.get("time_range") or {}).get("text") or ""

    lines = [f"{heading} {name}".rstrip(), f"- 消息数：{count} 条"]
    sender_line = f"- 参与人数：{senders} 人"
    if top_senders:
        sender_line += f"（{'、'.join(str(item) for item in top_senders)}）"
    lines.append(sender_line)
    if time_text:
        lines.append(f"- 时间范围：{time_text}")
    else:
        lines.append("- 时间范围：无")

    digest = (block.digest or "").strip()
    if digest:
        lines.append("- 要点：")
        for raw_line in digest.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("- "):
                lines.append(f"  {line}")
            else:
                lines.append(f"  - {line}")
    else:
        lines.append("- 本时段无消息")
    return "\n".join(lines)


def groups_text(context: RenderContext) -> str:
    """所有群摘要块按顺序拼接。"""
    if not context.groups:
        return _EMPTY_GROUPS
    return "\n\n".join(group_block_text(block) for block in context.groups)


def messages_text(context: RenderContext, group_name: str | None = None) -> str:
    """消息明细：``群名`` + 「时间 发送者：文本」列表；可按群过滤。"""
    if group_name is not None:
        block = _group_map(context).get(group_name)
        blocks = [block] if block is not None else []
    else:
        blocks = list(context.groups)

    sections: list[str] = []
    for block in blocks:
        if block is None:
            continue
        lines = [f"**{group_display_name(block.name)}**"]
        if block.messages:
            lines.extend(f"- {format_message_line(message)}" for message in block.messages)
        else:
            lines.append(f"- {_EMPTY_MESSAGES}")
        sections.append("\n".join(lines))
    return "\n\n".join(sections) if sections else _EMPTY_MESSAGES


def warn_text(context: RenderContext) -> str:
    """采集告警列表。"""
    warnings = [str(item).strip() for item in (context.warn or []) if str(item).strip()]
    if not warnings:
        return _EMPTY_WARN
    return "\n".join(f"- {item}" for item in warnings)


# ---------------------------------------------------------------------------
# 占位符解析
# ---------------------------------------------------------------------------
def resolve_placeholder(key: str, context: RenderContext) -> str | None:
    """解析单个占位符；未知时返回 ``None``（调用方负责保留原样并告警）。"""
    raw = (key or "").strip()
    if not raw:
        return None
    normalized = raw.replace("：", ":")
    lowered = normalized.lower()

    if lowered == "date":
        return str(context.date or "")
    if lowered == "generated_at":
        return str(context.generated_at or "")
    if lowered == "message_count":
        return str(context.message_count)
    if lowered == "groups":
        return groups_text(context)
    if lowered == "messages":
        return messages_text(context)
    if lowered == "warn":
        return warn_text(context)

    if lowered.startswith("group:"):
        name = normalized.split(":", 1)[1].strip()
        block = _group_map(context).get(name)
        return group_block_text(block) if block is not None else None
    if lowered.startswith("messages:"):
        name = normalized.split(":", 1)[1].strip()
        block = _group_map(context).get(name)
        return messages_text(context, block.name) if block is not None else None
    if lowered.startswith("var:"):
        var_key = normalized.split(":", 1)[1].strip()
        if var_key in (context.variables or {}):
            return str(context.variables[var_key])
        return None
    return None


def render_placeholders(text: str, context: RenderContext) -> tuple[str, list[str]]:
    """替换文本中的占位符，返回 ``(渲染结果, 未知占位符 key 列表)``。

    未知占位符原样保留（不抛异常），由调用方通过
    ``remember_unknown_placeholders`` 汇总到 ``context.warn``。
    """
    unknown: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        try:
            value = resolve_placeholder(key, context)
        except Exception:  # noqa: BLE001 - 占位符解析失败不应中断整篇报告
            value = None
        if value is None:
            if key not in unknown:
                unknown.append(key)
            return match.group(0)
        return value

    return PLACEHOLDER_RE.sub(_replace, text or ""), unknown


# ---------------------------------------------------------------------------
# 渲染器实现
# ---------------------------------------------------------------------------
class MarkdownRenderer(ReportRenderer):
    """Markdown 模板渲染器（扩展名 ``.md`` / ``.markdown``）。"""

    formats: tuple[str, ...] = ("md", "markdown")
    format_name = "md"
    suffixes: tuple[str, ...] = (".md", ".markdown")

    @classmethod
    def supports(cls, path: Path) -> bool:
        return Path(path).suffix.lower() in cls.suffixes

    def analyze(self, template: Path) -> dict:
        """解析 Markdown 模板：标题作为 sections，占位符去重，preview 取前 400 字。"""
        text = read_template_text(template)
        sections = [
            line.strip().lstrip("#").strip()
            for line in text.splitlines()
            if line.lstrip().startswith("#") and line.strip().lstrip("#").strip()
        ]
        return {
            "format": self.format_name,
            "sections": sections,
            "placeholders": find_placeholders(text),
            "preview": text[:400],
        }

    def render(self, template: Path, context: RenderContext, out_path: Path) -> Path:
        """占位符渲染并写出 UTF-8 文本文件。"""
        text = read_template_text(template)
        rendered, unknown = render_placeholders(text, context)
        remember_unknown_placeholders(context, unknown)
        target = Path(out_path)
        try:
            target.write_text(rendered, encoding="utf-8")
        except OSError as exc:
            raise ReportError(f"无法写入日报文件 {target}：{exc}") from exc
        return target


class TextRenderer(MarkdownRenderer):
    """纯文本模板渲染器（扩展名 ``.txt``）：语法与 Markdown 相同。"""

    formats: tuple[str, ...] = ("txt",)
    format_name = "txt"
    suffixes: tuple[str, ...] = (".txt",)

    def analyze(self, template: Path) -> dict:
        """纯文本没有标题语法，sections 恒为空列表。"""
        text = read_template_text(template)
        return {
            "format": self.format_name,
            "sections": [],
            "placeholders": find_placeholders(text),
            "preview": text[:400],
        }


__all__ = [
    "PLACEHOLDER_RE",
    "MarkdownRenderer",
    "TextRenderer",
    "find_placeholders",
    "group_block_text",
    "groups_text",
    "messages_text",
    "read_template_text",
    "remember_unknown_placeholders",
    "render_placeholders",
    "resolve_placeholder",
    "warn_text",
]
