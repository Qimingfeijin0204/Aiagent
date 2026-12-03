# -*- coding: utf-8 -*-
"""《生产管控日报》作业计划 xlsx → 统计表 / 明细表 / 风险统计（确定性解析）。

数据来源：微信群每天发的
``国网黑龙江省电力有限公司作业计划（YYYY年MM月DD日-YYYY年MM月DD日）.xlsx``

- sheet「周计划作业信息」：第 1 行标题、第 2 行表头、第 3 行起 N 行作业明细
  （11 列，与日报「检修作业现场明细表」列一致）
- sheet「统计分析」：3 行合并表头 + 若干单位行 + 小计 + 合计
  （18 个数值列，顺序与 ``gov_report.STATS_VALUE_COLUMNS`` 一致，另有小计列）

本模块把 xlsx 直接映射成 ``gov-build`` 需要的 content 片段::

    {
      "date": "2026-11-10",
      "detail_table": {"title": "11月10日检修作业现场明细表", "rows": [[11 列], ...]},
      "stats_table":  {"rows": [{"unit": "哈尔滨", "values": [18 个整数]}, ...]},
      "risk": {
        "total_sites": 127, "total_people": 816,
        "level2_sites": 0, "level2_people": 0,
        "level3_sites": 7, "level3_people": 60,
        "level3_by_major": {"变电": 3, "配电": 3, "输电": 1},
        "switching_operations": null,   # xlsx 无此信息
      },
      "warnings": [...],
    }

设计要点
--------
1. **单位行动态**：以「统计分析」sheet 里实际有数据的单位行为准（保持 sheet 顺序，
   去掉全 0 行）。11月9日有宝泉岭没建三江，11月10日有建三江没宝泉岭 —— 不硬编码。
2. **统计表以 sheet 为准**：同时用明细表按「单位 + 作业类型 + 电压等级」规则反推，
   两者不一致时记 warning（当前两天真实数据均完全一致）。
3. **明细表文本原样**：保留单元格内 ``\\n``，仅把制表符 ``\\t`` 换成空格（与真实日报一致）。
4. **倒闸操作处数无法从 xlsx 判定**：xlsx 里没有任何「倒闸」字段，返回 None 并说明。
"""
from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

import openpyxl

from wdr.report.gov_report import DETAIL_COLUMNS, STATS_VALUE_COLUMNS

WORK_PLAN_SHEET_CANDIDATES = ("周计划作业信息", "周计划", "作业计划")
STATS_SHEET = "统计分析"

# 生产作业类型 -> (220/35 及以上列, 110/10 及以下列)；顺序与 STATS_VALUE_COLUMNS 对齐
TYPE_COLUMNS = {
    "配农网工程": (0, 1),
    "技改项目": (2, 3),
    "大修项目": (4, 5),
    "例行检修": (6, 7),
    "消缺": (8, 9),
    "业扩工程": (10, 11),
    "迁改工程": (12, 13),
    "带电作业": (14, 15),
    "发电检修改造": (16, 17),
}
# 用「35千伏及以上 / 10千伏」分列的类型（10kV 进右列，其它电压都进「35千伏及以上」）
LOW_VOLTAGE_TYPES = ("配农网工程", "技改项目", "业扩工程")
# 用「220千伏及以上 / 110千伏及以下」分列的类型
HIGH_VOLTAGE_TYPES = ("大修项目", "例行检修", "消缺", "迁改工程", "带电作业", "发电检修改造")

# 主管单位（第一条，"/" 前）→ 统计表单位名；未列出的按「国网X供电公司」规则提取
UNIT_SPECIAL = {
    "国网黑龙江水电总厂": "牡水厂",
    "国网黑龙江超高压公司": "超高压公司",
}
# 与 gov_report.STATS_UNIT_ORDER 相同顺序，仅用于校验/展示，不用于过滤
_KNOWN_UNIT_ORDER = [
    "哈尔滨", "齐齐哈尔", "牡丹江", "佳木斯", "大庆", "鸡西", "双鸭山", "伊春",
    "七台河", "鹤岗", "黑河", "绥化", "大兴安岭", "超高压公司", "红兴隆",
    "建三江", "兴凯湖", "宝泉岭", "九三", "牡水厂",
]
_MAJOR_ORDER = ("变电", "配电", "输电", "水电")
_LEVEL2_SET = {"二级", "2级", "Ⅱ级", "II级", "ii级"}
_LEVEL3_SET = {"三级", "3级", "Ⅲ级", "III级", "iii级"}

