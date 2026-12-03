# -*- coding: utf-8 -*-
"""《生产管控日报》Word 渲染器（国网黑龙江版式）。

content JSON → 模板（.doc 或 .docx）→ 输出（.doc 或 .docx）。

模板：``examples/生产管控日报.template.doc``（由用户真实 .doc 保留下来，
需要时自动转换成 .docx 再填充；也兼容 .docx 模板）。输出默认 .doc，
传入 .docx 路径时输出 .docx。

占位符与 content schema 见 ``docs/gov-template-format.md``。

对外主入口：:func:`render_gov_report`；CLI：``python -m wdr gov-build ...``。
"""
from __future__ import annotations

import atexit
import copy
import datetime as _dt
import json
import logging
import os
import re
import tempfile
import uuid
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from lxml import etree

from wdr.report.doc_convert import DocConvertError, convert_document

log = logging.getLogger("wdr.report.gov_report")

XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")
WHOLE_TOKEN_RE = re.compile(r"^\{\{\s*([A-Za-z0-9_.]+)\s*\}\}$")


class GovReportError(Exception):
    """渲染失败（给用户可读的中文信息）。"""


# --------------------------------------------------------------------------- #
# schema 常量（与 docs/gov-template-format.md 保持一致）
# --------------------------------------------------------------------------- #
OPERATION_KEYS = ("substation", "dc", "transmission", "distribution", "hydro")
OPERATION_NAMES = {
    "substation": "变电设备运行情况",
    "dc": "直流设备运行情况",
    "transmission": "输电设备运行情况",
    "distribution": "配网运行情况",
    "hydro": "水电运行情况",
}

STATS_VALUE_COLUMNS = [
    "配农网工程-35千伏及以上",
    "配农网工程-10千伏",
    "技改项目-35千伏及以上",
    "技改项目-10千伏",
    "大修项目-220千伏及以上",
    "大修项目-110千伏及以下",
    "例行检修-220千伏及以上",
    "例行检修-110千伏及以下",
    "消缺-220千伏及以上",
    "消缺-110千伏及以下",
    "业扩工程-35千伏及以上",
    "业扩工程-10千伏",
    "迁改工程-220千伏及以上",
    "迁改工程-110千伏及以下",
    "带电作业-220千伏及以上",
    "带电作业-110千伏及以下",
    "发电检修改造-220千伏及以上",
    "发电检修改造-110千伏及以下",
]

# 原文统计表的单位顺序（content 可自定义顺序，但建议按此顺序以便与历史日报对比）
STATS_UNIT_ORDER = [
    "哈尔滨",
    "齐齐哈尔",
    "牡丹江",
    "佳木斯",
    "大庆",
    "鸡西",
    "双鸭山",
    "伊春",
    "七台河",
    "鹤岗",
    "黑河",
    "绥化",
    "超高压公司",
    "兴凯湖",
    "宝泉岭",
    "九三",
    "牡水厂",
]

DETAIL_COLUMNS = [
    "序号",
    "主管单位",
    "专业分类",
    "生产作业类型",
    "电压等级",
    "作业地点",
    "作业内容",
    "计划开工时间",
    "计划竣工时间",
    "风险等级",
    "现场作业人数",
]

# 段落/标量占位符 -> 默认值（缺省时用默认值并记 warning）
PARA_DEFAULTS = {
    "title": "生产管控日报",
    "department": "设备管理部",
}
for _k in OPERATION_KEYS:
    PARA_DEFAULTS[f"operation.{_k}.run"] = ["正常。"]
    PARA_DEFAULTS[f"operation.{_k}.abnormal"] = ["无。"]
PARA_DEFAULTS.update(
    {
        "risk.production_site": [],
        "risk.maintenance_level2": ["无。"],
        "risk.switching_level2": ["无。"],
        "risk.infrastructure_site": [],
        "weather.general": [],
        "weather.icing": ["无。"],
        "major_event_protection": [],
        "detail_table.title": None,  # 由日期生成
    }
)

