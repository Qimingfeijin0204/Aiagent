# 每日日报（微信群收集）

在 DeepSeek Harness 左侧栏加一个「日报助手」入口：从你选定的微信群收集消息，整理成生产管控日报（.docx），写到你自己指定的文件夹。

- 群可以随时增删、启停；采集只读取你勾选的群。
- 输出目录在面板里浏览选择，也可以手填；文件名样式支持 `{date}` `{label}` `{yyyy}` `{MM}` `{dd}`。
- 全程在本机完成：微信数据只在本机内存/本地文件里流转，不上传任何服务器。
- 模板与渲染脚本随插件打包，也不依赖第三方 pip 包（只需要 `python-docx`，DSH 自带的 Python 运行时已含）。

## 安装

插件以 bundle 形式放在工作区里，安装就是把当前目录注册进 profile：

```
plugin_manager install_bundle  target: E:\Ai\dsh-daily-report
```

安装后重启（或刷新）Harness，左侧栏出现「日报助手」。卸载：`plugin_manager remove_bundle target: dsh-daily-report`。

## 第一次使用

1. 打开左侧栏「日报助手」→ **设置**：确认「模板文件」可用（默认用插件自带模板），选一个输出文件夹，保存。
2. **微信群** → 点「检测微信群」。插件会打开电脑版微信的会话列表，读取群名（只读，不发消息）。勾选需要的群加入。
3. **消息** → 「采集所选群消息」，或直接「粘贴导入」群里发的文字。
4. **预览** → 检查解析结果，必要时改文字；缺失的栏目会标出来。
5. **生成** → 选日期、选目录，生成 Word 日报；可一键打开所在文件夹。

## 群消息格式

消息有两种写法，混着发也行：

```
#变电_status 220kV 甲乙变电站 1 号主变运行正常
#天气 晴，气温 2-11℃，西北风 3 级
#工作概况 今日共安排作业 2 项，其中三级风险 1 项

#明细 单位=变电运维室 专业=变电 类型=例行检修 电压=110kV 地点=城东变电站
     内容=1号主变例行试验 开始=09:00 结束=17:00 风险=三级 人数=8
```

- 标签行：`#标签` + 空格/`:`/`：`/`=` + 内容。标签可用中文（变电/输电/配网/直流/水电/天气/保电/基建/倒闸/明细…），也接受 `_status`、`_tracking` 后缀。
- 明细行：`#明细` 后面跟 `键=值`，键支持 单位/专业/类型/电压/地点/内容/开始/结束/风险/人数；也可以直接粘贴一行 JSON。
- 没打标签的消息会按「变电/输电/天气…」等关键词归到对应栏目；实在归不进去的会列在预览里等你手工处理。
- 只发一条明细、不写矩阵也没关系：矩阵、工作综述、Ⅱ级现场、倒闸文字都会从明细自动汇总/生成。

## 数据放在哪

| 内容 | 位置 |
| --- | --- |
| 配置（群、目录、文件名样式） | `%USERPROFILE%\.dsh\dsh-daily-report\config.json` |
| 已收集消息 | `%USERPROFILE%\.dsh\dsh-daily-report\messages.jsonl` |
| 生成历史 | `%USERPROFILE%\.dsh\dsh-daily-report\reports.json` |
| 上次渲染的数据 | `%USERPROFILE%\.dsh\dsh-daily-report\last-data.json` |
| 微信 UI 自动化脚本 | 插件目录 `scripts/wechat-uia.ps1` |

## 排错

- **检测不到微信**：先登录电脑版微信，并保持「会话列表」可见（不要折叠成托盘小窗）。脚本只读不写，不会给任何人发消息。
- **提示「微信窗口已找到，但没有读到会话列表控件」**：说明你的微信版本把控件暴露成了别的形态。把控件树导出来发给我即可定位：
  `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\wechat-uia.ps1 -Mode dump -OutFile dump.json`
  （`dump.json` 会列出每个列表的位置、尺寸和样例文本，不含聊天内容之外的隐私数据。）
- **提示「不存在名为 … 的 Process」或采集报 PropertyCondition 错**：属旧版本缺陷，插件已修；脚本每次采集都会自动补 UTF-8 BOM，无需手工处理。
- **提示找不到 Python**：在设置里填 `python.exe` 的完整路径，需能 `import docx`。DSH 内置运行时一般在 `%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`。
- **模板报错「存在未提供数据的占位符」**：说明模板里有 `{{xxx}}` 没被任何字段覆盖。用插件自带模板，或把该占位符换成 22 个标准字段之一。
- **输出目录不可写**：设置页会实时探测并给出原因（权限、磁盘、路径不合法）。

## 实现

- Host 侧 `lib/index.js`：注册 `/plugins/dsh-daily-report/*` 路由（state/config/groups/detect/collect/import/messages/preview/generate/browse/open），全部要求 owner 认证。
- Client 侧 `lib/client/index.js`：注册 `main` 主面板，并在 `sidebar.panellist` 注册同 id 的侧栏按钮；侧栏按钮由宿主自行渲染并负责切换面板（`order` 决定位置）。
- 解析 `lib/extract.js` → 渲染 `lib/render.js` + `scripts/render_daily_report.py`（w:t 节点替换，保留模板版头）。
- 微信采集 `scripts/wechat-uia.ps1` 走 Windows UI Automation（PowerShell 5.1 自带，无需 wxauto/pywin32）。注意：该脚本含中文，必须保存为 **UTF-8 with BOM**，否则 PowerShell 5.1 会按 ANSI 解码导致语法错误。