_DATE_IN_NAME_RE = re.compile(r"（(\d{4})年(\d{1,2})月(\d{1,2})日\s*[-–—~]\s*(\d{4})年(\d{1,2})月(\d{1,2})日）")


class GovTablesError(Exception):
    """解析失败（给用户可读的中文信息）。"""


# --------------------------------------------------------------------------- #
# 基础转换
# --------------------------------------------------------------------------- #
def _text(v) -> str:
    """单元格值 -> 文本（时间格式化、整数去掉 .0、制表符换空格）。"""
    if v is None:
        return ""
    if isinstance(v, _dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, _dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, bool):
        return "1" if v else ""
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return str(v)
    s = str(v)
    return s.replace("\t", " ")


def _int(v) -> int:
    if v is None or v == "":
        return 0
    if isinstance(v, (int,)):
        return int(v)
    if isinstance(v, float):
        return int(v)
    s = str(v).strip()
    if s == "":
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def _kv(voltage: str) -> float | None:
    """电压等级文本 -> kV 数值（10kV（20kV）→10；±120kV→120；0.4kV→0.4）。"""
    s = (voltage or "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*kV", s)
    if m:
        return float(m.group(1))
    return None


def unit_of(org: str) -> str:
    """主管单位（可能含「/」分子公司）-> 统计表单位名。"""
    first = (org or "").split("/")[0].strip()
    if not first:
        return ""
    if first in UNIT_SPECIAL:
        return UNIT_SPECIAL[first]
    m = re.match(r"国网(.+?)供电公司.*", first)
    if m:
        return m.group(1)
    if "超高压" in first:
        return "超高压公司"
    if "水电总厂" in first:
        return "牡水厂"
    return first


def stats_column(work_type: str, voltage: str) -> int | None:
    """作业类型 + 电压等级 -> 18 列下标（0..17）；无法归类返回 None。"""
    cols = TYPE_COLUMNS.get((work_type or "").strip())
    if cols is None:
        return None
    kv = _kv(voltage)
    if kv is None:
        return None
    hi, lo = cols
    if work_type.strip() in LOW_VOLTAGE_TYPES:
        # 10kV -> 「10千伏」；0.4kV 与 35kV 及以上 -> 「35千伏及以上」
        return lo if kv == 10 else hi
    # 220kV 及以上 -> 右列；110/66/35/0.4kV 及 ±120 -> 「110千伏及以下」
    return hi if kv >= 220 else lo


def _level_bucket(level: str) -> str | None:
    s = (level or "").strip()
    if s in _LEVEL2_SET:
        return "level2"
    if s in _LEVEL3_SET:
        return "level3"
    return None


# --------------------------------------------------------------------------- #
# 读 sheet
# --------------------------------------------------------------------------- #
def _find_sheet(wb, keywords):
    """按候选关键词找 sheet（先全名精确，再包含）。"""
    if isinstance(keywords, str):
        keywords = (keywords,)
    for kw in keywords:
        for ws in wb.worksheets:
            if ws.title == kw:
                return ws
    for kw in keywords:
        for ws in wb.worksheets:
            if kw in ws.title:
                return ws
    raise GovTablesError(f"xlsx 里没有名字含「{keywords[0]}」的 sheet（现有：{wb.sheetnames}）")