PARA_TOKENS = list(PARA_DEFAULTS.keys())
TABLE_TOKENS = ["stats_table.rows", "detail_table.rows"]
SCALAR_TOKENS = ["title", "department", "date_cn", "detail_table.title"]


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _strip(s: str | None) -> str:
    return (s or "").strip()


def _para_text(p) -> str:
    return "".join(t.text or "" for t in p.iter(qn("w:t")))


def _cell_text(tc) -> str:
    return "\n".join(_para_text(p) for p in tc.findall(qn("w:p")))


def _best_rpr(p):
    runs = p.findall(qn("w:r"))
    for r in runs:
        txt = "".join(t.text or "" for t in r.findall(qn("w:t")))
        if txt.strip():
            rpr = r.find(qn("w:rPr"))
            if rpr is not None:
                return copy.deepcopy(rpr)
    for r in runs:
        rpr = r.find(qn("w:rPr"))
        if rpr is not None:
            return copy.deepcopy(rpr)
    return None


def _clear_runs(p) -> None:
    for child in list(p):
        if child.tag in (
            qn("w:r"),
            qn("w:hyperlink"),
            qn("w:fldSimple"),
            qn("w:ins"),
            qn("w:smartTag"),
        ):
            p.remove(child)


def _add_run(p, text: str, rpr) -> None:
    r = etree.SubElement(p, qn("w:r"))
    if rpr is not None:
        r.append(copy.deepcopy(rpr))
    t = etree.SubElement(r, qn("w:t"))
    t.text = text
    if text != text.strip():
        t.set(XML_SPACE, "preserve")


def set_para_text(p, text: str, rpr=None) -> None:
    """把段落文字替换为 text，保留 pPr 与最佳 run 格式。"""
    if rpr is None:
        rpr = _best_rpr(p)
    _clear_runs(p)
    _add_run(p, text, rpr)


def set_cell_text(tc, text: str) -> None:
    """单元格单段文本；多余段落删除，格式沿用原首段。"""
    pars = tc.findall(qn("w:p"))
    if not pars:
        pars = [etree.SubElement(tc, qn("w:p"))]
    for extra in pars[1:]:
        tc.remove(extra)
    rpr = _best_rpr(pars[0])
    if rpr is None:
        # 空单元格：借用同一行首个有格式单元格的 rPr
        tr = tc.getparent()
        while tr is not None and tr.tag != qn("w:tr"):
            tr = tr.getparent()
        if tr is not None:
            for sibling in tr.findall(qn("w:tc")):
                sp = sibling.find(qn("w:p"))
                if sp is not None:
                    rpr = _best_rpr(sp)
                    if rpr is not None:
                        break
    set_para_text(pars[0], text, rpr)


def set_cell_lines(tc, text: str) -> None:
    """单元格多段文本：``\\n`` 拆段，每段复制首段段落格式（明细表作业内容用）。"""
    text = "" if text is None else str(text)
    lines = text.split("\n") if text != "" else [""]
    pars = tc.findall(qn("w:p"))
    if not pars:
        pars = [etree.SubElement(tc, qn("w:p"))]
    for extra in pars[1:]:
        tc.remove(extra)
    proto = pars[0]
    rpr = _best_rpr(proto)
    set_para_text(proto, lines[0], rpr)
    anchor = proto
    for line in lines[1:]:
        clone = copy.deepcopy(proto)
        set_para_text(clone, line, rpr)
        anchor.addnext(clone)
        anchor = clone


def _insert_after(anchor, new):
    anchor.addnext(new)
    return new


def _fmt_value(v) -> str:
    """统计表数字/空值 -> 单元格文本。None/'' -> 空；数字保留整数。"""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else ""
    if isinstance(v, (int,)):
        return str(v)
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else str(v)
    s = str(v).strip()
    if s == "":
        return ""
    try:
        f = float(s)
    except ValueError:
        return s
    return str(int(f)) if f.is_integer() else str(f)


