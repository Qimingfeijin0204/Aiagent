/**
 * 引擎调用层：通过 ctx.subprocess 调用 WDR 引擎 JSON CLI（scripts/wdr_engine.py）。
 *
 * 契约（wechat-daily-report/docs/engine-cli.md）：
 *   调用：<pythonPath> <engineScript> <doctor|groups|collect|build> --json
 *   cwd：engineDir；env 额外加 PYTHONIOENCODING=utf-8 / PYTHONUTF8=1
 *   成功：{ ok:true,  command, ... }
 *   失败：{ ok:false, command, error:{ code, message, action } }
 *   退出码：0 成功 / 1 运行时 / 2 用法 / 3 配置
 *
 * 入口形态（二选一，优先脚本）：
 *   - 脚本形态：python <engineDir>\scripts\wdr_engine.py <子命令> ...  （默认，若脚本存在）
 *   - 模块形态：python -m <engineModule> <子命令> ...                 （回退，例如 -m wdr）
 *
 * stdout 只应有 JSON，但旧入口/第三方日志可能混入，因此先整体 parse，失败再扫描第一个
 * 可解析的 JSON 值；stderr 只在报错与提示里透出。
 */
import path from 'node:path'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const PACKAGE_DIR = path.dirname(path.dirname(fileURLToPath(import.meta.url)))

/**
 * 默认引擎目录：优先用随包附带的 engine/（已建好 .venv 时），
 * 否则回退到本机开发目录（插件是从那里安装的）。
 */
export const DEFAULT_ENGINE_DIR = (() => {
  const bundled = path.join(PACKAGE_DIR, 'engine')
  const bundledPython = path.join(bundled, '.venv', 'Scripts', 'python.exe')
  if (existsSync(path.join(bundled, 'scripts', 'wdr_engine.py')) && existsSync(bundledPython)) return bundled
  return 'D:\\ai-coding-projects\\Deep\\wechat-daily-report'
})()

/** 默认采集群（Lead 定的 7 个核心群；config.groups 显式给了数组时不使用）。 */
export const DEFAULT_GROUPS = [
  '省生场管控日报和中期预报',
  '地市日报群',
  '每日中期预报群',
  '生产作业表',
  '日报报送群',
  '生产管控室',
  '生产管控现场部署群',
]

/** 日志/告警里展示的候选模板（相对 engineDir）；存在即作为默认模板。 */
export const DEFAULT_TEMPLATE_RELATIVE = path.join('examples', '生产管控日报.template.docx')

const MAX_STDOUT_BYTES = 16 * 1024 * 1024
const MAX_STDERR_BYTES = 2 * 1024 * 1024