def _read_detail_rows(ws, warnings: list[str]) -> list[list[str]]:
    """读「周计划作业信息」sheet -> 明细行（11 列字符串）。"""
    header_row = None
    for r in range(1, min(ws.max_row, 10) + 1):
        if _text(ws.cell(row=r, column=1).value).strip() == "序号":
            header_row = r
            break
    if header_row is None:
        raise GovTablesError("「周计划作业信息」里找不到表头行（第 1 列应为「序号」）")

    header = [_text(ws.cell(row=header_row, column=c).value).strip() for c in range(1, 12)]
    if header[:11] != DETAIL_COLUMNS:
        warnings.append(f"明细表表头与预期不完全一致：{header[:11]}")

    rows: list[list[str]] = []
    blank_streak = 0
    for r in range(header_row + 1, ws.max_row + 1):
        vals = [ws.cell(row=r, column=c).value for c in range(1, 12)]
        if all(v is None or str(v).strip() == "" for v in vals):
            blank_streak += 1
            if blank_streak >= 3:
                break
            continue
        blank_streak = 0
        row = [_text(v) for v in vals]
        # 前 5 列（序号/单位/专业/类型/电压）去首尾空白；作业地点/内容保留内部换行，
        # 只去掉末尾多余换行（真实日报里单元格 text 不带尾部空行）
        row = [c.strip() for c in row[:5]] + [c.rstrip("\r\n") for c in row[5:]]
        row = row[:7] + [c.strip() for c in row[7:]]
        rows.append(row)
    return rows


def _read_stats_sheet(ws, warnings: list[str]) -> tuple[list[dict], list[str], list[str]]:
    """读「统计分析」sheet -> (单位行 [{unit, values}], 小计, 合计)。

    单位行：表头（含「35千伏及以上」的行）之后、到「小计」之前，逐行读取，
    跳过全 0 行（与真实日报一致）；保持 sheet 顺序。
    """
    subheader_row = None
    for r in range(1, min(ws.max_row, 10) + 1):
        for c in range(1, 8):
            if "35千伏及以上" in _text(ws.cell(row=r, column=c).value):
                subheader_row = r
                break
        if subheader_row:
            break
    if subheader_row is None:
        raise GovTablesError("「统计分析」里找不到子表头行（应含「35千伏及以上」）")

    subtotal_row = grand_row = None
    for r in range(subheader_row + 1, ws.max_row + 1):
        first = _text(ws.cell(row=r, column=1).value).strip()
        if first == "小计" and subtotal_row is None:
            subtotal_row = r
        elif first == "合计":
            grand_row = r
            break
    if subtotal_row is None:
        raise GovTablesError("「统计分析」里找不到「小计」行")

    units: list[dict] = []
    dropped: list[str] = []
    for r in range(subheader_row + 1, subtotal_row):
        name = _text(ws.cell(row=r, column=1).value).strip()
        if not name:
            continue
        vals = []
        for c in range(2, 2 + len(STATS_VALUE_COLUMNS)):
            raw = ws.cell(row=r, column=c).value
            # 空单元格输出 None（渲染为空单元格，与真实日报一致）；0 只表示真的 0
            vals.append(None if raw is None or str(raw).strip() == "" else _int(raw))
        if all((v or 0) == 0 for v in vals):
            dropped.append(name)
            continue
        units.append({"unit": name, "values": vals})

    def read_sum_row(r):
        if r is None:
            return []
        return [
            _int(ws.cell(row=r, column=c).value)
            for c in range(2, 2 + len(STATS_VALUE_COLUMNS))
        ]

    return units, read_sum_row(subtotal_row), read_sum_row(grand_row)


