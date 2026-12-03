"""Word (.docx) 渲染器：占位符替换 + 按标题自动填充.

支持两种填充方式，可同时使用：

1. **占位符替换**：段落与表格单元格中的 ``{{...}}`` 按 Markdown 同一套语法替换；
   多行占位符（如 ``{{groups}}``）会拆成多个段落插入，尽量沿用原段落样式。
2. **按标题填充**：模板中出现「今日进展 / 完成情况」「问题 / 风险」「明日计划 / 待办」
   等标题段落时，在**该标题段落后**插入对应内容：

   * 进展类标题 → 各群摘要块；
   * 问题类标题 → 文本命中「问题|风险|阻塞|bug|报错」的消息；
   * 计划类标题 → 文本命中「明天|明日|计划|待办|下一步」的消息。

   标题匹配大小写不敏感，每个类别只填充第一次出现的标题；插入的是新段落，
   不改动模板其余段落的样式。没有内容时插入「（本时段未发现相关消息）」等占位提示。
"""
from __future__ import annotations

import re
from pathlib import Path

from wdr.models import RenderContext
from wdr.report.aggregate import PROBLEM_RE, PLAN_RE, format_message_line
from wdr.report.base import ReportError, ReportRenderer
from wdr.report.md import (
    find_placeholders,
    group_block_text,
    remember_unknown_placeholders,
    render_placeholders,
)

try:  # pragma: no cover - 依赖缺失时仍可正常使用 md/txt 渲染器
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.text.paragraph import Paragraph

    _DOCX_IMPORT_ERROR: Exception | None = None
except ImportError as exc:  # pragma: no cover
    Document = None  # type: ignore[assignment]
    OxmlElement = None  # type: ignore[assignment]
    Paragraph = None  # type: ignore[assignment]
    _DOCX_IMPORT_ERROR = exc

#: 标题类别 → 关键词（顺序即匹配优先级）。统一小写比较，中文不受影响。
_HEADING_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("progress", ("今日进展", "完成情况", "今日完成", "工作进展", "进展", "progress")),
    ("problem", ("问题与风险", "问题", "风险", "issue", "risk", "bug")),
    ("plan", ("明日计划", "明日", "待办", "下一步", "计划", "todo", "plan")),
)

#: 标题段落最大长度，避免把正文短句误判成标题。
_HEADING_MAX_CHARS = 30

#: 问题 / 计划消息最多插入条数，超出用省略提示。
_FILTERED_MAX_LINES = 20

_MARKDOWN_HEADING_RE = re.compile(r"^\s*#{1,6}\s*")


def _require_docx() -> None:
    """确认 python-docx 可用，否则抛可读的 ``ReportError``。"""
    if Document is None:
        raise ReportError(
            "未安装 python-docx，无法处理 .docx 模板；请先执行 "
            "`pip install python-docx`（或重新安装 requirements.txt）"
        ) from _DOCX_IMPORT_ERROR


def _plain_lines(markdown_text: str) -> list[str]:
    """把 Markdown 小片段转成 Word 的**单级**纯文本列表行。

    * 去掉 ``#`` 标题符与 ``**`` 加粗符；
    * 省略「要点：」这一类分组行，其下要点直接扁平化；
    * 所有 ``- xxx`` / ``  - xxx`` 统一成单级 ``• xxx``，不再保留缩进，
      避免出现「• 前缀 + 二级缩进」的重复子弹层级。
    """
    lines: list[str] = []
    for raw in (markdown_text or "").splitlines():
        line = _MARKDOWN_HEADING_RE.sub("", raw).replace("**", "").replace("__", "")
        stripped = line.strip()
        if not stripped:
            continue
        if stripped in ("要点：", "- 要点：", "• 要点："):
            continue
        for marker in ("- ", "• "):
            if stripped.startswith(marker):
                lines.append(f"• {stripped[len(marker):].strip()}")
                break
        else:
            lines.append(stripped)
    return lines


