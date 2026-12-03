# dsh-wechat-daily-report

DSH（DeepSeek Harness）插件：从本机指定微信群收集消息，用大模型提炼要点，再按**用户提供的 Word 模板**汇总成日报。

- 左侧栏入口：`微信日报`（`sidebar.panellist` → `main` 面板）
- Host 半部：调用 WDR Python 引擎（`doctor / groups / collect / attachments / gov-tables / build`），用 `ctx.llm` 提炼内容，注册 `wechat_report_*` Agent 工具，并暴露 `POST /wechat-daily-report/api/*` 给面板
- Client 半部：群列表刷新与多选、报告日期、模板上传/填写、输出目录、参考日报来源、生成/仅采集/保存默认配置、结果与警告展示

## 模板与产物

- 日报模板默认 **`.doc`**：面板「上传模板」支持 `.doc / .docx`（最大 10MB），也支持直接填写本机路径。
- 默认模板：`engine/examples/生产管控日报.template.doc`（引擎默认配置 `engine/config.yaml` 也指向它）。
- 生成产物默认 **`.doc`**：`output/生产管控日报-<date>.doc`；传入 `.docx` 输出路径时也会生成 `.docx`。
- `.doc` 与 `.docx` 之间的转换由引擎调用本机 WPS / Microsoft Word（COM）完成；缺少两者时转换会给出明确错误。

## 目录

```
index.js                Host 插件（apply + 工具 + HTTP 入口）
client.js               左侧栏面板与主面板
lib/engine.js           引擎进程调用与配置归一化
lib/pipeline.js         采集 → 附件/统计表 → 参考日报 + LLM → 合并 → 渲染
prompt/zh.md            大模型提炼提示词
cordis.patch.yml        bundle 的 Loader 行（含默认配置）
locale/{zh,en}.json     插件标题/描述/详情入口
docs/DETAIL.md          插件详情页文档
engine/                 引擎源码副本（scripts + wdr + examples）
```

## 安装

1. 在本机准备好引擎（Python 3.9+ 64 位）：

   ```powershell
   cd engine
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   # 首次读取微信 4.x 数据库前，先缓存一次密钥（微信需已登录）
   .\.venv\Scripts\python scripts\warm_keys.py
   ```

2. 在 DSH 的 **Plugins → Add plugin** 选择本目录（或由 `plugin_manager` 的 `install_bundle` 安装）。
3. 打开左侧栏「微信日报」→ 环境自检 → 刷新群列表 → 选择模板与群 → 生成日报。

默认配置在 `cordis.patch.yml` 里，指向安装时使用的引擎目录；面板「高级」可以改 `engineDir` 与 `pythonPath`。

## 生成流程

1. `collect`：指定群在某一天的消息 → `data/collected-<date>.json`
2. `attachments`：当天附件清单，挑出作业计划 xlsx
3. `gov-tables`：统计表、明细表、风险数字
4. 参考日报：日期早于 D 的最近 `content-*.json`，否则 `examples/gov-content-2026-11-09.json`
5. 大模型按 `prompt/zh.md` 写文字栏目
6. `build`：按用户模板渲染 `output/生产管控日报-<date>.doc`（.doc 由 WPS/Word 自动转换）

## 已知限制

- 依赖本机微信数据库（replica 模式），微信未登录/未运行时不可采集。
- `.doc` 模板/输出需要本机安装 WPS 或 Microsoft Word 以完成格式转换。
- 无当天作业计划 xlsx 时统计表/明细表为空，会在结果里给出警告。
- 定时生成只在 Harness 进程存活期间生效。

## 许可

MIT