# --------------------------------------------------------------------------- #
# 规则反推（交叉校验用，也作为「统计表以明细为准」的兜底）
# --------------------------------------------------------------------------- #
def derive_stats_rows(detail_rows: list[list[str]]) -> tuple[list[dict], list[str]]:
    """按「单位 + 作业类型 + 电压等级」规则从明细反推统计表。

    Returns (rows 以首次出现顺序排列, warnings)
    """
    warnings: list[str] = []
    order: list[str] = []
    table: dict[str, list[int]] = {}
    for i, row in enumerate(detail_rows):
        if len(row) < 11:
            warnings.append(f"明细第 {i + 1} 行不足 11 列，已跳过")
            continue
        unit = unit_of(row[1])
        if not unit:
            warnings.append(f"明细第 {i + 1} 行主管单位为空，已跳过")
            continue
        col = stats_column(row[3], row[4])
        if col is None:
            warnings.append(
                f"明细第 {i + 1} 行无法归类：作业类型={row[3]!r} 电压等级={row[4]!r}"
            )
            continue
        if unit not in table:
            table[unit] = [0] * len(STATS_VALUE_COLUMNS)
            order.append(unit)
        table[unit][col] += 1
    return [
        # 0 输出 None：渲染为空单元格，与真实日报一致
        {"unit": u, "values": [None if v == 0 else v for v in table[u]]}
        for u in order
    ], warnings


def aggregate_risk(detail_rows: list[list[str]]) -> dict:
    """明细行 -> 风险统计。"""
    total_sites = len(detail_rows)
    total_people = sum(_int(r[10]) for r in detail_rows if len(r) >= 11)
    level2_sites = level2_people = 0
    level3_sites = level3_people = 0
    by_major: dict[str, int] = {}
    major_people: dict[str, int] = {}
    for r in detail_rows:
        if len(r) < 11:
            continue
        bucket = _level_bucket(r[9])
        if bucket == "level2":
            level2_sites += 1
            level2_people += _int(r[10])
        elif bucket == "level3":
            level3_sites += 1
            level3_people += _int(r[10])
            major = (r[2] or "").strip()
            by_major[major] = by_major.get(major, 0) + 1
            major_people[major] = major_people.get(major, 0) + _int(r[10])
    ordered_major = {m: by_major[m] for m in _MAJOR_ORDER if m in by_major}
    for m in by_major:
        if m not in ordered_major:
            ordered_major[m] = by_major[m]
    return {
        "total_sites": total_sites,
        "total_people": total_people,
        "level2_sites": level2_sites,
        "level2_people": level2_people,
        "level3_sites": level3_sites,
        "level3_people": level3_people,
        "level3_by_major": ordered_major,
        "level3_people_by_major": {m: major_people[m] for m in ordered_major},
        # xlsx 无「倒闸操作」列/关键字，无法判定；真实日报一般写 0/1 处，需另取来源
        "switching_operations": None,
        "switching_note": (
            "作业计划 xlsx 没有倒闸操作字段/关键字，无法判定"
            "「变电专业Ⅲ级及以上倒闸操作 N 处」；需从调度/OMS 或群消息补"
        ),
    }


# --------------------------------------------------------------------------- #
# 对外主入口
# --------------------------------------------------------------------------- #
def parse_work_plan(xlsx_path, date: str | None = None) -> dict:
    """解析作业计划 xlsx。

    Parameters
    ----------
    xlsx_path : xlsx 路径
    date : 报告日期 ``YYYY-MM-DD``（覆盖从文件名解析出的日期；只影响明细表标题）

    Returns
    -------
    dict
        ``{"ok": True, "date", "detail_table", "stats_table", "risk",
        "warnings", "source_path", "stats_check"}``
    """
    path = Path(xlsx_path)
    if not path.exists():
        raise GovTablesError(f"xlsx 不存在：{path}")
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise GovTablesError(f"只支持 .xlsx/.xlsm：{path}")
    try:
        wb = openpyxl.load_workbook(str(path), data_only=True, read_only=False)
    except Exception as exc:  # noqa: BLE001 - 转成可读错误
        raise GovTablesError(f"无法打开 xlsx（{path.name}）：{exc}") from exc
    try:
        return _parse_loaded_workbook(wb, path, date)
    finally:
        # Windows 上不关闭会锁文件，pytest tmp_path 清理会 PermissionError
        try:
            wb.close()
        except Exception:  # pragma: no cover - 关闭失败不影响结果
            pass