/** 把 patch config 归一化成内部配置（缺省值集中在这里）。 */
export function normalizeConfig(raw = {}) {
  const source = raw && typeof raw === 'object' ? raw : {}
  const engineDir = textOf(source.engineDir ?? source.engine_dir) || DEFAULT_ENGINE_DIR
  const pythonPath = textOf(source.pythonPath ?? source.python_path)
    || path.join(engineDir, '.venv', 'Scripts', 'python.exe')
  const outputDir = textOf(source.outputDir ?? source.output_dir)
    || path.join(engineDir, 'output')
  const configuredScript = textOf(source.engineScript ?? source.engine_script)
  const defaultScript = path.join(engineDir, 'scripts', 'wdr_engine.py')
  // 显式配置优先；未配置时若新引擎入口存在就用它，否则回退 `-m wdr`。
  const engineScript = configuredScript !== ''
    ? configuredScript
    : existsSync(defaultScript) ? defaultScript : ''
  const commands = {
    doctor: 'doctor',
    groups: 'groups',
    collect: 'collect',
    build: 'build',
    attachments: 'attachments',
    govTables: 'gov-tables',
    ...(source.commands && typeof source.commands === 'object' ? source.commands : {}),
  }
  const model = source.model && typeof source.model === 'object'
    ? { provider: textOf(source.model.provider), model: textOf(source.model.model) }
    : undefined
  const scheduleSource = source.schedule && typeof source.schedule === 'object' ? source.schedule : {}
  return {
    engineDir,
    pythonPath,
    engineModule: textOf(source.engineModule ?? source.engine_module) || 'wdr',
    engineScript,
    source: textOf(source.source),
    outputDir,
    templatePath: textOf(source.templatePath ?? source.template_path),
    contentDir: textOf(source.contentDir ?? source.content_dir) || outputDir,
    dataDir: textOf(source.dataDir ?? source.data_dir),
    promptPath: textOf(source.promptPath ?? source.prompt_path),
    referencePath: textOf(source.referencePath ?? source.reference_path),
    referenceSource: normalizeReferenceSource(source.referenceSource ?? source.reference_source),
    buildMode: textOf(source.buildMode ?? source.build_mode),
    groups: Array.isArray(source.groups)
      ? source.groups.map((item) => String(item)).filter(Boolean)
      : [...DEFAULT_GROUPS],
    commands,
    model,
    timeoutMs: positiveInt(source.timeoutMs ?? source.timeout_ms, 300000),
    schedule: {
      enabled: scheduleSource.enabled === true,
      time: /^\d{1,2}:\d{2}$/.test(textOf(scheduleSource.time)) ? textOf(scheduleSource.time) : '08:30',
      groups: Array.isArray(scheduleSource.groups)
        ? scheduleSource.groups.map((item) => String(item)).filter(Boolean)
        : null,
    },
  }
}

/** 解析实际使用的模板：显式配置优先，否则用 engineDir 下的默认候选（存在才用）。 */
export function resolveTemplatePath(config) {
  const configured = config.templatePath
  if (configured !== '') return path.isAbsolute(configured) ? configured : path.resolve(config.engineDir, configured)
  const candidate = path.join(config.engineDir, DEFAULT_TEMPLATE_RELATIVE)
  return existsSync(candidate) ? candidate : ''
}

/** 解析显式参考日报路径（相对路径以 engineDir 为基准；空/不存在返回 ''）。 */
export function resolveReferencePath(config) {
  const configured = textOf(config.referencePath)
  if (configured === '') return ''
  const absolute = path.isAbsolute(configured) ? configured : path.resolve(config.engineDir, configured)
  return existsSync(absolute) ? absolute : ''
}

/** 面板与工具共用的“配置快照”（不含任何密钥）。 */
export function publicConfig(config) {
  const template = resolveTemplatePath(config)
  const reference = resolveReferencePath(config)
  return {
    engineDir: config.engineDir,
    pythonPath: config.pythonPath,
    engineModule: config.engineModule,
    engineScript: config.engineScript || null,
    source: config.source || null,
    outputDir: config.outputDir,
    dataDir: config.dataDir || null,
    templatePath: config.templatePath,
    resolvedTemplatePath: template,
    buildMode: config.buildMode || null,
    referencePath: config.referencePath,
    resolvedReferencePath: reference || null,
    referenceSource: config.referenceSource,
    groups: config.groups,
    commands: config.commands,
    schedule: config.schedule,
    model: config.model ?? null,
    engineExists: existsSync(config.engineDir),
    pythonExists: existsSync(config.pythonPath),
    engineScriptExists: config.engineScript === '' ? null : existsSync(config.engineScript),
    templateExists: template === '' ? false : existsSync(template),
    referencePathExists: reference !== '',
    outputDirExists: existsSync(config.outputDir),
  }
}

/**
 * 调用引擎。
 * @param {object} ctx 插件上下文（用 ctx.get('subprocess')，避免硬依赖）
 * @param {object} config normalizeConfig 的结果
 * @param {string[]} args 子命令及参数（不含 --json，本函数自动追加）
 * @param {{signal?: AbortSignal, allowText?: boolean, tolerateFailure?: boolean}} [options]
 *   allowText=true：stdout 不是 JSON 也不报错（旧入口自检用）；
 *   tolerateFailure=true：引擎返回 {ok:false,error} 时不抛错，把 JSON 交给调用方展示。
 * @returns {Promise<{ok:boolean, exitCode:number|null, json?:any, text:string, stderr:string, argv:string[]}>}
 */
