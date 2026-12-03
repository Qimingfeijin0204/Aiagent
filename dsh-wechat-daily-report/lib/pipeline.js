/**
 * 生成流水线：collect → attachments → gov-tables → 参考日报 + 大模型提炼 → 合并 → build。
 *
 * 面板「生成日报」按钮与 Agent 工具 wechat_report_generate 走同一条路径，
 * 保证 UI 操作和工具调用的状态、返回值、错误一致。
 *
 * 数据来源：
 *   1. 微信群消息            collect --date D --groups ...
 *   2. 当天附件清单          attachments --date D            → 找 kind=work_plan 的 xlsx
 *   3. 作业计划统计/明细     gov-tables --xlsx <xlsx> --date D → stats_table / detail_table / risk 数字
 *   4. 参考日报（前一日）    contentDir 里最近一份 content-*.json，否则 examples/gov-content-2026-11-09.json
 *   5. 大模型                prompt/zh.md（含 {{reference_json}}/{{risk_json}}/{{attachments_json}} ...）
 *
 * 合并规则：LLM 输出 operation / risk / weather / major_event_protection；
 * 统计表与明细表以 gov-tables 为准（LLM 不输出表格）。
 * 新命令未就绪或附件缺失时降级：继续流程并写 warning，不中断。
 */
