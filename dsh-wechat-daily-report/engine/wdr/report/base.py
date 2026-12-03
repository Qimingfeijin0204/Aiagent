"""日报渲染契约.

* ``analyze_template(path)``  解析模板结构，返回可读的模板信息（给 CLI 展示）。
* ``render_report(template, ctx, out_path)`` 按上下文生成日报文件。
* ``build_context(messages, groups, date, warnings)`` 规则化汇总（可选 LLM 后处理）。

负责人：report-engine。其余模块请勿修改本文件签名。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from wdr.models import RenderContext


class ReportError(RuntimeError):
    """模板缺失 / 格式不支持 / 占位符无法解析等。"""


class ReportRenderer(ABC):
    """一种模板格式的渲染器（Markdown / Word / Excel / 纯文本）。"""

    formats: tuple[str, ...] = ()

    @classmethod
    @abstractmethod
    def supports(cls, path: Path) -> bool:
        """能否处理该扩展名的模板。"""

    @abstractmethod
    def analyze(self, template: Path) -> dict:
        """返回模板结构信息，例如:

        {"format": "md", "sections": [...], "placeholders": [...], "preview": "..."}
        """

    @abstractmethod
    def render(self, template: Path, context: RenderContext, out_path: Path) -> Path:
        """渲染并写出文件，返回实际输出路径。"""