export async function runEngine(ctx, config, args, options = {}) {
  const subprocess = typeof ctx.get === 'function' ? ctx.get('subprocess') : ctx.subprocess
  if (!subprocess || typeof subprocess.spawn !== 'function') {
    throw new Error('当前 Harness 没有 subprocess 服务，无法调用 Python 引擎。请在带桌面运行时（desktop profile）的会话里使用。')
  }
  if (!existsSync(config.engineDir)) {
    throw new Error(`引擎目录不存在：${config.engineDir}。请在插件配置 engineDir 中指定 wechat-daily-report 目录。`)
  }
  if (!existsSync(config.pythonPath)) {
    throw new Error(`找不到 Python 解释器：${config.pythonPath}。请在插件配置 pythonPath 中指定，或先创建引擎虚拟环境。`)
  }

  const argv = buildArgv(config, args, options)
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), config.timeoutMs)
  const forwardAbort = () => controller.abort()
  if (options.signal) {
    if (options.signal.aborted) controller.abort()
    else options.signal.addEventListener('abort', forwardAbort, { once: true })
  }

  let handle
  try {
    handle = subprocess.spawn({
      argv,
      cwd: config.engineDir,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      stdio: {
        stdin: 'ignore',
        stdout: { maxBytes: MAX_STDOUT_BYTES },
        stderr: { maxBytes: MAX_STDERR_BYTES },
      },
      graceMs: 5000,
      signal: controller.signal,
    })
  } catch (error) {
    clearTimeout(timer)
    throw new Error(`启动引擎进程失败（${argv.join(' ')}）：${messageOf(error)}`)
  }

  let outcome
  try {
    outcome = await handle.done
  } finally {
    clearTimeout(timer)
    if (options.signal) options.signal.removeEventListener('abort', forwardAbort)
  }

  const stdout = handle.collected?.stdout?.readFrom(0)?.text ?? ''
  const stderr = handle.collected?.stderr?.readFrom(0)?.text ?? ''
  const exitCode = typeof outcome?.exitCode === 'number' ? outcome.exitCode : null
  const json = extractJson(stdout)
  const failed = json !== undefined && typeof json === 'object' && json.ok === false

  if (failed && options.tolerateFailure === true) {
    return { ok: false, exitCode, json, text: stdout, stderr, argv }
  }
  if (failed) throw engineFailureError(json, args, exitCode, stderr, stdout)
  if (exitCode !== 0) {
    // allowText：旧入口的纯文本自检（doctor 可能以非 0 退出但仍有可用输出）
    if (json === undefined && options.allowText === true) {
      return { ok: false, exitCode, text: stdout, stderr, argv }
    }
    const detail = tail(stderr) || tail(stdout) || '(无输出)'
    throw new Error(`引擎命令失败（退出码 ${exitCode}）：${args.join(' ')}\n${detail}`)
  }
  if (json === undefined && options.allowText !== true) {
    throw new Error(`引擎没有输出可解析的 JSON：${args.join(' ')}\n${tail(stdout) || '(stdout 为空)'}`)
  }
  return { ok: json !== undefined, exitCode, json, text: stdout, stderr, argv }
}

/** 拼出实际执行的 argv（脚本入口优先；groups/collect 支持 --source 覆盖数据源）。 */
export function buildArgv(config, args, options = {}) {
  const head = config.engineScript
    ? [config.pythonPath, config.engineScript]
    : [config.pythonPath, '-m', config.engineModule]
  const body = [...args]
  const command = body[0]
  if (config.source !== '' && (command === 'groups' || command === 'collect')) {
    body.push('--source', config.source)
  }
  if (options.json !== false) body.push('--json')
  return [...head, ...body]
}

