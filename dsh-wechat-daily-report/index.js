/**
 * 微信日报 —— Host 半边。
 *
 * 职责：
 *  1. 通过 ctx.subprocess 调用 WDR Python 引擎（doctor / groups / collect / build）；
 *  2. 用 ctx.llm 把群消息提炼成 content JSON，再渲染 Word（generate）；
 *  3. 注册 Agent 工具：wechat_report_env / groups / collect / build / generate；
 *  4. 给左侧栏「微信日报」面板提供 POST /wechat-daily-report/api/* 入口（面板与工具共用同一套实现）；
 *  5. 接收面板上传的 .doc / .docx 日报模板并落到引擎目录 templates/；
 *  6. 可选的每日定时生成（config.schedule）。
 */
import path from 'node:path'
import { mkdir, writeFile } from 'node:fs/promises'
import { normalizeConfig, publicConfig, runEngine, pickPath, warningsOf } from './lib/engine.js'
import { buildReport, collectMessages, generateReport } from './lib/pipeline.js'

export const name = 'wechat-daily-report'

/**
 * 硬依赖（与 cordis_inspect_query 的 access.hardDependency 对齐）：
 *  tools           注册 Agent 工具
 *  webServer       面板的 POST /wechat-daily-report/api/* 入口
 *  llm             一键生成时用大模型提炼 content JSON
 *  agentDefaultModel  未显式配置模型时取默认对话模型
 *  timer           每日定时生成
 */
export const inject = ['tools', 'webServer', 'llm', 'agentDefaultModel', 'timer']

const API_PREFIX = '/wechat-daily-report/api'
const TICK_MS = 30_000

