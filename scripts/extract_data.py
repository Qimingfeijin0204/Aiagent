"""从原始日报 docx 中抽取结构化数据，产出 sample-data.json。"""
import json
import sys
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

SRC = Path(sys.argv[1])
OUT = Path(sys.argv[2])

doc = Document(str(SRC))


def tc_text(tc):
    return "".join(n.text or "" for n in tc.iter() if n.tag.endswith("}t"))


def row_texts(tr):
    return [tc_text(tc) for tc in tr.tc_lst]


paras = doc.paragraphs


def ptext(i):
    return paras[i].text.strip()


# ---- 版头（浮动表：设备管理部 / 日期） ----
header_cell = doc.tables[0].rows[0].cells[0]
header_line = ""
for p in header_cell.paragraphs:
    if p.text.strip():
        header_line = p.text
for nt in doc.tables[0]._tbl.iter(qn("w:tbl")):
    for p_el in nt.iter(qn("w:p")):
        t = "".join(n.text or "" for n in p_el.iter() if n.tag.endswith("}t"))
        if "设备管理部" in t:
            header_line = t
print("header_line:", repr(header_line))

parts = [s for s in header_line.replace("\u3000", " ").split(" ") if s.strip()]
issue_dept = parts[0] if parts else "设备管理部"
date = parts[-1] if parts else ""

# ---- 统计矩阵 ----
matrix_tbl = doc.tables[1]
matrix_rows = []
for tr in matrix_tbl._tbl.tr_lst[3:16]:
    cells = row_texts(tr)
    unit = cells[0].strip()
    nums = [int(c.strip()) if c.strip() else 0 for c in cells[1:19]]
    matrix_rows.append({"unit": unit, "cells": nums})
    assert sum(nums) == int(cells[19].strip()), (unit, nums, cells[19])

# ---- 检修作业明细 ----
detail_tbl = doc.tables[2]
detail_items = []
for tr in detail_tbl._tbl.tr_lst[1:]:
    c = row_texts(tr)
    detail_items.append(
        {
            "no": int(c[0].strip()),
            "unit": c[1].strip(),
            "specialty": c[2].strip(),
            "work_type": c[3].strip(),
            "voltage": c[4].strip(),
            "location": c[5].strip(),
            "content": c[6].strip("\n"),
            "start_time": c[7].strip(),
            "end_time": c[8].strip(),
            "risk_level": c[9].strip(),
            "personnel": int(c[10].strip()),
        }
    )

data = {
    "issue_dept": issue_dept,
    "date": date,
    "substation_status": ptext(4),
    "substation_tracking": ptext(6),
    "dc_status": ptext(9),
    "dc_tracking": ptext(11),
    "transmission_status": ptext(14),
    "transmission_tracking": ptext(16),
    "distribution_status": "\n".join(ptext(i) for i in (19, 20, 21)),
    "distribution_tracking": ptext(23),
    "hydro_status": ptext(26),
    "hydro_tracking": ptext(28),
    "work_overview": ptext(31),
    "work_site_matrix": matrix_rows,
    "level2_work_text": ptext(33),
    "switching_work_text": ptext(35),
    "construction_overview": ptext(37),
    "weather_text": ptext(39),
    "activity_text_yesterday": ptext(41),
    "activity_text_today": ptext(42),
    "detail_date": ptext(43).replace("检修作业现场明细表", ""),
    "detail_items": detail_items,
}

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

print("matrix units:", len(matrix_rows), "total:", sum(sum(r["cells"]) for r in matrix_rows))
print("detail items:", len(detail_items))
print("wrote", OUT)