def _heading_style_name(paragraph) -> str:
    """段落样式名（例如 ``Heading 1`` / ``标题 1``）。"""
    style = getattr(paragraph, "style", None)
    return str(getattr(style, "name", "") or "")


def _is_heading_style(paragraph) -> bool:
    """是否使用 Word 标题样式。"""
    name = _heading_style_name(paragraph)
    lowered = name.lower()
    return lowered.startswith("heading") or "标题" in name


def match_heading_category(text: str) -> str | None:
    """判断一段文字属于哪个填充类别：``progress`` / ``problem`` / ``plan``。"""
    content = (text or "").strip()
    if not content or len(content) > _HEADING_MAX_CHARS:
        return None
    lowered = content.lower()
    for category, keywords in _HEADING_KEYWORDS:
        for keyword in keywords:
            if keyword.lower() in lowered:
                return category
    return None


class DocxRenderer(ReportRenderer):
    """Word 模板渲染器（扩展名 ``.docx``）。"""

    formats: tuple[str, ...] = ("docx",)
    format_name = "docx"
    suffixes: tuple[str, ...] = (".docx",)

    @classmethod
    def supports(cls, path: Path) -> bool:
        return Path(path).suffix.lower() in cls.suffixes

    # -- 模板解析 ---------------------------------------------------------
    def analyze(self, template: Path) -> dict:
        """解析 docx 模板：标题段落作为 sections，占位符去重，preview 取前 400 字。"""
        document = self._open_document(template)
        sections: list[str] = []
        texts: list[str] = []
        for paragraph in document.paragraphs:
            text = (paragraph.text or "").strip()
            if not text:
                continue
            texts.append(text)
            if _is_heading_style(paragraph) or match_heading_category(text) is not None:
                if text not in sections:
                    sections.append(text)
        texts.extend(self._table_texts(document))
        full_text = "\n".join(texts)
        return {
            "format": self.format_name,
            "sections": sections,
            "placeholders": find_placeholders(full_text),
            "preview": full_text[:400],
        }

    # -- 渲染 -------------------------------------------------------------
    def render(self, template: Path, context: RenderContext, out_path: Path) -> Path:
        """先按标题填充，再替换占位符，最后保存为 ``out_path``。"""
        document = self._open_document(template)
        self._fill_by_headings(document, context)
        unknown = self._replace_placeholders(document, context)
        remember_unknown_placeholders(context, unknown)

        target = Path(out_path)
        try:
            document.save(str(target))
        except OSError as exc:
            raise ReportError(f"无法写入 Word 日报 {target}：{exc}") from exc
        except Exception as exc:  # noqa: BLE001 - python-docx 可能抛各类序列化异常
            raise ReportError(f"保存 Word 日报失败 {target}：{exc}") from exc
        return target

    # -- 内部：打开文档 ---------------------------------------------------
    @staticmethod
    def _open_document(template: Path):
        """打开 Word 模板，失败抛 ``ReportError``。"""
        _require_docx()
        target = Path(template)
        if not target.is_file():
            raise ReportError(f"模板不存在或不是文件：{target}")
        try:
            return Document(str(target))
        except Exception as exc:  # noqa: BLE001 - 损坏的 docx 会抛 PackageNotFoundError 等
            raise ReportError(f"无法打开 Word 模板 {target}：{exc}") from exc

    @staticmethod
    def _table_texts(document) -> list[str]:
        """收集表格单元格中的文本（分析模板时用）。"""
        texts: list[str] = []
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        text = (paragraph.text or "").strip()
                        if text:
                            texts.append(text)
        return texts

    # -- 内部：按标题填充 -------------------------------------------------
    def _fill_by_headings(self, document, context: RenderContext) -> None:
        """在匹配的标题段落后插入对应内容，每个类别只填第一次出现的标题。"""
        filled: set[str] = set()
        for paragraph in list(document.paragraphs):
            text = (paragraph.text or "").strip()
            if not text:
                continue
            category = match_heading_category(text)
            if category is None or category in filled:
                continue
            # 标题样式优先；无样式时仅接受足够短的疑似标题段落
            if not _is_heading_style(paragraph) and len(text) > 20:
                continue
            filled.add(category)
            content = self._heading_content(category, context)
            if content:
                self._insert_lines_after(paragraph, content)

    @staticmethod
    def _heading_content(category: str, context: RenderContext) -> list[tuple[str, bool]]:
        """按类别生成要插入标题下方的文本行：``(文本, 是否加粗)``。"""
        if category == "progress":
            if not context.groups:
                return [("（无群数据）", False)]
            lines: list[tuple[str, bool]] = []
            for index, block in enumerate(context.groups):
                if index:
                    lines.append(("", False))
                block_lines = _plain_lines(group_block_text(block))
                for position, line in enumerate(block_lines):
                    # 每个群的第一行是群名，加粗便于阅读
                    lines.append((line, position == 0 and bool(line)))
            return lines
        if category == "problem":
            return [(line, False) for line in _filtered_message_lines(context, PROBLEM_RE)]
        if category == "plan":
            return [(line, False) for line in _filtered_message_lines(context, PLAN_RE)]
        return []

    @staticmethod
    def _insert_paragraph_after(anchor, text: str = "", style=None):
        """在 ``anchor`` 段落后插入一个新段落（不破坏其它段落样式）。"""
        new_element = OxmlElement("w:p")
        anchor._p.addnext(new_element)
        paragraph = Paragraph(new_element, anchor._parent)
        if style is not None:
            try:
                paragraph.style = getattr(style, "name", style)
            except (KeyError, TypeError, ValueError):  # pragma: no cover - 样式不存在时退回默认样式
                pass
        if text:
            paragraph.add_run(text)
        return paragraph

    def _insert_lines_after(self, anchor, lines: list[tuple[str, bool]]) -> None:
        """按顺序在锚点段落之后插入多行（每行一个段落，可选加粗）。"""
        current = anchor
        for text, bold in lines:
            current = self._insert_paragraph_after(current, text)
            if bold and current.runs:
                current.runs[0].bold = True

    # -- 内部：占位符替换 -------------------------------------------------
    def _replace_placeholders(self, document, context: RenderContext) -> list[str]:
        """替换段落 / 表格单元格里的占位符，返回未知占位符 key 列表。"""
        unknown: list[str] = []

        def handle(paragraph) -> None:
            text = paragraph.text or ""
            if "{{" not in text:
                return
            rendered, missing = render_placeholders(text, context)
            for key in missing:
                if key not in unknown:
                    unknown.append(key)
            if rendered != text:
                self._set_paragraph_text(paragraph, rendered)

        for paragraph in list(document.paragraphs):
            handle(paragraph)
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        handle(paragraph)
        return unknown

    def _set_paragraph_text(self, paragraph, text: str) -> None:
        """替换段落文本；含换行时拆成多个段落，沿用原段落样式。"""
        lines = (text or "").split("\n")
        style = getattr(paragraph, "style", None)
        runs = list(paragraph.runs)
        if runs:
            for run in runs[1:]:
                run._element.getparent().remove(run._element)
            runs[0].text = lines[0]
        else:
            paragraph.add_run(lines[0])
        anchor = paragraph
        for line in lines[1:]:
            anchor = self._insert_paragraph_after(anchor, line, style=style)


def _filtered_message_lines(context: RenderContext, pattern: re.Pattern[str]) -> list[str]:
    """筛出命中规则的消息，格式化为「群名 · 时间 发送者：文本」行。"""
    lines: list[str] = []
    for block in context.groups:
        for message in block.messages:
            if not pattern.search(message.text or ""):
                continue
            lines.append(f"• {format_message_line(message, include_group=True)}")
            if len(lines) >= _FILTERED_MAX_LINES:
                lines.append("（其余消息略）")
                return lines
    return lines or ["（本时段未发现相关消息）"]


__all__ = ["DocxRenderer", "match_heading_category"]
