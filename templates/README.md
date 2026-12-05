# 生产管控日报 · 模板包

把 `12月5日生产管控日报(3).doc` 逆向成一套**可数据驱动、可复现同版式**的模板，
后续制作 DSH 插件时，插件只需要产出数据 JSON，不需要碰排版。

## 文件清单

| 文件 | 作用 |
| --- | --- |
| `templates/生产管控日报-模板.docx` | 模板本体。原文档的版式、字体、自动编号、分节（A4 纵向 + 横向明细表）、红色版头线全部保留，可变内容替换为占位符 |
| `templates/template-spec.md` | 占位符与数据字段的对应关系、矩阵 18 列顺序 |
| `templates/template-schema.json` | 数据 JSON 的结构约束，可用于渲染前校验 |
| `templates/sample-data.json` | 用原日报内容反抽出的完整样例数据（13 个单位行、62 条明细） |
| `scripts/render_daily_report.py` | **渲染器**，模板 + JSON → 日报 docx。零第三方依赖（只用 python-docx） |
| `scripts/build_template.py` | 从一份已完成日报重建模板（换格式/改栏目时用） |
| `scripts/extract_data.py` | 从一份已完成日报反抽数据 JSON（做历史数据迁移时用） |
| `scripts/verify_render.py` | 逐段/逐表比对两份 docx，回归验证用 |
| `output/生产管控日报-样例.docx` | 用样例数据渲染出的成品，可直接对照原文件 |
| `output/preview_sample.pdf` | 成品 PDF（24 页，与原报页数一致） |

## 快速使用

```bash
PY="C:\\Users\\Admin\\.dsh\\dsh-runtimes\\dsh-primary-runtime\\dependencies\\python\\python.exe"

# 渲染
"$PY" scripts/render_daily_report.py \
      templates/生产管控日报-模板.docx \
      templates/sample-data.json \
      output/生产管控日报.docx
```

渲染器会做三件事：填标量、按 `{{#each:...}}` 展开明细行、按单位数组重建统计矩阵
（行小计、列小计、合计、总计全部自动求和）。有占位符没喂数据时直接报错并列出名字，
不会产出半成品。

## 与 DSH 插件对接

插件侧只需要做两件事：**采集/整理数据** → **调用渲染**。

- 数据入口按 `templates/template-schema.json` 组装，落盘为 UTF-8 JSON；
- 渲染建议直接用子进程调用 `render_daily_report.py`（Python 已随 DSH 运行时提供，
  路径见 `load_workspace_dependencies`），插件不用实现排版；
- 如果插件必须是纯 TS 实现，需要移植的只是三个 XML 操作：
  `replace_in_para`（跨 `w:t` 替换，保留格式）、`render_loops`（克隆表格行）、
  `render_matrix`（克隆单位行 + 求和）。模板本身与语言无关。

注意：替换必须落在 `w:t` 文本节点上，**不要用 `run.text = ...` 整段赋值**。
原文档版头有一条 VML 红线画在一个 run 里，整段赋值会把这条线连图形一起删掉
（本模板构建过程中踩过这个坑，已用文本节点级替换规避）。

## 版式保真情况

用 `sample-data.json` 回填渲染后与原文件逐项比对：

- 正文 48 段，段落文本差异 **0** 处；
- 3 张表格（1 行版头浮动表、18 行统计矩阵、63 行明细表）逐行逐格一致，含自动求和结果；
- 第 1 页导出 PDF 后与原稿逐像素一致；
- 总页数 24 页，与原稿一致。

唯一的有意改进：明细表表头行设置了“跨页重复”（原稿第 6 页起无表头）。

## 改动/扩展建议

- 换栏目（如增加“五、消防风险”）：直接在 Word 里编辑模板，按同样语法加 `{{字段}}`，
  再到 `template-schema.json` 补一条即可，渲染器无需改动。
- 换单位清单：模板里矩阵只有一行“单位模板行”，单位由数据数组决定，增删单位不用改模板。
- 重建模板：`build_template.py` 里的 `SCALAR_TOKENS`（段落序号 → 占位符）与
  `PARAS_TO_DELETE` 是按当前文档结构写死的；源文结构变了要同步调整。