def _num(v) -> int:
    """统计表数值 -> int（非法值按 0 处理，由调用方记 warning）。"""
    if v is None or v == "":
        return 0
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    if s == "":
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


# --------------------------------------------------------------------------- #
# 日期
# --------------------------------------------------------------------------- #
def _parse_date(text: str | None) -> _dt.date | None:
    if not text:
        return None
    s = str(text).strip()
    today = _dt.date.today()
    if s in ("today", "今天"):
        return today
    if s in ("yesterday", "昨天"):
        return today - _dt.timedelta(days=1)
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    if m:
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise GovReportError(f"无法识别的日期：{text!r}（支持 YYYY-MM-DD / today / yesterday）")


def _date_cn(d: _dt.date) -> str:
    return f"{d.year}年{d.month}月{d.day}日"


def _date_md(d: _dt.date) -> str:
    return f"{d.month}月{d.day}日"


# --------------------------------------------------------------------------- #
# content 解析 / 归一化
# --------------------------------------------------------------------------- #
def _norm_para_list(value, default, path, warnings, notes):
    """归一化段落值：str -> [str]；list -> [str]；None -> default。"""
    if value is None:
        if default:  # 非空默认值（如 run 的「正常。」/ abnormal 的「无。」）
            warnings.append(f"content 缺少 {path}，使用默认值 {default!r}")
            notes[path] = "filled"
            return list(default)
        warnings.append(f"content 缺少 {path}，输出空段落")
        notes[path] = "empty"
        return []
    if isinstance(value, str):
        lines = [value] if value != "" else []
    elif isinstance(value, (list, tuple)):
        lines = []
        for item in value:
            if item is None:
                continue
            lines.append(str(item))
    else:
        warnings.append(f"{path} 应为字符串或字符串数组，已转为单段")
        lines = [str(value)]
    if not lines:
        notes[path] = "empty"
    else:
        notes[path] = "filled"
    return lines


def _norm_stats_rows(value, warnings):
    """统计表 rows -> [{'unit': str, 'values': [18 int]}]。"""
    rows = []
    if not value:
        warnings.append("content 未提供 stats_table.rows，统计表只保留表头，小计/合计为 0")
        return rows
    if not isinstance(value, (list, tuple)):
        warnings.append("stats_table.rows 应为数组，已忽略")
        return rows
    for i, item in enumerate(value):
        if isinstance(item, dict):
            unit = _strip(item.get("unit") or item.get("单位") or "")
            values = item.get("values")
            if values is None:
                values = item.get("value") or item.get("数据")
        elif isinstance(item, (list, tuple)):
            unit = _strip(item[0]) if item else ""
            values = list(item[1:])
        else:
            warnings.append(f"stats_table.rows[{i}] 格式不支持，已跳过")
            continue
        if not unit:
            warnings.append(f"stats_table.rows[{i}] 缺少 unit/单位，已跳过")
            continue
        vals = list(values or [])
        if len(vals) < STATS_VALUE_COLUMNS.__len__():
            missing = len(STATS_VALUE_COLUMNS) - len(vals)
            warnings.append(
                f"stats_table.rows[{i}]（{unit}）只有 {len(vals)} 个 values，补 {missing} 个空列"
            )
            vals = vals + [None] * missing
        elif len(vals) > len(STATS_VALUE_COLUMNS):
            warnings.append(
                f"stats_table.rows[{i}]（{unit}）有 {len(vals)} 个 values，多余列已忽略"
            )
            vals = vals[: len(STATS_VALUE_COLUMNS)]
        clean = []
        for j, v in enumerate(vals):
            if v is None or (isinstance(v, str) and v.strip() == ""):
                clean.append(None)  # 空值 -> 空单元格（与原件一致，不显示 0）
                continue
            try:
                n = _num(v)
            except Exception:
                n = 0
            if _fmt_value(v) != str(n):
                warnings.append(f"stats_table.rows[{i}].values[{j}]={v!r} 非数字，按 0 处理")
            clean.append(n)
        rows.append({"unit": unit, "values": clean})
    return rows


