# 每日日报（微信群收集）· 详情

## 它解决什么

生产管控日报每天要从多个工作群里抄同一批信息：各专业运行情况、检修作业明细、天气、保电安排。这个插件把「抄群消息 → 填模板 → 存 docx」串成一条流水线，并且：

- **群由用户选择**：检测本机微信的会话列表，勾选需要收集的群；也可以建「手工群」，把群里复制的文字直接粘贴进来。
- **输出位置由用户指定**：面板内置目录浏览（盘符 → 各级目录），保存到 `config.json`，每次生成都可以临时换。
- **模板可替换**：默认用插件自带的《生产管控日报-模板.docx》，也可以指定任意同结构的 docx。

## 面板结构

| 页签 | 做什么 |
| --- | --- |
| 微信群 | 已选群列表（启停/移除）、从本机微信检测群列表、添加手工群 |
| 消息 | 勾选群采集最近消息、粘贴导入、查看/清空已收集消息 |
| 预览 | 解析结果逐字段可改；列出未归类消息与缺失字段；矩阵与明细只读展示 |
| 生成 | 选日期与输出目录，渲染 docx，查看历史 |
| 设置 | 部门、日报日期、模板路径、输出目录、文件名样式、Python 路径 |

## 消息协议

标签行：

```
#<字段别名> <值>
```

`#变电_status`、`#变电跟踪`、`#work_overview` 这类写法都接受；别名表见 `lib/extract.js` 的 `TAG_ALIASES`。

明细行：

```
#明细 单位=… 专业=… 类型=… 电压=… 地点=… 内容=… 开始=… 结束=… 风险=… 人数=…
```

也支持 `#明细 {"unit":"…","content":"…"}`。字段别名见 `DETAIL_ALIASES`。

## 数据字段（22 个，与模板一一对应）

`issue_dept` `date` `substation_status` `substation_tracking` `dc_status` `dc_tracking` `transmission_status` `transmission_tracking` `distribution_status` `distribution_tracking` `hydro_status` `hydro_tracking` `work_overview` `work_site_matrix` `level2_work_text` `switching_work_text` `construction_overview` `weather_text` `activity_text_yesterday` `activity_text_today` `detail_date` `detail_items`

- `work_site_matrix`：`[{ "unit": "变电运维室", "cells": [18 个数字] }]`，列顺序见 `assets/template-schema.json`；由明细按 `work_type` + 电压等级（配农网/业扩按 35kV，其余按 220kV 分界）自动汇总。
- `detail_items`：`unit/specialty/work_type/voltage/location/content/start_time/end_time/risk_level/personnel`。

## 权限与安全

- 所有路由都是 `auth: 'required'`，并做 owner 校验；非 owner 请求直接 401/403。
- 微信读取走本机 UI 自动化（PowerShell + UIAutomation），只读会话列表与消息列表，不发送、不修改任何消息。
- 插件不联网，不收集遥测。

## 已知限制

- 只支持电脑版微信（4.x）已登录、会话列表可见的状态；手机端/网页版不可用。微信最小化到托盘时检测会失败，需要先把窗口还原。
- 采集范围是消息列表**当前已加载**的条目（脚本会先选中会话触发加载），不会滚动历史；更早的消息请在「消息 → 粘贴导入」里补。
- UIAutomation 依赖窗口结构，微信大版本改版可能需要更新 `scripts/wechat-uia.ps1` 里的列表定位逻辑。
- 渲染依赖 `python-docx`；插件默认复用 DSH 内置 Python 运行时。
