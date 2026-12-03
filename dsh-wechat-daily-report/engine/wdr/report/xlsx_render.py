"""Excel (.xlsx) 渲染器（可选）：替换单元格里的占位符.

用法与 Markdown / Word 一致：把 ``{{date}}``、``{{groups}}`` 等写进单元格，
渲染时按同一套占位符语法替换；多行内容保留在单元格内（可自行设置自动换行）。

支持的模板格式为 ``.xlsx``。注意：openpyxl 读写会丢弃部分高级对象
（图表、图片、数据透视表），因此本格式定位为「简单表格日报 / 数据透出」，
需要保留复杂样式时请优先使用 Markdown 或 Word 模板。

未安装 openpyxl 时本渲染器会抛 ``ReportError``，不影响 md / txt / docx。
"""
from __future__ import annotations

from pathlib import Path

from wdr.models import RenderContext
from wdr.report.base import ReportError, ReportRenderer
from wdr.report.md import (
    find_placeholders,
    remember_unknown_placeholders,
    render_placeholders,
)

try:  # pragma: no cover - 依赖缺失时仍可正常使用其它渲染器
    from openpyxl import load_workbook

    _XLSX_IMPORT_ERROR: Exception | None = None
except ImportError as exc:  # pragma: no cover
    load_workbook = None  # type: ignore[assignment]
    _XLSX_IMPORT_ERROR = exc


def _require_openpyxl() -> None:
    """确认 openpyxl 可用，否则抛可读的 ``ReportError``。"""
    if load_workbook is None:
        raise ReportError(
            "未安装 openpyxl，无法处理 .xlsx 模板；请先执行 "
            "`pip install openpyxl`（或重新安装 requirements.txt）"
        ) from _XLSX_IMPORT_ERROR


class XlsxRenderer(ReportRenderer):
    """Excel 模板渲染器（扩展名 ``.xlsx``）。"""

    formats: tuple[str, ...] = ("xlsx",)
    format_name = "xlsx"
    suffixes: tuple[str, ...] = (".xlsx",)

    @classmethod
    def supports(cls, path: Path) -> bool:
        return Path(path).suffix.lower() in cls.suffixes

    def analyze(self, template: Path) -> dict:
        """解析表格模板：sheet 名作为 sections，占位符去重，preview 取前 400 字。"""
        workbook = self._open_workbook(template)
        try:
            sections = [sheet.title for sheet in workbook.worksheets]
            texts = [
                str(cell.value).strip()
                for sheet in workbook.worksheets
                for row in sheet.iter_rows()
                for cell in row
                if cell.value is not None and str(cell.value).strip()
            ]
            full_text = "\n".join(texts)
            return {
                "format": self.format_name,
                "sections": sections,
                "placeholders": find_placeholders(full_text),
                "preview": full_text[:400],
            }
        finally:
            workbook.close()

    def render(self, template: Path, context: RenderContext, out_path: Path) -> Path:
        """替换所有 sheet 中的占位符并另存为 ``out_path``。"""
        workbook = self._open_workbook(template)
        unknown: list[str] = []
        try:
            for sheet in workbook.worksheets:
                for row in sheet.iter_rows():
                    for cell in row:
                        value = cell.value
                        if not isinstance(value, str) or "{{" not in value:
                            continue
                        rendered, missing = render_placeholders(value, context)
                        for key in missing:
                            if key not in unknown:
                                unknown.append(key)
                        if rendered != value:
                            cell.value = rendered
            remember_unknown_placeholders(context, unknown)
            target = Path(out_path)
            try:
                workbook.save(str(target))
            except OSError as exc:
                raise ReportError(f"无法写入 Excel 日报 {target}：{exc}") from exc
            except Exception as exc:  # noqa: BLE001 - openpyxl 可能抛序列化异常
                raise ReportError(f"保存 Excel 日报失败 {target}：{exc}") from exc
            return target
        finally:
            workbook.close()

    @staticmethod
    def _open_workbook(template: Path):
        """打开 xlsx 模板，失败抛 ``ReportError``。"""
        _require_openpyxl()
        target = Path(template)
        if not target.is_file():
            raise ReportError(f"模板不存在或不是文件：{target}")
        try:
            return load_workbook(str(target))
        except Exception as exc:  # noqa: BLE001 - 损坏的 xlsx 会抛各种 zip/xml 异常
            raise ReportError(f"无法打开 Excel 模板 {target}：{exc}") from exc


__all__ = ["XlsxRenderer"]