/** 把引擎的 {ok:false,error} 转成带 code/action 的中文错误。 */
function engineFailureError(json, args, exitCode, stderr, stdout) {
  const error = json && typeof json === 'object' ? json.error ?? {} : {}
  const code = textOf(error.code) || `EXIT_${exitCode ?? 'UNKNOWN'}`
  const message = textOf(error.message) || tail(stderr) || tail(stdout) || '引擎返回失败但没有错误信息'
  const action = textOf(error.action)
  const parts = [`引擎返回失败（${code}）：${message}`]
  if (action !== '' && action !== message) parts.push(`建议：${action}`)
  if (stderr.trim() !== '' && !message.includes(stderr.trim())) parts.push(`stderr：${tail(stderr, 800)}`)
  return new Error(parts.join('\n'))
}

/** 在混杂文本中定位第一个合法 JSON 值（引擎日志可能混进 stdout）。 */
export function extractJson(text) {
  const trimmed = String(text ?? '').replace(/^\uFEFF/, '').trim()
  if (trimmed === '') return undefined
  try {
    return JSON.parse(trimmed)
  } catch {
    // 继续在文本里找
  }
  for (let start = 0; start < trimmed.length; start += 1) {
    const first = trimmed[start]
    if (first !== '{' && first !== '[') continue
    const end = matchBracketEnd(trimmed, start)
    if (end < 0) continue
    try {
      return JSON.parse(trimmed.slice(start, end + 1))
    } catch {
      // 找下一处起点
    }
  }
  return undefined
}

/** 从 start 处的 { 或 [ 开始，返回与之配对的右括号下标；扫描时跳过字符串内容。 */
function matchBracketEnd(text, start) {
  const stack = []
  let inString = false
  let escaped = false
  for (let index = start; index < text.length; index += 1) {
    const char = text[index]
    if (inString) {
      if (escaped) escaped = false
      else if (char === '\\') escaped = true
      else if (char === '"') inString = false
      continue
    }
    if (char === '"') {
      inString = true
      continue
    }
    if (char === '{' || char === '[') {
      stack.push(char)
      continue
    }
    if (char === '}' || char === ']') {
      const open = stack.pop()
      if (open === undefined) return -1
      if ((open === '{' && char !== '}') || (open === '[' && char !== ']')) return -1
      if (stack.length === 0) return index
    }
  }
  return -1
}

/** 从引擎返回的 JSON 里取出文件路径字段（不同子命令字段名不同）。 */
export function pickPath(value, keys) {
  if (!value || typeof value !== 'object') return undefined
  for (const key of keys) {
    const candidate = value[key]
    if (typeof candidate === 'string' && candidate.trim() !== '') return candidate
    if (candidate && typeof candidate === 'object') {
      const nested = candidate.path ?? candidate.output ?? candidate.file
      if (typeof nested === 'string' && nested.trim() !== '') return nested
    }
  }
  return undefined
}

/** 收集 JSON 里的 warnings 数组（字符串化）。 */
export function warningsOf(value) {
  if (!value || typeof value !== 'object') return []
  const raw = value.warnings
  if (!Array.isArray(raw)) return []
  return raw.map((item) => (typeof item === 'string' ? item : JSON.stringify(item)))
}

function textOf(value) {
  return typeof value === 'string' ? value.trim() : ''
}

function positiveInt(value, fallback) {
  const number = Number(value)
  return Number.isFinite(number) && number > 0 ? Math.floor(number) : fallback
}

/** 参考日报来源：auto（早于 D 的 content 优先，没有再用 examples 样例）/ recent / example。 */
function normalizeReferenceSource(value) {
  const text = textOf(value)
  return text === 'recent' || text === 'example' ? text : 'auto'
}

function tail(text, limit = 2000) {
  const value = String(text ?? '').trim()
  return value.length <= limit ? value : `…${value.slice(-limit)}`
}

function messageOf(error) {
  return error instanceof Error ? error.message : String(error)
}