def _norm_detail_rows(value, warnings):
    rows = []
    if not value:
        warnings.append("content 未提供 detail_table.rows，明细表只保留表头")
        return rows
    if not isinstance(value, (list, tuple)):
        warnings.append("detail_table.rows 应为数组，已忽略")
        return rows
    for i, item in enumerate(value):
        if isinstance(item, dict):
            vals = [item.get(c) for c in DETAIL_COLUMNS]
            if all(v in (None, "") for v in vals):
                warnings.append(f"detail_table.rows[{i}] 为空行，已跳过")
                continue
        elif isinstance(item, (list, tuple)):
            vals = list(item)
            if len(vals) != len(DETAIL_COLUMNS):
                warnings.append(
                    f"detail_table.rows[{i}] 有 {len(vals)} 列（应为 {len(DETAIL_COLUMNS)} 列）"
                )
                vals = vals[: len(DETAIL_COLUMNS)] + [""] * max(0, len(DETAIL_COLUMNS) - len(vals))
            if all(_strip(str(v)) == "" for v in vals):
                warnings.append(f"detail_table.rows[{i}] 为空行，已跳过")
                continue
        else:
            warnings.append(f"detail_table.rows[{i}] 格式不支持，已跳过")
            continue
        rows.append(["" if v is None else str(v) for v in vals])
    return rows


def _resolve_token(content, path, date, warnings, notes):
    """按占位符路径取 content 值（含派生字段）。"""
    if path == "date_cn":
        return _date_cn(date)
    if path == "detail_table.title":
        detail = content.get("detail_table") or {}
        title = detail.get("title") if isinstance(detail, dict) else None
        if title:
            return str(title)
        return f"{_date_md(date)}检修作业现场明细表"
    if path in ("title", "department"):
        v = content.get(path)
        if v:
            return str(v)
        return PARA_DEFAULTS[path]
    if path.startswith("operation."):
        _, key, field = path.split(".")
        op = (content.get("operation") or {}).get(key) or {}
        v = op.get(field) if isinstance(op, dict) else None
        return _norm_para_list(v, PARA_DEFAULTS[path], path, warnings, notes)
    if path.startswith("risk."):
        field = path.split(".", 1)[1]
        v = (content.get("risk") or {}).get(field)
        return _norm_para_list(v, PARA_DEFAULTS[path], path, warnings, notes)
    if path.startswith("weather."):
        field = path.split(".", 1)[1]
        v = (content.get("weather") or {}).get(field)
        return _norm_para_list(v, PARA_DEFAULTS[path], path, warnings, notes)
    if path == "major_event_protection":
        v = content.get("major_event_protection")
        return _norm_para_list(v, PARA_DEFAULTS[path], path, warnings, notes)
    raise KeyError(path)


# --------------------------------------------------------------------------- #
# 模板结构操作
# --------------------------------------------------------------------------- #
def _iter_table_cells(tbl):
    for tr in tbl.findall(qn("w:tr")):
        for tc in tr.findall(qn("w:tc")):
            yield tc


def _table_has_token(tbl, token: str) -> bool:
    return any(_strip(_cell_text(tc)) == token for tc in _iter_table_cells(tbl))


def _find_token_row(tbl, token: str):
    for tr in tbl.findall(qn("w:tr")):
        for tc in tr.findall(qn("w:tc")):
            if _strip(_cell_text(tc)) == token:
                return tr
    return None


def _scan_template_tokens(doc) -> set[str]:
    tokens: set[str] = set()
    root = doc.element.body
    for t in root.iter(qn("w:t")):
        text = t.text or ""
        for m in TOKEN_RE.finditer(text):
            tokens.add(m.group(1))
    return tokens


