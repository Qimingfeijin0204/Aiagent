"""日报模板解析 / 规则化汇总 / 渲染引擎（负责人：report-engine）.

对外接口（CLI 与 pipeline 只依赖以下函数，签名稳定）::

    analyze_template(path) -> dict
        解析模板，返回 {"format", "sections", "placeholders", "preview"}。

    build_context(messages, groups, date, warnings) -> RenderContext
        规则化汇总（不调 LLM）：每组统计 + 中文 digest + 原始消息。

    render_report(template, ctx, out_path) -> Path
        按模板扩展名分派渲染器，写出日报文件；输出目录不存在会自动创建。

    get_renderer(path) -> ReportRenderer
        内部/测试使用的渲染器工厂，按扩展名分派。

支持的模板格式：

===========  =========================================  ==========================
扩展名        渲染器                                     填充方式
===========  =========================================  ==========================
``.md``       ``MarkdownRenderer``                      占位符替换
``.markdown`` ``MarkdownRenderer``                      占位符替换
``.txt``      ``TextRenderer``                          占位符替换（纯文本）
``.docx``     ``DocxRenderer``                          占位符替换 + 标题段落填充
``.xlsx``     ``XlsxRenderer``                          单元格占位符替换（可选）
===========  =========================================  ==========================

模板缺失、格式不支持、渲染/写盘失败，统一抛 ``wdr.report.base.ReportError``；
未知占位符不抛错，原样保留并追加到 ``RenderContext.warn``。
"""
from __future__ import annotations

from pathlib import Path

from wdr.models import GroupInfo, Message, RenderContext
from wdr.report.aggregate import (
    PROBLEM_RE,
    PLAN_RE,
    build_context,
    build_digest,
    build_group_stats,
    extract_keywords,
)
from wdr.report.base import ReportError, ReportRenderer
from wdr.report.docx_render import DocxRenderer
from wdr.report.md import MarkdownRenderer, TextRenderer
from wdr.report.xlsx_render import XlsxRenderer

_RENDERERS: tuple[type[ReportRenderer], ...] = (
    MarkdownRenderer,
    TextRenderer,
    DocxRenderer,
    XlsxRenderer,
)

#: 所有支持的模板扩展名（不含点），供 CLI 提示用。
SUPPORTED_FORMATS: tuple[str, ...] = tuple(
    fmt for renderer_cls in _RENDERERS for fmt in renderer_cls.formats
)


def get_renderer(path: str | Path) -> ReportRenderer:
    """按扩展名返回渲染器实例；不支持时抛 ``ReportError``。"""
    target = Path(path)
    for renderer_cls in _RENDERERS:
        if renderer_cls.supports(target):
            return renderer_cls()
    suffix = target.suffix or "（无扩展名）"
    supported = "、".join(f".{fmt}" for fmt in SUPPORTED_FORMATS)
    raise ReportError(f"不支持的模板格式：{suffix}；支持：{supported}")


def _check_template(path: Path) -> None:
    """校验模板路径存在且是文件。"""
    if not path.exists():
        raise ReportError(f"模板不存在：{path}")
    if not path.is_file():
        raise ReportError(f"模板路径不是文件：{path}")


def analyze_template(path: str | Path) -> dict:
    """解析模板结构，供 CLI ``analyze-template`` 与 doctor 展示。

    返回::

        {
          "format": "md" | "txt" | "docx" | "xlsx",
          "sections": ["标题", ...],
          "placeholders": ["date", "groups", ...],
          "preview": "模板前 400 字",
        }

    ``.doc`` 模板会先用 WPS/Word 转成临时 .docx 再解析。
    """
    import os
    import tempfile

    target = Path(path)
    _check_template(target)
    if target.suffix.lower() == ".doc":
        from wdr.report.doc_convert import DocConvertError, convert_document

        temp = None
        for base in (Path(tempfile.gettempdir()), Path.cwd() / "tmp"):
            try:
                base.mkdir(parents=True, exist_ok=True)
                fd, name = tempfile.mkstemp(prefix="wdr-analyze-", suffix=".docx", dir=str(base))
                os.close(fd)
                temp = Path(name)
                break
            except OSError:
                continue
        if temp is None:
            raise ReportError("找不到可写的临时目录，无法解析 .doc 模板。")
        try:
            convert_document(target, temp, "docx")
            return DocxRenderer().analyze(temp)
        except DocConvertError as exc:
            raise ReportError(f".doc 模板解析失败：{exc}") from exc
        finally:
            temp.unlink(missing_ok=True)
    return get_renderer(target).analyze(target)


def render_report(
    template: str | Path,
    ctx: RenderContext,
    out_path: str | Path,
) -> Path:
    """按模板渲染日报。

    参数:
        template: 模板文件路径，扩展名决定渲染器。
        ctx: ``build_context`` 产出的渲染上下文。
        out_path: 输出文件路径（文件名由调用方决定）。

    返回:
        实际写出的文件路径。

    异常:
        模板缺失 / 格式不支持 / 输出目录无法创建 / 渲染或写盘失败 → ``ReportError``。
    """
    target = Path(template)
    _check_template(target)
    if not isinstance(ctx, RenderContext):
        raise ReportError(f"ctx 必须是 RenderContext，收到：{type(ctx).__name__}")

    output = Path(out_path)
    if output.exists() and output.is_dir():
        raise ReportError(f"输出路径是目录而不是文件：{output}")
    renderer = get_renderer(target)

    parent = output.parent
    if not parent.exists():
        try:
            parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ReportError(f"无法创建输出目录 {parent}：{exc}") from exc

    return Path(renderer.render(target, ctx, output))


__all__ = [
    "PROBLEM_RE",
    "PLAN_RE",
    "SUPPORTED_FORMATS",
    "DocxRenderer",
    "GroupInfo",
    "MarkdownRenderer",
    "Message",
    "RenderContext",
    "ReportError",
    "ReportRenderer",
    "TextRenderer",
    "XlsxRenderer",
    "analyze_template",
    "build_context",
    "build_digest",
    "build_group_stats",
    "extract_keywords",
    "get_renderer",
    "render_report",
]