import path from 'node:path'
import { mkdir, readFile, readdir, stat, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import {
  DEFAULT_GROUPS,
  pickPath,
  resolveReferencePath,
  resolveTemplatePath,
  runEngine,
  warningsOf,
  extractJson,
} from './engine.js'

const PACKAGE_DIR = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const PROMPT_FILE = path.join(PACKAGE_DIR, 'prompt', 'zh.md')
const FALLBACK_REFERENCE = path.join('examples', 'gov-content-2026-11-09.json')
const MAX_PROMPT_CHARS = 160000

export { DEFAULT_GROUPS }

/** 采集某天指定群的消息。 */
export async function collectMessages(ctx, config, params, options = {}) {
  const date = requireDate(params?.date)
  const groups = normalizeGroups(params?.groups ?? config.groups)
  const args = [config.commands.collect, '--date', date]
  if (groups.length > 0) args.push('--groups', groups.join(','))
  if (config.dataDir !== '') args.push('--data-dir', config.dataDir)
  const result = await runEngine(ctx, config, args, options)
  const json = result.json ?? {}
  const dataPath = pickPath(json, ['data_path', 'path', 'output', 'file'])
  const messages = Array.isArray(json.messages) ? json.messages : []
  // 引擎 collect 的 groups 可能是字符串数组，也可能是 {name,username,...} 对象数组
  const echoedGroups = Array.isArray(json.groups) && json.groups.length > 0
    ? json.groups.map(groupNameOf).filter((name) => name !== '')
    : groups
  return {
    date: textOf(json.date) || date,
    groups: echoedGroups,
    data_path: dataPath ? resolveFrom(config.engineDir, dataPath) : null,
    message_count: Number.isFinite(Number(json.message_count)) ? Number(json.message_count) : messages.length,
    group_count: Number.isFinite(Number(json.group_count)) ? Number(json.group_count) : null,
    partial: json.partial === true,
    warnings: warningsOf(json),
    messages,
    raw: json,
  }
}

/** 当天附件清单（新引擎命令；未就绪时降级为空 + warning）。 */
export async function listAttachments(ctx, config, date, options = {}) {
  const command = config.commands.attachments
  if (textOf(command) === '') return { attachments: [], warnings: ['引擎未提供附件清单命令，跳过附件匹配'] }
  try {
    const result = await runEngine(ctx, config, [command, '--date', date], options)
    const raw = result.json ?? {}
    const list = Array.isArray(raw) ? raw : Array.isArray(raw.attachments) ? raw.attachments : []
    return {
      attachments: list.map(normalizeAttachment).filter((item) => item.path !== '' || item.name !== ''),
      warnings: warningsOf(raw),
      raw,
    }
  } catch (error) {
    return { attachments: [], warnings: [`附件清单不可用（${messageOf(error).split('\n')[0]}），本次跳过作业计划表`] }
  }
}

/** 从附件里挑出当天的作业计划 xlsx。 */
export function pickWorkPlanXlsx(attachments, date) {
  const compact = date.replaceAll('-', '')
  const cn = cnDateShort(date)
  const candidates = attachments.filter((item) => {
    const name = `${item.name} ${item.path}`
    if (!/\.xlsx?$/i.test(name)) return false
    return item.kind === 'work_plan'
      || (/作业计划|作业/.test(name) && /\.xlsx?$/i.test(name))
  })
  if (candidates.length === 0) return undefined
  const score = (item) => {
    const name = `${item.name} ${item.path}`
    let value = 0
    if (name.includes(compact)) value += 4
    if (name.includes(date)) value += 4
    if (name.includes(cn)) value += 3
    if (/作业计划/.test(name)) value += 2
    if (item.kind === 'work_plan') value += 2
    const time = Date.parse(item.modified_at ?? item.mtime ?? '')
    if (Number.isFinite(time)) value += time / 1e13
    return value
  }
  return [...candidates].sort((a, b) => score(b) - score(a))[0]
}

/** 作业计划统计表 + 明细表 + 风险数字（新引擎命令；未就绪时降级）。 */
export async function loadGovTables(ctx, config, xlsxPath, date, options = {}) {
  const command = config.commands.govTables
  if (textOf(command) === '' || xlsxPath === undefined) {
    return { tables: {}, warnings: xlsxPath === undefined ? ['没有找到当天的作业计划 xlsx，统计表/明细表将为空'] : [] }
  }
  try {
    const result = await runEngine(ctx, config, [command, '--xlsx', xlsxPath, '--date', date], options)
    const raw = result.json ?? {}
    return {
      tables: {
        stats_table: raw.stats_table,
        detail_table: raw.detail_table,
        risk: raw.risk,
      },
      warnings: warningsOf(raw),
      raw,
    }
  } catch (error) {
    return { tables: {}, warnings: [`作业计划表解析失败（${messageOf(error).split('\n')[0]}），统计表/明细表将为空`] }
  }
}

/**
 * 参考日报：只取「日期严格早于 D」的 content-*.json（按 JSON date / 文件名解析），
 * 取最近一份；没有则回退到引擎 examples/gov-content-2026-11-09.json。
 * source：auto（默认，早于 D 的 content 优先，否则 examples）| recent（只用 content）| example（只用官方样例）。
 * 返回值带 date（reference_date），便于面板/日志核对参考的是哪一天。
 */
export async function loadReferenceContent(config, date, source = config.referenceSource ?? 'auto') {
  // 1) 显式配置的参考日报：仅 auto 时优先；recent 只认历史 content，example 只认官方样例
  if (source === 'auto') {
    const explicit = resolveReferencePath(config)
    if (explicit !== '') {
      const content = await readJsonFile(explicit)
      if (content !== undefined) {
        return { content, path: explicit, date: contentDateOf(content, explicit), source: 'config' }
      }
    }
  }
  // 2) contentDir 里日期严格早于 D 的最近一份
  const earlier = []
  if (source !== 'example') {
    const candidates = await listJsonCandidates(config.contentDir, /^content-.*\.json$/i)
    for (const item of candidates) {
      const content = await readJsonFile(item.path)
      if (content === undefined) continue
      const itemDate = contentDateOf(content, item.path)
      if (itemDate === null) continue
      if (textOf(date) !== '' && !(itemDate < date)) continue   // 只要严格早于 D 的
      earlier.push({ path: item.path, modified: item.modified, date: itemDate, content })
    }
    earlier.sort((a, b) => (a.date === b.date ? b.modified - a.modified : a.date < b.date ? 1 : -1))
    if (earlier.length > 0) {
      const chosen = earlier[0]
      return { content: chosen.content, path: chosen.path, date: chosen.date, source: 'recent' }
    }
    if (source === 'recent') return { content: {}, path: null, date: null, source: 'none' }
  }
  const fallback = path.join(config.engineDir, FALLBACK_REFERENCE)
  if (existsSync(fallback)) {
    const content = await readJsonFile(fallback)
    if (content !== undefined) {
      return { content, path: fallback, date: contentDateOf(content, fallback) ?? '2026-11-09', source: 'example' }
    }
  }
  return { content: {}, path: null, date: null, source: 'none' }
}

/** 用 content JSON + 模板渲染日报 Word。 */
export async function buildReport(ctx, config, params, options = {}) {
  const date = requireDate(params?.date)
  const contentPath = textOf(params?.content) || textOf(params?.contentPath)
  if (contentPath === '') throw new Error('缺少 content JSON 路径：请先生成或指定 content 文件。')
  const resolvedContent = resolveFrom(config.engineDir, contentPath)
  if (!existsSync(resolvedContent)) throw new Error(`content JSON 不存在：${resolvedContent}`)
  const templatePath = textOf(params?.template) || resolveTemplatePath(config)
  if (templatePath === '') {
    throw new Error('还没有设置日报模板：请在插件面板「模板路径」填写 .doc / .docx 模板（或写入 config.templatePath）。'
      + `默认会查找 ${config.engineDir}\\examples\\生产管控日报.template.doc。`)
  }
  if (!/\.docx?$/i.test(templatePath)) {
    throw new Error(`日报模板必须是 .doc 或 .docx 文件：${templatePath}。请在面板「上传模板」选择 .doc / .docx。`)
  }
  let outputPathArg = textOf(params?.output)
  if (outputPathArg !== '' && !/\.docx?$/i.test(outputPathArg)) outputPathArg = `${outputPathArg}.doc`
  const args = [config.commands.build, '--date', date, '--content', resolvedContent, '--template', templatePath]
  if (config.buildMode !== '') args.push('--mode', config.buildMode)
  if (outputPathArg !== '') args.push('--output', outputPathArg)
  const result = await runEngine(ctx, config, args, options)
  const json = result.json ?? {}
  // 引擎的 gov-build 把 section_coverage / stats 放在 result 里（顶层是 ok/command/mode/output/...）
  const payload = json.result && typeof json.result === 'object' ? json.result : json
  const reported = pickPath(json, ['output', 'output_path', 'path', 'file', 'docx'])
  const outputPath = reported
    ? resolveFrom(config.engineDir, reported)
    : await newestDocx(config.outputDir, options.startedAt)
  return {
    date,
    template: textOf(json.template) || templatePath,
    mode: textOf(json.mode) || null,
    output: outputPath ?? null,
    warnings: [...warningsOf(json), ...warningsOf(payload)],
    section_coverage: payload.section_coverage ?? null,
    stats: payload.stats ?? null,
    raw: json,
  }
}

/**
 * 一键生成：collect → attachments/gov-tables → 参考日报 + LLM 文案 → 合并 → build。
 * @returns {Promise<{output?:string, warnings:string[], content_path:string, message_count:number,
 *   collected_path?:string, model:string, date:string, partial?:boolean, attachments?:object}>}
 */
export async function generateReport(ctx, config, params, options = {}) {
  const startedAt = Date.now()
  const warnings = []
  const date = requireDate(params?.date)
  const groups = normalizeGroups(params?.groups ?? config.groups)

  // 1) 采集消息
  const collected = await collectMessages(ctx, config, { date, groups }, options)
  warnings.push(...collected.warnings)
  let messages = collected.messages
  if (messages.length === 0 && collected.data_path) {
    const doc = await readJsonFile(collected.data_path)
    if (Array.isArray(doc?.messages)) messages = doc.messages
  }
  const messageCount = collected.message_count ?? messages.length
  if (messageCount === 0) {
    warnings.push('采集结果里没有消息：请确认微信群名称、日期，以及微信是否已登录并在运行。')
  }

  // 2) 当天附件 → 作业计划 xlsx
  const attachmentResult = await listAttachments(ctx, config, date, options)
  warnings.push(...attachmentResult.warnings)
  const workPlan = pickWorkPlanXlsx(attachmentResult.attachments, date)

  // 3) 作业计划 → 统计表 / 明细表 / 风险数字
  const tableResult = await loadGovTables(ctx, config, workPlan?.path, date, options)
  warnings.push(...tableResult.warnings)

  // 4) 参考日报（严格早于 D 的最近一份；没有则用引擎 examples 样例）
  const reference = await loadReferenceContent(config, date, params?.referenceSource ?? config.referenceSource)
  if (reference.path === null) warnings.push('没有可用的参考日报 content-*.json，本次仅按群消息生成')

  // 5) 大模型写文字栏目
  const prompt = await renderPrompt(config, {
    date,
    prevDate: shiftDate(date, -1),
    groups: collected.groups,
    messages,
    collectedPath: collected.data_path,
    reference: reference.content,
    risk: tableResult.tables.risk ?? null,
    attachments: attachmentResult.attachments,
  })
  const modelText = await completeText(ctx, config, prompt, options)
  const llmContent = extractJson(modelText)
  if (!llmContent || typeof llmContent !== 'object') {
    throw new Error(`大模型没有返回可解析的 content JSON。原始输出片段：\n${String(modelText).slice(0, 800)}`)
  }
  warnings.push(...stringArray(llmContent.warnings))

  // 6) 合并：文字栏目取 LLM，表格取 gov-tables（缺失时沿用 LLM 若给出）
  const merged = mergeContent({
    llm: llmContent,
    tables: tableResult.tables,
    date,
    reference: reference.content,
  })
  await mkdir(config.contentDir, { recursive: true })
  const contentPath = path.join(config.contentDir, `content-${date}.json`)
  await writeFile(contentPath, `${JSON.stringify(merged, null, 2)}\n`, 'utf8')

  // 7) 渲染 Word
  const built = await buildReport(ctx, config, {
    date,
    content: contentPath,
    template: params?.template,
    output: params?.output,
  }, { ...options, startedAt })
  warnings.push(...built.warnings)

  return {
    date,
    output: built.output ?? null,
    content_path: contentPath,
    collected_path: collected.data_path ?? null,
    message_count: messageCount,
    groups: collected.groups,
    partial: collected.partial === true,
    mode: built.mode ?? null,
    reference_used: reference.path ?? null,
    reference_date: reference.date ?? null,
    reference_source: reference.source ?? null,
    work_plan_xlsx: workPlan?.path ?? null,
    attachments: attachmentResult.attachments.length,
    section_coverage: built.section_coverage ?? null,
    stats: built.stats ?? null,
    model: options.modelLabel ?? 'default',
    warnings,
  }
}

/** 合并 LLM 文案与 gov-tables 表格。表格以 gov-tables 为准。 */
export function mergeContent({ llm, tables, date, reference }) {
  const merged = {
    schema_version: 1,
    date,
    title: '生产管控日报',
    department: textOf(llm.department) || '设备管理部',
    operation: llm.operation && typeof llm.operation === 'object' ? llm.operation : {},
    risk: llm.risk && typeof llm.risk === 'object' ? llm.risk : {},
    weather: llm.weather && typeof llm.weather === 'object' ? llm.weather : {},
    major_event_protection: Array.isArray(llm.major_event_protection) ? llm.major_event_protection : [],
  }
  const stats = tables.stats_table && typeof tables.stats_table === 'object'
    ? tables.stats_table
    : llm.stats_table
  const detail = tables.detail_table && typeof tables.detail_table === 'object'
    ? tables.detail_table
    : llm.detail_table
  if (stats !== undefined) merged.stats_table = stats
  if (detail !== undefined) merged.detail_table = detail
  // 参考日报只在 LLM 完全没给某个专业时兜底（保持与历史日报连续）
  const referenceOperation = reference?.operation
  if (referenceOperation && typeof referenceOperation === 'object') {
    for (const major of ['substation', 'dc', 'transmission', 'distribution', 'hydro']) {
      if (merged.operation[major] === undefined && referenceOperation[major] !== undefined) {
        merged.operation[major] = referenceOperation[major]
      }
    }
  }
  return merged
}

/** 读取并渲染提示词模板。 */
export async function renderPrompt(config, context) {
  const promptPath = config.promptPath || PROMPT_FILE
  let template
  try {
    template = await readFile(promptPath, 'utf8')
  } catch (error) {
    throw new Error(`读不到提示词模板 ${promptPath}：${error instanceof Error ? error.message : String(error)}`)
  }
  const date = context.date
  const prevDate = context.prevDate ?? shiftDate(date, -1)
  const variables = {
    '{{date}}': date,
    '{{date_cn}}': cnDate(date),
    '{{prev_date}}': prevDate,
    '{{prev_date_cn}}': cnDate(prevDate),
    '{{groups}}': (context.groups ?? []).join('、'),
    '{{collected_path}}': context.collectedPath ?? '',
    '{{messages_json}}': clip(JSON.stringify(context.messages ?? [], null, 1), MAX_PROMPT_CHARS),
    '{{reference_json}}': clip(JSON.stringify(context.reference ?? {}, null, 1), MAX_PROMPT_CHARS * 0.4),
    '{{risk_json}}': clip(JSON.stringify(context.risk ?? null, null, 1), 4000),
    '{{attachments_json}}': clip(JSON.stringify(context.attachments ?? [], null, 1), 4000),
  }
  let prompt = template
  for (const [token, value] of Object.entries(variables)) prompt = prompt.replaceAll(token, String(value))
  return prompt
}

/**
 * 调用 Host 的 ctx.llm.stream 完成一次文本补全。
 * 默认路由取 ctx.agentDefaultModel.currentSelection()，可用 config.model 覆盖。
 */
export async function completeText(ctx, config, prompt, options = {}) {
  const llm = typeof ctx.get === 'function' ? ctx.get('llm') : ctx.llm
  if (!llm || typeof llm.stream !== 'function') {
    throw new Error('当前 Harness 没有 llm 服务，无法用大模型提炼日报内容。')
  }
  const route = resolveModelRoute(ctx, config)
  options.onModelResolved?.(route)
  const chunks = llm.stream({
    provider: route.provider,
    model: route.model,
    messages: [{ role: 'user', content: [{ type: 'text', text: prompt }] }],
    signal: options.signal,
  })
  let text = ''
  for await (const chunk of chunks) {
    if (!chunk || typeof chunk !== 'object') continue
    if (chunk.type === 'text-delta' && typeof chunk.text === 'string') {
      text += chunk.text
      continue
    }
    if (chunk.type === 'finish') {
      const kind = chunk.reason?.kind
      if (kind === 'error' || kind === 'aborted') {
        const failure = chunk.reason?.failure
        throw new Error(`大模型调用失败（${kind}）：${failure?.message ?? failure?.code ?? '未知原因'}`)
      }
    }
  }
  return text
}

/** 解析模型路由：config.model 优先，否则用默认对话模型。 */
export function resolveModelRoute(ctx, config) {
  if (config.model?.provider && config.model?.model) {
    return { provider: config.model.provider, model: config.model.model }
  }
  const selector = typeof ctx.get === 'function' ? ctx.get('agentDefaultModel') : ctx.agentDefaultModel
  try {
    const selection = selector?.currentSelection?.()
    if (selection?.provider && selection?.model) {
      return { provider: selection.provider, model: selection.model }
    }
  } catch {
    // 默认模型服务异常时继续走下面的错误
  }
  throw new Error('无法确定用哪个大模型：请在插件配置 model.provider / model.model 指定，或在设置里配置默认模型。')
}

// ------------------------------------------------------------------ 工具函数

/** '2026-11-10' → '2026年11月10日' */
export function cnDate(date) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(textOf(date))
  if (!match) return textOf(date)
  return `${match[1]}年${Number(match[2])}月${Number(match[3])}日`
}