export function apply(ctx, rawConfig = {}) {
  const config = normalizeConfig(rawConfig)

  // ---------------------------------------------------------------- 核心操作
  const operations = {
    /** 面板初始化：返回当前生效配置，不调用引擎。 */
    async config() {
      return { config: publicConfig(config), plugin: pluginInfo() }
    },

    /** 环境自检：插件侧配置 + 引擎 doctor（面板与 wechat_report_env 工具共用）。 */
    async doctor(params = {}, options = {}) {
      const plugin = publicConfig(config)
      let engine
      try {
        engine = await engineDoctor(ctx, config, options)
      } catch (error) {
        engine = { ok: false, error: messageOf(error) }
      }
      return {
        checked_at: new Date().toISOString(),
        plugin: pluginInfo(),
        config: plugin,
        engine,
        // 面板直接可读的摘要：python / dependencies / wechat / template 四项
        checks: engine.json?.checks ?? null,
        warnings: engine.json?.warnings ?? [],
        report: {
          template: plugin.resolvedTemplatePath || '(未设置)',
          templateExists: plugin.templateExists,
          reference: plugin.resolvedReferencePath || '(未设置，按日期自动选择)',
          referenceSource: plugin.referenceSource,
          outputDir: config.outputDir,
          schedule: config.schedule,
        },
      }
    },

    /** 列出微信群。 */
    async groups(params = {}, options = {}) {
      const result = await runEngine(ctx, config, [config.commands.groups], options)
      const raw = result.json
      const list = Array.isArray(raw) ? raw : Array.isArray(raw?.groups) ? raw.groups : []
      return {
        groups: list.map(normalizeGroup).filter((item) => item.name !== ''),
        count: Number.isFinite(Number(raw?.count)) ? Number(raw.count) : list.length,
        source: textOf(raw?.source) || config.source || null,
        warnings: warningsOf(raw),
      }
    },

    /** 采集某天消息，返回落盘路径与统计。 */
    async collect(params = {}, options = {}) {
      const collected = await collectMessages(ctx, config, { date: params.date, groups: params.groups }, options)
      return {
        date: collected.date,
        groups: collected.groups,
        data_path: collected.data_path,
        message_count: collected.message_count,
        group_count: collected.group_count,
        partial: collected.partial,
        warnings: collected.warnings,
      }
    },

    /** 用 content JSON + 模板渲染 Word。 */
    async build(params = {}, options = {}) {
      const built = await buildReport(ctx, config, {
        date: params.date,
        content: params.content,
        template: params.template,
        output: params.output,
      }, options)
      return {
        date: built.date,
        template: built.template,
        mode: built.mode,
        output: built.output,
        warnings: built.warnings,
      }
    },

    /** 一键：采集 → 大模型提炼 → 渲染。 */
    async generate(params = {}, options = {}) {
      let modelLabel = config.model?.provider && config.model?.model
        ? `${config.model.provider}/${config.model.model}`
        : '默认对话模型'
      const result = await generateReport(ctx, config, {
        date: params.date ?? today(),
        groups: params.groups,
        template: params.template,
        output: params.output,
        referenceSource: params.referenceSource,
      }, {
        ...options,
        onModelResolved: (route) => { modelLabel = `${route.provider}/${route.model}` },
      })
      return { ...result, model: modelLabel }
    },

    /** 把面板上的字段写回插件配置（走 Harness 的 configEditor）。 */
    async saveConfig(params = {}) {
      return saveConfig(ctx, params)
    },

    /** 接收面板上传的 .doc / .docx 模板（base64），保存到引擎目录 templates/ 并返回路径。 */
    async saveTemplate(params = {}) {
      const name = safeTemplateName(params.name)
      const encoded = typeof params.dataBase64 === 'string' ? params.dataBase64 : ''
      if (encoded === '') throw new Error('没有收到模板文件内容。')
      const buffer = Buffer.from(encoded, 'base64')
      if (buffer.length === 0) throw new Error('模板文件为空。')
      if (buffer.length > MAX_TEMPLATE_BYTES) {
        throw new Error(`模板文件超过 ${Math.floor(MAX_TEMPLATE_BYTES / 1024 / 1024)}MB 上限。`)
      }
      const isDocx = buffer[0] === 0x50 && buffer[1] === 0x4b
      const isDoc = buffer[0] === 0xd0 && buffer[1] === 0xcf && buffer[2] === 0x11 && buffer[3] === 0xe0
      if (!isDocx && !isDoc) throw new Error('模板不是有效的 Word 文件（.doc / .docx 文件头都不匹配）。')
      const directory = path.join(config.engineDir, 'templates')
      await mkdir(directory, { recursive: true })
      const target = path.join(directory, name)
      await writeFile(target, buffer)
      return { path: target, name, bytes: buffer.length }
    },
  }

  // ---------------------------------------------------------------- HTTP 入口
  ctx.effect(() => ctx.webServer.register({
    kind: 'prefix',
    path: API_PREFIX,
    handler: async (req, res) => {
      const url = new URL(req.url ?? '/', 'http://dsh.internal')
      const method = url.pathname.startsWith(`${API_PREFIX}/`)
        ? url.pathname.slice(API_PREFIX.length + 1)
        : ''
      if (!Object.hasOwn(operations, method)) {
        writeJson(res, 404, { ok: false, error: { message: `未知的接口：${method || '(空)'}` } })
        return
      }
      if (req.method !== 'POST') {
        writeJson(res, 405, { ok: false, error: { message: '只接受 POST' } })
        return
      }
      // 注意：不能用 req.on('close') 来取消——Node 在请求体读完后就会触发它，
      // 会把还在跑的引擎调用直接 abort。改用 res 'close' + writableEnded 判断
      // 客户端是否真的提前断开。
      const controller = new AbortController()
      const onResponseClose = () => {
        if (res.writableEnded !== true) controller.abort()
      }
      res.on('close', onResponseClose)
      try {
        // saveTemplate 传 base64，10MB 模板约 13.4MB；其余接口维持 2MB。
        const limit = method === 'saveTemplate' ? 16 * 1024 * 1024 : 2 * 1024 * 1024
        const payload = await readJsonBody(req, limit)
        const value = await operations[method](payload, { signal: controller.signal })
        writeJson(res, 200, { ok: true, value })
      } catch (error) {
        ctx.logger?.warn?.(`wechat-daily-report: ${method} 失败：${messageOf(error)}`)
        if (!res.writableEnded) writeJson(res, 200, { ok: false, error: { message: messageOf(error) } })
      } finally {
        res.off('close', onResponseClose)
      }
    },
  }), 'wechat-daily-report: 面板接口')

  // ---------------------------------------------------------------- Agent 工具
  const tools = [
    defineTool({
      name: 'wechat_report_env',
      description: '微信日报环境自检：检查插件配置（引擎目录、Python 解释器、模板路径、输出目录）、'
        + 'Python 引擎的 doctor 输出和定时设置。在采集/生成前先调用它，能把问题定位到「微信未登录」「模板不存在」「引擎缺依赖」等具体原因。',
      parameters: emptyParameters(),
      run: (args, options) => operations.doctor(args, options),
    }),
    defineTool({
      name: 'wechat_report_groups',
      description: '列出本机微信里的群（名称、群 id、成员数）。用于确认要采集哪些微信群；'
        + '需要微信已登录并在运行。',
      parameters: {
        type: 'object',
        properties: {
          query: { type: 'string', description: '可选：按群名或备注过滤的关键词。' },
        },
        additionalProperties: false,
      },
      run: async (args, options) => {
        const all = await operations.groups(args, options)
        const query = typeof args.query === 'string' ? args.query.trim() : ''
        if (query === '') return all
        return { ...all, groups: all.groups.filter((item) => item.name.includes(query)) }
      },
    }),
    defineTool({
      name: 'wechat_report_collect',
      description: '采集指定日期、指定微信群的消息，落盘为 data/collected-<date>.json，返回文件路径、群列表、消息条数与警告。'
        + '这是生成日报的第一步；只采集消息、不调用大模型、不生成 Word。',
      parameters: {
        type: 'object',
        properties: {
          date: dateParameter(),
          groups: {
            type: 'array',
            items: { type: 'string' },
            description: '要采集的微信群名称。省略时用插件配置里的群列表。',
          },
        },
        additionalProperties: false,
      },
      run: (args, options) => operations.collect({ ...args, date: args.date ?? today() }, options),
    }),
    defineTool({
      name: 'wechat_report_build',
      description: '用已有的 content JSON 和 .doc / .docx 模板渲染日报（调用引擎 build/gov-build），默认输出 .doc。'
        + '不采集消息、不调用大模型，适合已经准备好内容 JSON 的场景；一键流程请用 wechat_report_generate。',
      parameters: {
        type: 'object',
        properties: {
          date: dateParameter(),
          content: { type: 'string', description: 'content JSON 文件路径（generate 会生成 content-<date>.json）。' },
          template: { type: 'string', description: '可选：.doc / .docx 模板路径；省略时用插件配置里的模板。' },
          output: { type: 'string', description: '可选：输出 .doc / .docx 路径；省略时用引擎默认规则。' },
        },
        required: ['content'],
        additionalProperties: false,
      },
      run: (args, options) => operations.build({ ...args, date: args.date ?? today() }, options),
    }),
    defineTool({
      name: 'wechat_report_generate',
      description: '一键生成微信日报：采集当天微信群消息 → 用大模型提炼成 content JSON → 按模板渲染 Word。'
        + '返回 output（Word 路径）、content_path（内容 JSON 路径）、message_count、warnings。这是面板「生成日报」按钮走的同一条路径。',
      parameters: {
        type: 'object',
        properties: {
          date: dateParameter(),
          groups: {
            type: 'array',
            items: { type: 'string' },
            description: '要采集的微信群名称。省略时用插件配置里的群列表。',
          },
          template: { type: 'string', description: '可选：.doc / .docx 模板路径；省略时用插件配置里的模板。' },
          output: { type: 'string', description: '可选：输出 .doc / .docx 路径。' },
          referenceSource: {
            type: 'string',
            enum: ['auto', 'recent', 'example'],
            description: '参考日报来源：auto=日期严格早于 D 的 content-*.json 优先（默认），recent=只用 content 文件，example=只用引擎 examples 里的官方样例。',
          },
        },
        additionalProperties: false,
      },
      run: (args, options) => operations.generate({ ...args, date: args.date ?? today() }, options),
    }),
  ]

  for (const definition of tools) {
    ctx.effect(() => ctx.tools.register(definition), `wechat-report: 工具 ${definition.name}`)
  }

  // ------------------------------------------------- 给 Agent 的系统提示片段
  const systemPrompt = typeof ctx.get === 'function' ? ctx.get('systemPrompt') : undefined
  if (systemPrompt && typeof systemPrompt.section === 'function') {
    ctx.effect(() => systemPrompt.section({
      name: 'wechat-daily-report',
      order: 300,
      text: '本机装有「微信日报」插件：可以用 wechat_report_env 自检、wechat_report_groups 列群、'
        + `wechat_report_collect 采集某天群消息、wechat_report_generate 一键生成日报 Word（采集→大模型提炼→按模板渲染）。`
        + '用户要求「生成今天的微信群日报」时优先用 wechat_report_generate；左侧栏「微信日报」面板可配置群、模板与输出目录。',
    }), 'wechat-daily-report: 系统提示片段')
  }

  // ---------------------------------------------------------------- 每日定时
  if (config.schedule.enabled) {
    ctx.effect(() => {
      let lastRunDate = ''
      const tick = () => {
        const now = new Date()
        const stamp = `${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
        if (stamp === lastRunDate) return
        if (clockOf(now) !== config.schedule.time) return
        lastRunDate = stamp
        const date = today()
        const groups = config.schedule.groups ?? config.groups
        ctx.logger?.info?.(`wechat-daily-report: 定时生成 ${date} 的日报（${config.schedule.time}）`)
        operations.generate({ date, groups }).catch((error) => {
          ctx.logger?.warn?.(`wechat-daily-report: 定时生成失败：${messageOf(error)}`)
        })
      }
      const timer = typeof ctx.get === 'function' ? ctx.get('timer') : ctx.timer
      if (!timer || typeof timer.interval !== 'function') {
        ctx.logger?.warn?.('wechat-daily-report: 当前环境没有 timer 服务，定时生成不可用')
        return () => {}
      }
      return timer.interval(tick, TICK_MS)
    }, 'wechat-daily-report: 每日定时生成')
  }

  ctx.logger?.info?.(`wechat-daily-report: 已加载，引擎目录 ${config.engineDir}`)
}

// ------------------------------------------------------------------ 内部实现

/** 插件代码版本（面板/自检可读，用来确认加载的是哪一版代码）。 */
const CODE_REVISION = '2026-12-03-sidebar-panel'

const MAX_TEMPLATE_BYTES = 10 * 1024 * 1024

function pluginInfo() {
  return { name: 'dsh-wechat-daily-report', version: '0.4.0', code_revision: CODE_REVISION }
}

/** 只保留文件名，去掉路径分隔符与 .doc / .docx 之外的危险字符。 */
function safeTemplateName(value) {
  const raw = typeof value === 'string' ? value.trim() : ''
  const base = raw.replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_').replace(/^\.+/, '')
  const name = base === '' ? 'template.doc' : base
  if (!/\.docx?$/i.test(name)) throw new Error('模板文件必须是 .doc 或 .docx。')
  return name.length > 120 ? `${name.slice(0, 108)}.doc` : name
}

/**
 * 引擎自检：新入口 scripts/wdr_engine.py 的 doctor 直接返回结构化 JSON
 * （{ok, checks:{python,dependencies,wechat,template}, warnings, error}）；
 * 回退到 `-m wdr` 时用纯文本 doctor。
 */
async function engineDoctor(ctx, config, options) {
  const tolerant = { ...options, allowText: true, tolerateFailure: true }
  try {
    const result = await runEngine(ctx, config, [config.commands.doctor], tolerant)
    const json = result.json && typeof result.json === 'object' ? result.json : null
    return {
      ok: json === null ? false : json.ok !== false,
      mode: json === null ? 'text' : 'json',
      command: json?.command,
      source: json?.source,
      project_root: json?.project_root,
      config_path: json?.config_path,
      checks: json?.checks ?? null,
      warnings: json?.warnings ?? [],
      error: json?.error ?? null,
      json,
      text: result.text,
      stderr: result.stderr,
    }
  } catch (firstError) {
    if (config.engineScript !== '') {
      throw new Error(`引擎 doctor 失败：${messageOf(firstError)}`)
    }
    // 旧 `-m wdr` 入口：不支持 --json，退回纯文本自检。
    const result = await runEngine(ctx, config, [config.commands.doctor], {
      ...tolerant,
      json: false,
    })
    return {
      ok: false,
      mode: 'text-fallback',
      text: result.text,
      stderr: result.stderr,
      note: `新引擎入口调用失败，已退回纯文本 self-check：${messageOf(firstError)}`,
    }
  }
}

/** 把面板字段写回 profile 的插件配置（通过 Harness 的 configEditor，不直接改 YAML 文件）。 */
async function saveConfig(ctx, payload) {
  const entry = ctx.fiber?.entry
  const editor = typeof ctx.get === 'function' ? ctx.get('configEditor') : undefined
  if (!entry || !editor || typeof editor.edit !== 'function') {
    throw new Error('当前 profile 不支持自动保存插件配置（没有 configEditor）。可以先在面板里直接使用，或手工修改 cordis.patch.yml 的 wechat-report 行。')
  }
  const fields = [
    'engineDir', 'pythonPath', 'engineModule', 'engineScript', 'source',
    'templatePath', 'outputDir', 'contentDir', 'dataDir', 'promptPath', 'buildMode',
    'referenceSource', 'referencePath',
    'groups', 'model', 'schedule', 'timeoutMs', 'commands',
  ]
  await editor.edit(entry, (current) => {
    const next = { ...(current ?? {}) }
    for (const field of fields) {
      if (payload?.[field] !== undefined) next[field] = payload[field]
    }
    return next
  })
  return { saved: true, restart: '编辑普通字段会重启插件；刷新面板即可看到新的默认值。' }
}

function defineTool({ name: toolName, description, parameters, run }) {
  return {
    name: toolName,
    description,
    parameters,
    output: {
      schema: { type: 'object', additionalProperties: true },
      render: (_args, value) => [{ type: 'text', text: renderToolText(value) }],
    },
    timeoutMs: 900_000,
    // 工具结果必须是 lossless JSON：undefined 字段会让 Harness 拒绝整个返回值，
    // 所以这里统一做一次 JSON 规范化（undefined 属性被丢弃，数组里的 undefined 变 null）。
    execute: async (args, execution) => jsonSafe(await run(args ?? {}, { signal: execution?.signal })),
  }
}

/** 深度 JSON 规范化：去掉 undefined，保证工具输出与 HTTP 响应都是 lossless JSON。 */
function jsonSafe(value) {
  try {
    return JSON.parse(JSON.stringify(value ?? null))
  } catch {
    return null
  }
}

function renderToolText(value) {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function normalizeGroup(item) {
  if (typeof item === 'string') return { name: item, username: '', remark: '', member_count: null }
  const group = {
    name: textOf(item?.name) || textOf(item?.nickname) || textOf(item?.remark) || textOf(item?.username),
    username: textOf(item?.username),
    remark: textOf(item?.remark),
    member_count: Number.isFinite(Number(item?.member_count)) ? Number(item.member_count) : null,
  }
  return group
}

function emptyParameters() {
  return { type: 'object', properties: {}, additionalProperties: false }
}

function dateParameter() {
  return { type: 'string', description: '报告日期，YYYY-MM-DD；省略时为今天。' }
}

function today() {
  const now = new Date()
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

function clockOf(date) {
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function pad(value) {
  return String(value).padStart(2, '0')
}

function textOf(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error)
}

function writeJson(res, status, body) {
  const payload = `${JSON.stringify(body ?? null)}\n`
  res.statusCode = status
  res.setHeader('content-type', 'application/json; charset=utf-8')
  res.setHeader('cache-control', 'no-store')
  res.end(payload)
}

async function readJsonBody(req, limit = 2 * 1024 * 1024) {
  const chunks = []
  let size = 0
  for await (const chunk of req) {
    const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)
    size += buffer.length
    if (size > limit) throw new Error('请求体过大')
    chunks.push(buffer)
  }
  const text = Buffer.concat(chunks).toString('utf8').trim()
  if (text === '') return {}
  try {
    return JSON.parse(text)
  } catch {
    throw new Error('请求体不是合法 JSON')
  }
}