def _expand_stats_table(tbl, rows, warnings) -> dict:
    """重建统计表数据行 + 小计/合计；返回用于 section_coverage 的信息。"""
    proto = _find_token_row(tbl, "{{stats.unit}}")
    if proto is None:
        return {"ok": False}
    anchor = proto
    for row in rows:
        clone = copy.deepcopy(proto)
        anchor.addnext(clone)
        anchor = clone
        total = sum(v for v in row["values"] if v is not None)
        fill = {"{{stats.unit}}": row["unit"], "{{stats.rowtotal}}": _fmt_value(total)}
        for i, v in enumerate(row["values"]):
            fill[f"{{{{stats.v{i}}}}}"] = _fmt_value(v)
        for tc in clone.findall(qn("w:tc")):
            token = _strip(_cell_text(tc))
            if token.startswith("{{") and token in fill:
                set_cell_text(tc, fill[token])
    proto.getparent().remove(proto)

    # 小计 / 合计
    ncol = len(STATS_VALUE_COLUMNS)
    subtotal = [0] * ncol
    for row in rows:
        for i, v in enumerate(row["values"]):
            if v is not None:
                subtotal[i] += v
    grand = sum(subtotal)
    pairs = [subtotal[i] + subtotal[i + 1] for i in range(0, ncol - 1, 2)]
    fill = {}
    for i, v in enumerate(subtotal):
        fill[f"{{{{stats.subtotal.v{i}}}}}"] = _fmt_value(v)
    fill["{{stats.subtotal.total}}"] = _fmt_value(grand)
    for i, v in enumerate(pairs):
        fill[f"{{{{stats.total.p{i}}}}}"] = _fmt_value(v)
    fill["{{stats.total.grand}}"] = _fmt_value(grand)
    filled = 0
    for tc in _iter_table_cells(tbl):
        token = _strip(_cell_text(tc))
        if token.startswith("{{") and token in fill:
            set_cell_text(tc, fill[token])
            filled += 1
    leftover = [
        _strip(_cell_text(tc))
        for tc in _iter_table_cells(tbl)
        if "{{" in _cell_text(tc)
    ]
    return {"ok": True, "rows": len(rows), "subtotal": subtotal, "total": grand, "leftover": leftover}


def _expand_detail_table(tbl, rows, warnings) -> dict:
    proto = _find_token_row(tbl, "{{detail.0}}")
    if proto is None:
        return {"ok": False}
    anchor = proto
    for row in rows:
        clone = copy.deepcopy(proto)
        anchor.addnext(clone)
        anchor = clone
        tcs = clone.findall(qn("w:tc"))
        if len(tcs) != len(DETAIL_COLUMNS):
            warnings.append(f"明细表原型行有 {len(tcs)} 个单元格（应为 11）")
        for i, tc in enumerate(tcs):
            set_cell_lines(tc, row[i] if i < len(row) else "")
    proto.getparent().remove(proto)
    leftover = [
        _strip(_cell_text(tc))
        for tc in _iter_table_cells(tbl)
        if "{{" in _cell_text(tc)
    ]
    return {"ok": True, "rows": len(rows), "leftover": leftover}


def _expand_paragraphs(body, token_map: dict, warnings) -> None:
    """把整段占位符段落展开成 1..N 个同格式段落。"""
    proto_paras = []
    for child in list(body):
        if child.tag != qn("w:p"):
            continue
        text = _strip(_para_text(child))
        m = WHOLE_TOKEN_RE.match(text)
        if not m:
            continue
        path = m.group(1)
        if path not in token_map:
            continue
        proto_paras.append((child, path))

    for p, path in proto_paras:
        value = token_map[path]
        if isinstance(value, str):
            lines = [value]
        elif isinstance(value, (list, tuple)):
            lines = [str(v) for v in value]
        else:
            lines = []
        # 段落可能携带分节符（如「重大活动保电」段落）：克隆前先摘下，
        # 展开后挂到最后一个段落上，避免每个克隆都变成分节符。
        pPr = p.find(qn("w:pPr"))
        sectPr = pPr.find(qn("w:sectPr")) if pPr is not None else None
        if sectPr is not None:
            pPr.remove(sectPr)
        if not lines:
            set_para_text(p, "")
            last = p
        else:
            set_para_text(p, lines[0])
            anchor = p
            for line in lines[1:]:
                clone = copy.deepcopy(p)
                set_para_text(clone, line)
                anchor.addnext(clone)
                anchor = clone
            last = anchor
        if sectPr is not None:
            last_pPr = last.find(qn("w:pPr"))
            if last_pPr is None:
                last_pPr = etree.Element(qn("w:pPr"))
                last.insert(0, last_pPr)
            last_pPr.append(sectPr)


