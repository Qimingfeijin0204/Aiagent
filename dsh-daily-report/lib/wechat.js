import { spawn } from 'node:child_process';
import { closeSync, existsSync, openSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
export const packageRoot = resolve(here, '..');
export const wechatScript = join(packageRoot, 'scripts', 'wechat-uia.ps1');

/**
 * Windows PowerShell 5.1 decodes BOM-less scripts as ANSI, which corrupts the
 * Chinese string literals in the collector and turns them into syntax errors.
 * Make sure the file always starts with a UTF-8 BOM before running it.
 */
function ensureUtf8Bom(path) {
  try {
    const bytes = readFileSync(path);
    if (bytes.length >= 3 && bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) return;
    writeFileSync(path, Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), bytes]));
  } catch {
    // best effort: the script still runs when it contains ASCII only
  }
}

function powershell() {
  const systemRoot = process.env.SystemRoot || 'C:\\Windows';
  const candidates = [
    join(systemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'),
    'powershell.exe',
    'pwsh.exe',
  ];
  for (const candidate of candidates) {
    if (candidate.includes('\\') ? existsSync(candidate) : true) return candidate;
  }
  return 'powershell.exe';
}

function tempFile(tag) {
  return join(tmpdir(), `dsh-wechat-${tag}-${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}.txt`);
}

/**
 * Run a process with file-backed stdio.
 *
 * DSH hosts on Windows can refuse pipe-backed stdio (`spawn EPERM`), so both
 * output streams are redirected to temp files and read back afterwards.
 */
function runProcess(file, args, timeoutMs) {
  return new Promise((resolvePromise) => {
    const stdoutFile = tempFile('out');
    const stderrFile = tempFile('err');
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
    const readAndRemove = (path) => {
      let text = '';
      try {
        text = readFileSync(path, 'utf8');
      } catch {
        text = '';
      }
      try {
        rmSync(path, { force: true });
      } catch {
        // ignore
      }
      return text;
    };
    const finish = (payload) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      cleanup();
      resolvePromise({
        ...payload,
        stdout: readAndRemove(stdoutFile),
        stderr: readAndRemove(stderrFile),
      });
    };
    try {
      outFd = openSync(stdoutFile, 'w');
      errFd = openSync(stderrFile, 'w');
    } catch (error) {
      cleanup();
      resolvePromise({ ok: false, code: -1, stdout: '', stderr: `无法创建临时文件：${error.message}` });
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
      finish({ ok: false, code: -1, stdout: '', stderr: `无法启动 PowerShell：${error.message}` });
      return;
    }
    timer = setTimeout(() => {
      try {
        child.kill();
      } catch {
        // already gone
      }
      finish({ ok: false, code: -1, killed: true, stdout: '', stderr: '执行超时' });
    }, timeoutMs);
    child.on('error', (error) => {
      finish({ ok: false, code: -1, stdout: '', stderr: `无法启动 PowerShell：${error.message}` });
    });
    child.on('close', (code) => {
      finish({ ok: code === 0, code: typeof code === 'number' ? code : -1 });
    });
  });
}

async function runScript({ mode, group, limit, timeoutMs }) {
  if (!existsSync(wechatScript)) {
    return { ok: false, error: `采集脚本缺失：${wechatScript}` };
  }
  ensureUtf8Bom(wechatScript);
  const outFile = tempFile('result');
  const args = [
    '-NoProfile',
    '-NonInteractive',
    '-ExecutionPolicy',
    'Bypass',
    '-File',
    wechatScript,
    '-Mode',
    mode,
    '-OutFile',
    outFile,
  ];
  if (group) args.push('-Group', group);
  if (limit) args.push('-Limit', String(limit));

  let result;
  try {
    result = await runProcess(powershell(), args, timeoutMs || 60000);
  } catch (error) {
    return { ok: false, error: `调用 PowerShell 失败：${error.message}` };
  }

  let payload;
  try {
    if (existsSync(outFile)) {
      payload = JSON.parse(readFileSync(outFile, 'utf8').replace(/^\uFEFF/, ''));
    }
  } catch (parseError) {
    payload = { ok: false, error: `解析采集结果失败：${parseError.message}` };
  }
  try {
    if (existsSync(outFile)) rmSync(outFile, { force: true });
  } catch {
    // ignore
  }
  if (!payload) {
    const reason =
      (result.killed ? '采集超时' : '') ||
      String(result.stderr || '')
        .trim()
        .split(/\r?\n/)
        .slice(-3)
        .join(' ') ||
      String(result.stdout || '').trim().slice(-400) ||
      '采集脚本没有输出';
    payload = { ok: false, error: reason };
  }
  return payload;
}

/** Is the WeChat client running and reachable through UI Automation? */
export async function status(config) {
  return runScript({ mode: 'status', timeoutMs: config?.timeoutMs || 30000 });
}

/** List the group conversations visible in the WeChat window. */
export async function listGroups(config) {
  return runScript({ mode: 'groups', timeoutMs: config?.timeoutMs || 60000 });
}

/** Pull the most recent messages of one group conversation. */
export async function collectGroup(groupName, { limit = 60, timeoutMs = 90000 } = {}) {
  return runScript({ mode: 'messages', group: groupName, limit, timeoutMs });
}
