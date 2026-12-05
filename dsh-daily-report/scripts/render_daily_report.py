"""生产管控日报模板渲染器（零第三方依赖，仅需 python-docx）。

用法:
    python render_daily_report.py <模板docx> <数据json> <输出docx>

模板语法
--------
{{field}}                  标量占位符；值内的 \\n 会自动拆成多段，沿用原段格式
{{#each:list_name}}        放在某表格行任一单元格，标记该行为"循环行"；
                           行内 {{col}} 引用 list_name 每个元素的字段
{{unit}} / {{c0}}…{{c17}}  统计矩阵的单位模板行；行小计自动计算
{{sum_c*}}/{{sum_p*}}/{{sum_total}}  小计行、合计行，自动求和

替换以 w:t 文本节点为单位进行，不会破坏图形(VML/DrawingML)、制表符、分页符等。
"""
import copy
import json
import re
import sys
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

TOKEN_RE = re.compile(r"\{\{([^{}]+)\}\}")
LOOP_RE = re.compile(r"\{\{#each:([A-Za-z0-9_]+)\}\}")
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


# --------------------------------------------------------------- 文本节点操作
def own_text_nodes(p_el):
    """返回段落自身的 w:t 节点（只看直属 run / 超链接内 run，忽略文本框内文字）。"""
    nodes = []

    def collect(runs_parent):
        for r in runs_parent.iterchildren(qn("w:r")):
            for child in r.iterchildren():
                if child.tag == qn("w:t"):
                    nodes.append(child)

    collect(p_el)
    for h in p_el.iterchildren(qn("w:hyperlink")):
        collect(h)
    return nodes


def para_text(p_el):
    return "".join(n.text or "" for n in own_text_nodes(p_el))


def _put(node, text):
    node.text = text
    if text != text.strip() or "  " in text:
        node.set(XML_SPACE, "preserve")


def replace_in_para(p_el, old, new):
    """跨 w:t 替换，保留原格式；不触碰非文本 run（图形/制表符等）。"""
    nodes = own_text_nodes(p_el)
    if not nodes:
        return False
    text = "".join(n.text or "" for n in nodes)
    idx = text.find(old)
    if idx < 0:
        return False
    start, end = idx, idx + len(old)
    cursor = 0
    first_done = False
    for n in nodes:
        t = n.text or ""
        s, e = cursor, cursor + len(t)
        if e > start and s < end and len(t) > 0:
            if not first_done:
                _put(n, t[: max(0, start - s)] + new + t[min(len(t), end - s) :])
                first_done = True
            else:
                _put(n, t[min(len(t), max(0, end - s)) :])
        cursor = e
    return True


def set_para_text(p_el, text):
    """整段改写，保留首个文本 run 的格式与段落内其它非文本 run。"""
    nodes = own_text_nodes(p_el)
    if not nodes:
        r = OxmlElement("w:r")
        t = OxmlElement("w:t")
        r.append(t)
        p_el.append(r)
        nodes = [t]
    _put(nodes[0], text)
    for n in nodes[1:]:
        n.text = ""


def fill_multiline(p_el, parent, token, value):
    """token 替换为 value；含换行时按原段格式克隆出多段。"""
    lines = str(value).split("\n")
    pristine = copy.deepcopy(p_el)
    replace_in_para(p_el, token, lines[0])
    anchor = p_el
    for line in lines[1:]:
        new_el = copy.deepcopy(pristine)
        anchor.addnext(new_el)
        anchor = new_el
        replace_in_para(new_el, token, line)


# ------------------------------------------------------------------- 结构遍历
def walk_paras(el):
    for child in el.iterchildren():
        if child.tag == qn("w:p"):
            yield child
        else:
            yield from walk_paras(child)


def all_tables(el):
    out = []
    for child in el.iterchildren():
        if child.tag == qn("w:tbl"):
            out.append(child)
        elif child.tag != qn("w:p"):
            out.extend(all_tables(child))
    return out


def tc_text(tc):
    return "".join(n.text or "" for n in tc.iter(qn("w:t")))


# --------------------------------------------------------------------- 渲染
def fill_cell(tc, item):
    for p_el in tc.findall(qn("w:p")):
        text = para_text(p_el)
        for marker in LOOP_RE.findall(text):
            replace_in_para(p_el, "{{#each:%s}}" % marker, "")
        for name in TOKEN_RE.findall(para_text(p_el)):
            if name.startswith("#"):
                continue
            value = item.get(name, "")
            if value is None:
                value = ""
            fill_multiline(p_el, None, "{{%s}}" % name, value)