def _replace_inline_tokens(doc, scalar_map: dict, warnings) -> None:
    """替换剩余行内占位符（标题、部门、日期、明细表标题等）。"""

    def replace_text(text: str) -> str:
        def sub(m):
            k = m.group(1)
            if k in scalar_map:
                return str(scalar_map[k])
            return m.group(0)

        return TOKEN_RE.sub(sub, text)

    root = doc.element.body
    for p in root.iter(qn("w:p")):
        joined = _para_text(p)
        if "{{" not in joined:
            continue
        new_joined = replace_text(joined)
        if new_joined == joined:
            continue
        runs = p.findall(qn("w:r"))
        if len(runs) == 1:
            for t in runs[0].findall(qn("w:t")):
                t.text = replace_text(t.text or "")
            continue
        # 逐 run 替换；仍有残留则整段重写（保留首 run 格式）
        left = False
        for r in runs:
            for t in r.findall(qn("w:t")):
                nt = replace_text(t.text or "")
                if nt != (t.text or ""):
                    t.text = nt
        if "{{" in _para_text(p):
            rpr = _best_rpr(p)
            _clear_runs(p)
            _add_run(p, new_joined, rpr)
            left = "{{" in new_joined
        if left:
            warnings.append(f"行内占位符无法解析：{_para_text(p)[:80]}")


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def _defer_delete(path: Path) -> None:
    """进程退出时删除临时文件（引擎进程渲染完即退出）。"""
    atexit.register(lambda p=path: p.unlink(missing_ok=True))


def _temp_docx_path() -> Path:
    """在可写的临时目录里取一个 .docx 路径（TEMP 不可写时退回 <cwd>/tmp）。"""
    for base in (Path(tempfile.gettempdir()), Path.cwd() / "tmp"):
        try:
            base.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix="wdr-", suffix=".docx", dir=str(base))
            os.close(fd)
            Path(name).unlink(missing_ok=True)
            return Path(name)
        except OSError:
            continue
    raise GovReportError("找不到可写的临时目录，无法处理 .doc 模板/输出。")