/** '2026-11-10' → '11月10日' */
function cnDateShort(date) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(textOf(date))
  if (!match) return textOf(date)
  return `${Number(match[2])}月${Number(match[3])}日`
}

/** 日期加减（本地时区，YYYY-MM-DD）。 */
export function shiftDate(date, days) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(textOf(date))
  if (!match) return textOf(date)
  const value = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  value.setDate(value.getDate() + days)
  const pad = (number) => String(number).padStart(2, '0')
  return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}`
}

function normalizeAttachment(item) {
  if (typeof item === 'string') return { name: path.basename(item), path: item, kind: 'other', size: null }
  return {
    name: textOf(item?.name) || path.basename(textOf(item?.path)),
    path: textOf(item?.path),
    kind: textOf(item?.kind) || 'other',
    size: Number.isFinite(Number(item?.size)) ? Number(item.size) : null,
    modified_at: textOf(item?.modified_at ?? item?.mtime),
  }
}

function stringArray(value) {
  if (!Array.isArray(value)) return []
  return value.map((item) => (typeof item === 'string' ? item : JSON.stringify(item))).filter(Boolean)
}

function clip(text, limit) {
  return text.length <= limit ? text : `${text.slice(0, limit)}\n…（内容过长，已截断）`
}

function requireDate(value) {
  const date = textOf(value)
  if (date === '') throw new Error('缺少日期参数 date（YYYY-MM-DD）。')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error(`日期格式不对：${date}（应为 YYYY-MM-DD）。`)
  return date
}

function normalizeGroups(value) {
  if (Array.isArray(value)) return value.map((item) => String(item).trim()).filter(Boolean)
  if (typeof value === 'string' && value.trim() !== '') {
    return value.split(',').map((item) => item.trim()).filter(Boolean)
  }
  return []
}

/** 引擎回显的群元素 → 群名（兼容字符串与对象两种形态）。 */
function groupNameOf(item) {
  if (typeof item === 'string') return item.trim()
  if (item && typeof item === 'object') {
    for (const key of ['name', 'group', 'group_name', 'nickname', 'remark', 'username']) {
      const value = textOf(item[key])
      if (value !== '') return value
    }
  }
  return ''
}

function textOf(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function resolveFrom(base, candidate) {
  return path.isAbsolute(candidate) ? candidate : path.resolve(base, candidate)
}

async function readJsonFile(filePath) {
  try {
    return JSON.parse(await readFile(filePath, 'utf8'))
  } catch {
    return undefined
  }
}

/** 目录里匹配的文件（路径 + 修改时间），用于参考日报筛选。 */
async function listJsonCandidates(directory, pattern) {
  try {
    const entries = await readdir(directory)
    const result = []
    for (const name of entries) {
      if (!pattern.test(name)) continue
      const candidate = path.join(directory, name)
      try {
        const info = await stat(candidate)
        result.push({ path: candidate, modified: info.mtimeMs })
      } catch {
        // 忽略读不到的条目
      }
    }
    return result
  } catch {
    return []
  }
}

/** content 的日期：JSON date 优先，其次文件名里的 content-YYYY-MM-DD.json。 */
function contentDateOf(content, filePath) {
  const fromJson = textOf(content?.date)
  if (/^\d{4}-\d{2}-\d{2}$/.test(fromJson)) return fromJson
  const match = /content-(\d{4}-\d{2}-\d{2})\.json$/i.exec(path.basename(filePath))
  return match ? match[1] : null
}

async function newestDocx(directory, sinceMs) {
  try {
    const handle = await stat(directory)
    if (!handle.isDirectory()) return undefined
  } catch {
    return undefined
  }
  let best
  for (const name of await readdir(directory)) {
    if (!/\.docx?$/i.test(name)) continue
    const candidate = path.join(directory, name)
    try {
      const info = await stat(candidate)
      const modified = info.mtimeMs
      if (sinceMs !== undefined && modified < sinceMs - 1000) continue
      if (best === undefined || modified > best.modified) best = { path: candidate, modified }
    } catch {
      // 忽略读不到的文件
    }
  }
  return best?.path
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error)
}