def render_loops(doc, data):
    for tbl in all_tables(doc.element.body):
        for tr in list(tbl.tr_lst):
            txt = "".join(t.text or "" for t in tr.iter(qn("w:t")))
            m = LOOP_RE.search(txt)
            if not m:
                continue
            items = data.get(m.group(1)) or []
            base = copy.deepcopy(tr)
            anchor = tr
            for i, item in enumerate(items):
                new_tr = copy.deepcopy(base)
                anchor.addnext(new_tr)
                anchor = new_tr
                payload = dict(item)
                payload.setdefault("no", i + 1)
                for tc in new_tr.tc_lst:
                    fill_cell(tc, payload)
            tr.getparent().remove(tr)


def render_matrix(doc, data):
    rows = data.get("work_site_matrix") or []
    for tbl in all_tables(doc.element.body):
        tmpl_tr = subtotal_tr = total_tr = None
        for tr in tbl.tr_lst:
            first = tc_text(tr.tc_lst[0]).strip() if tr.tc_lst else ""
            if first == "{{unit}}":
                tmpl_tr = tr
            elif first == "小计":
                subtotal_tr = tr
            elif first == "合计":
                total_tr = tr
        if tmpl_tr is None:
            continue

        widths = len(rows[0]["cells"]) if rows else 18
        anchor = tmpl_tr
        for row in rows:
            new_tr = copy.deepcopy(tmpl_tr)
            anchor.addnext(new_tr)
            anchor = new_tr
            cells = [int(v or 0) for v in row["cells"]]
            if len(cells) != widths:
                raise ValueError("矩阵列数应为 %d，得到 %d" % (widths, len(cells)))
            set_para_text(new_tr.tc_lst[0].findall(qn("w:p"))[0], str(row["unit"]))
            for i, v in enumerate(cells):
                set_para_text(new_tr.tc_lst[1 + i].findall(qn("w:p"))[0], str(v) if v else "")
            set_para_text(new_tr.tc_lst[1 + widths].findall(qn("w:p"))[0], str(sum(cells)))
        tmpl_tr.getparent().remove(tmpl_tr)

        col_sum = [sum(int(r["cells"][i] or 0) for r in rows) for i in range(widths)]
        grand = sum(col_sum)
        if subtotal_tr is not None:
            set_para_text(subtotal_tr.tc_lst[0].findall(qn("w:p"))[0], "小计")
            for i, v in enumerate(col_sum):
                set_para_text(subtotal_tr.tc_lst[1 + i].findall(qn("w:p"))[0], str(v))
            set_para_text(subtotal_tr.tc_lst[1 + widths].findall(qn("w:p"))[0], str(grand))
        if total_tr is not None:
            set_para_text(total_tr.tc_lst[0].findall(qn("w:p"))[0], "合计")
            pairs = [col_sum[2 * i] + col_sum[2 * i + 1] for i in range(widths // 2)]
            for i, v in enumerate(pairs):
                set_para_text(total_tr.tc_lst[1 + i].findall(qn("w:p"))[0], str(v))
            set_para_text(total_tr.tc_lst[1 + len(pairs)].findall(qn("w:p"))[0], str(grand))
        return


def render_scalars(doc, data):
    containers = [doc.element.body]
    for s in doc.sections:
        for part in (s.header, s.footer, s.first_page_header, s.first_page_footer):
            try:
                containers.append(part._element)
            except Exception:
                pass
    for el in containers:
        for p_el in list(walk_paras(el)):
            text = para_text(p_el)
            if "{{" not in text:
                continue
            for name in TOKEN_RE.findall(text):
                if name.startswith("#") or name not in data:
                    continue
                value = data[name]
                fill_multiline(p_el, None, "{{%s}}" % name,
                               "" if value is None else str(value))


def cleanup(doc):
    for p_el in walk_paras(doc.element.body):
        for marker in LOOP_RE.findall(para_text(p_el)):
            replace_in_para(p_el, "{{#each:%s}}" % marker, "")


def leftover_tokens(doc):
    found = set()
    for p_el in walk_paras(doc.element.body):
        found.update(TOKEN_RE.findall(para_text(p_el)))
    return sorted(t for t in found if not t.startswith("#"))


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    tpl, data_path, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    data = json.loads(data_path.read_text(encoding="utf-8"))
    doc = Document(str(tpl))

    render_loops(doc, data)
    render_matrix(doc, data)
    render_scalars(doc, data)
    cleanup(doc)

    left = leftover_tokens(doc)
    if left:
        raise SystemExit("存在未提供数据的占位符: %s" % left)

    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    print("已生成:", out)
    print("明细行数:", len(data.get("detail_items") or []),
          "| 矩阵单位行数:", len(data.get("work_site_matrix") or []))


if __name__ == "__main__":
    main()