def render_gov_report(
    template_path,
    content,
    output_path=None,
    date: str | None = None,
) -> dict:
    """渲染《生产管控日报》。

    Parameters
    ----------
    template_path : 模板 docx（含 {{...}} 占位符）
    content : dict 或 JSON 文件路径/JSON 文本
    output_path : 输出 .doc / .docx 路径；省略时写到 ``<cwd>/output/生产管控日报-<date>.doc``
    date : CLI 指定的报告日期（覆盖 content.date）

    Returns
    -------
    dict: ``{"ok": True, "output": <绝对路径>, "warnings": [...], "section_coverage": {...}, "stats": {...}}``
    """
    warnings: list[str] = []
    notes: dict[str, str] = {}
    template_path = Path(template_path)
    if not template_path.exists():
        raise GovReportError(f"模板不存在：{template_path}")
    suffix = template_path.suffix.lower()
    if suffix not in (".doc", ".docx"):
        raise GovReportError(f"模板必须是 .doc 或 .docx：{template_path}")

    # .doc 模板先用 WPS/Word 转成临时 .docx，再交给 python-docx
    render_template = template_path
    if suffix == ".doc":
        render_template = _temp_docx_path()
        _defer_delete(render_template)
        try:
            convert_document(template_path, render_template, "docx")
        except DocConvertError as exc:
            raise GovReportError(f"模板 .doc 转换失败：{exc}") from exc

    if isinstance(content, (str, Path)):
        raw = Path(content)
        if raw.exists():
            try:
                content = json.loads(raw.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError as exc:
                raise GovReportError(f"content JSON 解析失败（{raw}）：{exc}") from exc
        else:
            try:
                content = json.loads(str(content))
            except json.JSONDecodeError as exc:
                raise GovReportError(f"content 既不是文件也不是合法 JSON：{exc}") from exc
    if not isinstance(content, dict):
        raise GovReportError("content 必须是 JSON 对象（dict）")

    # 未知字段：非致命，记 warning（便于发现 LLM 多输出了字段）
    known_top = {
        "schema_version",
        "date",
        "title",
        "department",
        "operation",
        "risk",
        "weather",
        "major_event_protection",
        "stats_table",
        "detail_table",
        "meta",
    }
    for k in content:
        if k not in known_top:
            warnings.append(f"content 顶层字段 {k!r} 不在 schema 中，已忽略")
    op_known = set(OPERATION_KEYS)
    if isinstance(content.get("operation"), dict):
        for k in content["operation"]:
            if k not in op_known:
                warnings.append(f"content.operation.{k} 不在 schema 中，已忽略")
    risk_known = {"production_site", "maintenance_level2", "switching_level2", "infrastructure_site"}
    if isinstance(content.get("risk"), dict):
        for k in content["risk"]:
            if k not in risk_known:
                warnings.append(f"content.risk.{k} 不在 schema 中，已忽略")
    weather_known = {"general", "icing"}
    if isinstance(content.get("weather"), dict):
        for k in content["weather"]:
            if k not in weather_known:
                warnings.append(f"content.weather.{k} 不在 schema 中，已忽略")

    # ---- 日期 ----
    date_obj = _parse_date(date) if date else None
    if date_obj is None:
        date_obj = _parse_date(content.get("date"))
    if date_obj is None:
        raise GovReportError("缺少报告日期：请在 content.date 或 --date 提供 YYYY-MM-DD")

    # ---- 模板 token 清单（用于 section_coverage）----
    doc = Document(str(render_template))
    template_tokens = _scan_template_tokens(doc)

    # ---- 解析 content ----
    token_map: dict[str, object] = {}
    for path in (
        "operation.substation.run",
        "operation.substation.abnormal",
        "operation.dc.run",
        "operation.dc.abnormal",
        "operation.transmission.run",
        "operation.transmission.abnormal",
        "operation.distribution.run",
        "operation.distribution.abnormal",
        "operation.hydro.run",
        "operation.hydro.abnormal",
        "risk.production_site",
        "risk.maintenance_level2",
        "risk.switching_level2",
        "risk.infrastructure_site",
        "weather.general",
        "weather.icing",
        "major_event_protection",
        "detail_table.title",
    ):
        token_map[path] = _resolve_token(content, path, date_obj, warnings, notes)
    scalar_map = {
        "title": str(content.get("title") or PARA_DEFAULTS["title"]),
        "department": str(content.get("department") or PARA_DEFAULTS["department"]),
        "date_cn": _date_cn(date_obj),
        "detail_table.title": token_map["detail_table.title"],
    }
    stats_rows = _norm_stats_rows(
        (content.get("stats_table") or {}).get("rows") if isinstance(content.get("stats_table"), dict) else None,
        warnings,
    )
    detail_obj = content.get("detail_table") if isinstance(content.get("detail_table"), dict) else {}
    detail_rows = _norm_detail_rows(detail_obj.get("rows"), warnings)

    # ---- 表格 ----
    stats_tbl = None
    detail_tbl = None
    for t in doc.tables:
        if stats_tbl is None and _table_has_token(t._element, "{{stats.unit}}"):
            stats_tbl = t._element
        if detail_tbl is None and _table_has_token(t._element, "{{detail.0}}"):
            detail_tbl = t._element
    stats_info: dict = {}
    detail_info: dict = {}
    if stats_tbl is None:
        warnings.append("模板中未找到统计表占位符 {{stats.unit}}，统计表未重建")
    else:
        stats_info = _expand_stats_table(stats_tbl, stats_rows, warnings)
        for item in stats_info.get("leftover") or []:
            warnings.append(f"统计表残留占位符：{item}")
    if detail_tbl is None:
        warnings.append("模板中未找到明细表占位符 {{detail.0}}，明细表未重建")
    else:
        detail_info = _expand_detail_table(detail_tbl, detail_rows, warnings)
        for item in detail_info.get("leftover") or []:
            warnings.append(f"明细表残留占位符：{item}")

    # ---- 正文段落 ----
    _expand_paragraphs(doc.element.body, token_map, warnings)

    # ---- 行内占位符 ----
    _replace_inline_tokens(doc, scalar_map, warnings)

    # ---- 输出 ----
    if output_path is None:
        output_path = Path.cwd() / "output" / f"生产管控日报-{date_obj.isoformat()}.doc"
    output_path = Path(output_path)
    out_suffix = output_path.suffix.lower().lstrip(".")
    if out_suffix not in ("doc", "docx"):
        raise GovReportError(f"输出格式只支持 .doc 或 .docx：{output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # .doc 输出：先写临时 .docx，自检后再用 WPS/Word 转成 .doc
    render_output = output_path
    if out_suffix == "doc":
        render_output = _temp_docx_path()
        _defer_delete(render_output)
    doc.save(str(render_output))

    # ---- 自检：重新打开、检查残留占位符 ----
    try:
        chk = Document(str(render_output))
    except Exception as exc:  # pragma: no cover
        raise GovReportError(f"输出 Word 无法重新打开：{exc}") from exc

    if out_suffix == "doc":
        try:
            convert_document(render_output, output_path, "doc")
        except DocConvertError as exc:
            raise GovReportError(f"日报 .doc 输出转换失败：{exc}") from exc
    output_abs = output_path.resolve()
    leftovers: list[str] = []
    for p in chk.element.body.iter(qn("w:p")):
        txt = _para_text(p)
        if "{{" in txt:
            leftovers.append(txt.strip()[:60])
    if leftovers:
        warnings.append(f"输出中仍有 {len(leftovers)} 处未替换占位符：{leftovers[:3]}")

    # ---- section_coverage ----
    coverage: dict[str, str] = {}

    def _cov(path: str) -> str:
        if path not in template_tokens:
            return "missing"
        status = notes.get(path)
        if status == "empty":
            return "empty"
        if path in token_map:
            val = token_map[path]
            if isinstance(val, (list, tuple)):
                return "filled" if val else "empty"
            if val in ("", None):
                return "empty"
            return "filled"
        return "filled"  # 标题/部门/日期等标量

    for path in PARA_TOKENS + ["date_cn"]:
        coverage[path] = _cov(path)
    coverage["stats_table.rows"] = (
        "missing" if "stats.unit" not in template_tokens else ("filled" if stats_rows else "empty")
    )
    coverage["detail_table.rows"] = (
        "missing" if "detail.0" not in template_tokens else ("filled" if detail_rows else "empty")
    )

    for path in PARA_TOKENS:
        if path not in template_tokens:
            warnings.append(f"模板缺少占位符 {path}（该栏目不会写入）")

    stats = {
        "paragraphs": len(chk.paragraphs),
        "tables": len(chk.tables),
        "stats_rows": len(stats_rows),
        "stats_total": stats_info.get("total", 0) if stats_info.get("ok") else 0,
        "detail_rows": len(detail_rows),
    }
    return {
        "ok": True,
        "output": str(output_abs),
        "date": date_obj.isoformat(),
        "warnings": warnings,
        "section_coverage": coverage,
        "stats": stats,
    }


def render_gov_report_from_files(template_path, content_path, output_path, date=None) -> dict:
    return render_gov_report(template_path, content_path, output_path, date=date)


__all__ = [
    "GovReportError",
    "render_gov_report",
    "render_gov_report_from_files",
    "STATS_UNIT_ORDER",
    "STATS_VALUE_COLUMNS",
    "DETAIL_COLUMNS",
]
