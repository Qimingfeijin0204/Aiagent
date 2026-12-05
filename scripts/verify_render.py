"""比对渲染结果与原始文档的文本与关键结构是否一致。"""
import sys
from docx import Document
from docx.oxml.ns import qn


def snapshot(path):
    doc = Document(path)
    paras = [p.text for p in doc.paragraphs]
    tables = []
    for t in doc.tables:
        rows = []
        for tr in t._tbl.tr_lst:
            rows.append(["".join(n.text or "" for n in tc.iter(qn("w:t"))).strip() for tc in tr.tc_lst])
        tables.append(rows)
    return paras, tables


a_paras, a_tables = snapshot(sys.argv[1])
b_paras, b_tables = snapshot(sys.argv[2])

print("=== 段落 ===")
print("原始:", len(a_paras), "渲染:", len(b_paras))
bad = 0
for i in range(max(len(a_paras), len(b_paras))):
    x = a_paras[i] if i < len(a_paras) else "<缺失>"
    y = b_paras[i] if i < len(b_paras) else "<缺失>"
    if x.strip() != y.strip():
        bad += 1
        print(f"  差异[{i}] 原始={x.strip()!r}\n          渲染={y.strip()!r}")
print("段落差异数:", bad)

print("=== 表格 ===")
print("原始表数:", len(a_tables), "渲染表数:", len(b_tables))
for ti in range(max(len(a_tables), len(b_tables))):
    A = a_tables[ti] if ti < len(a_tables) else []
    B = b_tables[ti] if ti < len(b_tables) else []
    print(f"  表{ti}: 行 {len(A)} vs {len(B)}")
    for ri in range(max(len(A), len(B))):
        x = A[ri] if ri < len(A) else []
        y = B[ri] if ri < len(B) else []
        if x != y:
            print(f"    行{ri} 差异:\n      A={x}\n      B={y}")
