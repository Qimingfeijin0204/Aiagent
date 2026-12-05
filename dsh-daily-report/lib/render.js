import { spawn } from 'node:child_process';
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
export const packageRoot = resolve(here, '..');

export const bundledRenderer = join(packageRoot, 'scripts', 'render_daily_report.py');
export const bundledTemplate = join(packageRoot, 'assets', '生产管控日报-模板.docx');

const PYTHON_CANDIDATES = [
  join(homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe'),
  join(homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'bin', 'python3'),
];

/**
 * Launch a child process and collect its output.
 *
 * Pipes are avoided on purpose: some DSH hosts run under a Windows file/pipe
 * sandbox where `spawn` with `stdio: 'pipe'` fails with EPERM. Redirecting the
 * child's stdout/stderr to temp files works in every host we support.
 */
function run(file, args, options = {}) {
  return new Promise((resolvePromise) => {
    const stamp = `${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const outFile = join(tmpdir(), `dsh-daily-report-${stamp}.out`);
    const errFile = join(tmpdir(), `dsh-daily-report-${stamp}.err`);
    const timeout = options.timeout ?? 180000;
    let outFd;
    let errFd;
    let settled = false;
    let timer;
    const cleanup = () => {
      for (const fd of [outFd, errFd]) {
        if (typeof fd === 'number') {
          try {
            closeSync(fd);
          } catch {
            // already closed
          }
        }
      }
      outFd = undefined;
      errFd = undefined;
    };
    const finish = (payload) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      cleanup();
      const read = (path) => {
        let text = '';
        try {
          text = readFileSync(path, 'utf8');
        } catch {
          text = '';
        }
        try {
          unlinkSync(path);
        } catch {
          // ignore
        }
        return text;
      };
      resolvePromise({ ...payload, stdout: payload.stdout ?? read(outFile), stderr: payload.stderr ?? read(errFile) });
    };
    try {
      outFd = openSync(outFile, 'w');
      errFd = openSync(errFile, 'w');
    } catch (error) {
      cleanup();
      resolvePromise({ ok: false, code: -1, stdout: '', stderr: `无法创建临时输出文件：${error.message}`, error });
      return;
    }
    let child;
    try {
      child = spawn(file, args, {
        windowsHide: true,
        stdio: ['ignore', outFd, errFd],
        env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      });
    } catch (error) {
      finish({ ok: false, code: -1, stdout: '', stderr: `无法启动进程：${error.message}`, error });
      return;
    }
    timer = setTimeout(() => {
      try {
        child.kill();
      } catch {
        // already gone
      }
      finish({ ok: false, code: -1, stdout: '', stderr: `执行超时（${Math.round(timeout / 1000)} 秒）` });
    }, timeout);
    child.on('error', (error) => {
      finish({ ok: false, code: -1, stdout: '', stderr: `无法启动进程：${error.message}`, error });
    });
    child.on('close', (code) => {
      finish({ ok: code === 0, code: typeof code === 'number' ? code : -1 });
    });
  });
}

export async function resolvePython(configured) {
  const candidates = [];
  if (configured) candidates.push(configured);
  candidates.push(...PYTHON_CANDIDATES, 'python', 'python3');
  for (const candidate of candidates) {
    if (!candidate) continue;
    if (candidate.includes('\\') || candidate.includes('/')) {
      if (!existsSync(candidate)) continue;
    }
    const probe = await run(candidate, ['-c', 'import docx,sys;sys.stdout.write("ok")'], { timeout: 30000 });
    if (probe.ok && probe.stdout.trim() === 'ok') {
      return { python: candidate, ok: true };
    }
  }
  return {
    python: '',
    ok: false,
    reason: '找不到可用的 Python（需要 python-docx）。可在设置里填写 python.exe 的完整路径。',
  };
}

export function resolveTemplate(configured) {
  if (configured && existsSync(configured)) return configured;
  if (existsSync(bundledTemplate)) return bundledTemplate;
  return '';
}

export function safeFileName(pattern, date) {
  const pad = (v) => String(v).padStart(2, '0');
  const [y, m, d] = (date || '').split('-');
  const label = y && m && d ? `${Number(m)}月${Number(d)}日` : date;
  const filled = (pattern || '生产管控日报-{date}.docx')
    .replaceAll('{date}', date || '')
    .replaceAll('{label}', label || '')
    .replace(/\{yyyy\}/g, y || '')
    .replace(/\{MM\}/g, pad(m || ''))
    .replace(/\{dd\}/g, pad(d || ''));
  // Strip characters Windows rejects in file names.
  return filled.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_');
}

export function uniquePath(dir, fileName) {
  const base = resolve(dir, fileName);
  if (!existsSync(base)) return base;
  const dot = fileName.lastIndexOf('.');
  const stem = dot > 0 ? fileName.slice(0, dot) : fileName;
  const ext = dot > 0 ? fileName.slice(dot) : '';
  for (let i = 2; i < 1000; i += 1) {
    const candidate = resolve(dir, `${stem}(${i})${ext}`);
    if (!existsSync(candidate)) return candidate;
  }
  return base;
}

export function ensureDir(dir) {
  mkdirSync(dir, { recursive: true });
  return dir;
}

export function assertWritableDir(dir) {
  if (!dir) throw new Error('还没有选择输出目录');
  ensureDir(dir);
  const probe = join(dir, `.dsh-write-test-${Date.now()}.tmp`);
  try {
    writeFileSync(probe, 'ok', 'utf8');
  } catch (error) {
    throw new Error(`输出目录不可写：${error.message}`);
  }
  try {
    unlinkSync(probe);
  } catch {
    // A leftover probe file is harmless.
  }
  return true;
}

export async function renderReport({ python, template, data, outputPath, workDir }) {
  if (!template || !existsSync(template)) throw new Error('模板文件不存在，请在设置里选择模板 docx');
  ensureDir(workDir);
  const dataFile = join(workDir, `data-${Date.now()}.json`);
  writeFileSync(dataFile, JSON.stringify(data, null, 2), 'utf8');
  ensureDir(dirname(outputPath));
  const result = await run(python, [bundledRenderer, template, dataFile, outputPath], { timeout: 180000 });
  if (!result.ok) {
    const detail = `${result.stderr || ''}`.trim() || `${result.stdout || ''}`.trim() || `退出码 ${result.code}`;
    throw new Error(`渲染失败：${detail.slice(0, 1200)}`);
  }
  if (!existsSync(outputPath)) throw new Error('渲染结束但没有生成文件');
  const stat = statSync(outputPath);
  return {
    path: outputPath,
    bytes: stat.size,
    dataFile,
    stdout: result.stdout.trim(),
  };
}

export function readBundledTemplateInfo() {
  return existsSync(bundledTemplate)
    ? { path: bundledTemplate, exists: true }
    : { path: bundledTemplate, exists: false };
}

export function readTextIfExists(file) {
  try {
    return readFileSync(file, 'utf8');
  } catch {
    return '';
  }
}
