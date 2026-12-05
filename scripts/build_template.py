"""把原始日报 docx 改造成占位符模板，完整保留版式/编号/分节/表格/图形。

用法:
    python build_template.py <源docx> <输出模板docx>

模板占位符约定见 render_daily_report.py 的模块文档。
本脚本是一次性模板构建工具；渲染模板请用 render_daily_report.py。
"""
import sys
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_daily_report import (  # noqa: E402
    para_text,
    replace_in_para,
    set_para_text,
)

SCALAR_TOKENS = {
    4: "{{substation_status}}",
    6: "{{substation_tracking}}",
    9: "{{dc_status}}",
    11: "{{dc_tracking}}",
    14: "{{transmission_status}}",
    16: "{{transmission_tracking}}",
    19: "{{distribution_status}}",
    23: "{{distribution_tracking}}",
    26: "{{hydro_status}}",
    28: "{{hydro_tracking}}",
    31: "{{work_overview}}",
    33: "{{level2_work_text}}",
    35: "{{switching_work_text}}",
    37: "{{construction_overview}}",
    39: "{{weather_text}}",
    41: "{{activity_text_yesterday}}",
    42: "{{activity_text_today}}",
}
# 配网说明原文占 3 段，模板只留 1 段占位符，其余删除（渲染时按 \n 自动拆段）
PARAS_TO_DELETE = [20, 21]

DETAIL_TOKENS = [
    "{{no}}", "{{unit}}", "{{specialty}}", "{{work_type}}", "{{voltage}}",
    "{{location}}", "{{content}}", "{{start_time}}", "{{end_time}}",
    "{{risk_level}}", "{{personnel}}",
]


def set_cell_text(tc, text):
    """保留首个段落首个文本 run 的格式，清掉多余段落。"""
    from docx.oxml import OxmlElement

    p_lst = tc.findall(qn("w:p"))
    for extra in p_lst[1:]:
        tc.remove(extra)
    if not p_lst:
        p = OxmlElement("w:p")
        tc.append(p)
        p_lst = [p]
    set_para_text(p_lst[0], text)


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    doc = Document(str(src))
    paras = doc.paragraphs

    # ---- 1. 版头：设备管理部 / 日期（浮动表内的嵌套表段落，含 VML 红线） ----
    found = False
    for p_el in doc.tables[0]._tbl.iter(qn("w:p")):
        text = para_text(p_el)
        if "设备管理部" in text and "2026年12月5日" in text:
            replace_in_para(p_el, "设备管理部", "{{issue_dept}}")
            replace_in_para(p_el, "2026年12月5日", "{{date}}")
            found = True
            break
    assert found, "未找到版头部门/日期段落"

    # ---- 2. 正文标量占位符 ----
    for idx, token in SCALAR_TOKENS.items():
        assert paras[idx].text.strip(), f"段落 {idx} 为空，源文档结构可能变化"
        set_para_text(paras[idx]._p, token)

    # ---- 3. 删除被合并进占位符的多余段落 ----
    for idx in PARAS_TO_DELETE:
        el = paras[idx]._p
        el.getparent().remove(el)

    # ---- 4. 附件标题 ----
    title_p = next((p for p in doc.paragraphs if "检修作业现场明细表" in p.text), None)
    assert title_p is not None, "未找到明细表标题"
    set_para_text(title_p._p, "{{detail_date}}检修作业现场明细表")

    # ---- 5. 统计矩阵表：单位模板行 + 小计行 + 合计行 ----
    matrix = doc.tables[1]
    tr_list = matrix._tbl.tr_lst
    tmpl_tr = tr_list[3]
    for i, tc in enumerate(tmpl_tr.tc_lst):
        if i == 0:
            set_cell_text(tc, "{{unit}}")
        elif i <= 18:
            set_cell_text(tc, "{{c%d}}" % (i - 1))
        elif i == 19:
            set_cell_text(tc, "{{row_total}}")
    for extra in tr_list[4:16]:
        extra.getparent().remove(extra)

    tr_list = matrix._tbl.tr_lst
    subtotal_tr, total_tr = tr_list[4], tr_list[5]
    for i, tc in enumerate(subtotal_tr.tc_lst):
        if i == 0:
            set_cell_text(tc, "小计")
        elif i <= 18:
            set_cell_text(tc, "{{sum_c%d}}" % (i - 1))
        elif i == 19:
            set_cell_text(tc, "{{sum_total}}")
    for i, tc in enumerate(total_tr.tc_lst):
        if i == 0:
            set_cell_text(tc, "合计")
        elif i <= 9:
            set_cell_text(tc, "{{sum_p%d}}" % (i - 1))
        elif i == 10:
            set_cell_text(tc, "{{sum_total}}")

    # ---- 6. 检修作业明细表：表头 + 一行循环模板行 ----
    detail = doc.tables[2]
    d_tr = detail._tbl.tr_lst
    tmpl = d_tr[1]
    for i, tc in enumerate(tmpl.tc_lst):
        set_cell_text(tc, DETAIL_TOKENS[i] if i < len(DETAIL_TOKENS) else "")
    # 循环标记放在末列，避免占用"序号"列
    last_p = tmpl.tc_lst[-1].findall(qn("w:p"))[0]
    replace_in_para(last_p, DETAIL_TOKENS[-1], DETAIL_TOKENS[-1] + "{{#each:detail_items}}")
    for extra in d_tr[2:]:
        extra.getparent().remove(extra)

    # 表头行跨页重复
    trPr = d_tr[0].find(qn("w:trPr"))
    if trPr is not None and trPr.find(qn("w:tblHeader")) is None:
        from docx.oxml import OxmlElement

        trPr.append(OxmlElement("w:tblHeader"))
        print("已为明细表表头行补加 tblHeader（跨页重复）")

    dst.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(dst))

    # ---- 自检 ----
    import re
    import zipfile

    check = Document(str(dst))
    tokens = set()
    for p in check.paragraphs:
        tokens.update(re.findall(r"\{\{[^}]+\}\}", p.text))
    for t in check.tables:
        for row in t.rows:
            for c in row.cells:
                tokens.update(re.findall(r"\{\{[^}]+\}\}", c.text))
    xml = zipfile.ZipFile(str(dst)).read("word/document.xml").decode("utf-8")
    print("模板已生成:", dst)
    print("段落数:", len(check.paragraphs), "| 表格数:", len(check.tables),
          "| VML图形数:", xml.count("<w:pict>") + xml.count("<w:pict "))
    print("占位符数:", len(tokens))


if __name__ == "__main__":
    main()