def _parse_loaded_workbook(wb, path: Path, date: str | None) -> dict:
    warnings: list[str] = []

    # ---- 日期 ----
    date_obj = None
    if date:
        date_obj = _parse_date(date)
    if date_obj is None:
        m = _DATE_IN_NAME_RE.search(path.name)
        if m:
            date_obj = _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if date_obj is None:
        warnings.append("无法从文件名/参数确定日期，明细表标题将省略日期")

    # ---- 明细 ----
    ws_detail = _find_sheet(wb, WORK_PLAN_SHEET_CANDIDATES)
    detail_rows = _read_detail_rows(ws_detail, warnings)
    if not detail_rows:
        raise GovTablesError("「周计划作业信息」没有数据行")
    detail_title = (
        f"{date_obj.month}月{date_obj.day}日检修作业现场明细表" if date_obj else None
    )

    # ---- 统计 ----
    stats_units: list[dict] = []
    stats_subtotal: list[int] = []
    stats_grand: list[int] = []
    if STATS_SHEET in wb.sheetnames:
        stats_units, stats_subtotal, stats_grand = _read_stats_sheet(
            wb[STATS_SHEET], warnings
        )
    else:
        warnings.append(f"xlsx 里没有「{STATS_SHEET}」sheet，统计表改由明细表按规则反推")
        stats_units, derive_warn = derive_stats_rows(detail_rows)
        warnings.extend(derive_warn)

    # ---- 交叉校验：明细反推 vs sheet ----
    stats_check: dict = {}
    derived, derive_warn = derive_stats_rows(detail_rows)
    warnings.extend(derive_warn)
    derived_map = {r["unit"]: r["values"] for r in derived}
    sheet_map = {r["unit"]: r["values"] for r in stats_units}
    diffs = []
    for unit, vals in sheet_map.items():
        d = derived_map.get(unit)
        if d is None:
            diffs.append(f"{unit}: sheet 有但明细反推没有")
        elif [v or 0 for v in d] != [v or 0 for v in vals]:
            diff_cols = [
                i
                for i, (a, b) in enumerate(zip(d, vals))
                if (a or 0) != (b or 0)
            ]
            diffs.append(f"{unit}: 列 {diff_cols} 不一致（sheet={vals} derived={d}）")
    for unit in derived_map:
        if unit not in sheet_map:
            diffs.append(f"{unit}: 明细反推有但 sheet 没有")
    stats_check["derived_matches_sheet"] = not diffs
    stats_check["diffs"] = diffs
    if diffs:
        warnings.append(
            "统计表与明细反推结果不一致（以 sheet 为准，请检查归类规则）：" + "；".join(diffs[:5])
        )

    # 小计/合计校验
    if stats_units and stats_subtotal:
        calc = [0] * len(STATS_VALUE_COLUMNS)
        for r in stats_units:
            for i, v in enumerate(r["values"]):
                calc[i] += v or 0
        stats_check["computed_subtotal"] = calc
        stats_check["sheet_subtotal"] = stats_subtotal
        if stats_subtotal != calc:
            warnings.append(f"「统计分析」小计行与单位行求和不同：sheet={stats_subtotal} calc={calc}")
        if stats_grand:
            stats_check["sheet_grand"] = stats_grand

    # ---- 风险 ----
    risk = aggregate_risk(detail_rows)
    warnings.append(risk["switching_note"])

    return {
        "ok": True,
        "date": date_obj.isoformat() if date_obj else None,
        "detail_table": {"title": detail_title, "rows": detail_rows},
        "stats_table": {"rows": stats_units},
        "risk": risk,
        "warnings": warnings,
        "source_path": str(path),
        "stats_check": stats_check,
    }


def _parse_date(text: str) -> _dt.date | None:
    s = str(text).strip()
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    if m:
        return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise GovTablesError(f"无法识别的日期：{text!r}（支持 YYYY-MM-DD）")


__all__ = [
    "GovTablesError",
    "parse_work_plan",
    "derive_stats_rows",
    "aggregate_risk",
    "stats_column",
    "unit_of",
    "TYPE_COLUMNS",
    "UNIT_SPECIAL",
]
