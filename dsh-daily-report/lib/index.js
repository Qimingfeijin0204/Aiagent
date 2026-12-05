import { execFile } from 'node:child_process';
import { existsSync, readdirSync, statSync } from 'node:fs';
import { join, parse as parsePath, resolve } from 'node:path';

import { FIELD_LABELS, extract } from './extract.js';
import * as renderer from './render.js';
import { PLUGIN_NAME, Store, defaultOutputDir, messageKey } from './store.js';
import * as wechat from './wechat.js';

export const name = PLUGIN_NAME;
export const inject = ['webServer'];

const BASE = `/plugins/${PLUGIN_NAME}`;

const MIME_JSON = { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' };

function sendJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, { ...MIME_JSON, 'content-length': Buffer.byteLength(body) });
  res.end(body);
}

function sendError(res, status, message) {
  sendJson(res, status, { ok: false, error: message });
}

function readJsonBody(req, limit = 2 * 1024 * 1024) {
  return new Promise((resolvePromise, reject) => {
    const chunks = [];
    let size = 0;
    let done = false;
    const finish = (error, value) => {
      if (done) return;
      done = true;
      req.off('data', onData);
      req.off('end', onEnd);
      req.off('error', onError);
      req.off('aborted', onAbort);
      if (error) reject(error);
      else resolvePromise(value);
    };
    const onData = (chunk) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      size += buf.length;
      if (size > limit) {
        finish(new Error('请求体过大'));
        req.resume();
        return;
      }
      chunks.push(buf);
    };
    const onEnd = () => {
      const raw = Buffer.concat(chunks).toString('utf8').trim();
      if (!raw) {
        finish(undefined, {});
        return;
      }
      try {
        const value = JSON.parse(raw);
        finish(undefined, value && typeof value === 'object' ? value : {});
      } catch {
        finish(new Error('请求体不是合法 JSON'));
      }
    };
    const onError = () => finish(new Error('读取请求体失败'));
    const onAbort = () => finish(new Error('请求被中断'));
    req.on('data', onData);
    req.once('end', onEnd);
    req.once('error', onError);
    req.once('aborted', onAbort);
  });
}

/** Mirror of the harness route-auth contract: reject when no owner peer can be proven. */
function rejectionFor(ctx, req, peer) {
  const reject = (code) => code;
  if (peer !== undefined) {
    if (peer?.signal?.aborted === true) return reject(401);
    if (peer?.principal?.kind !== undefined && peer.principal.kind !== 'owner') return reject(403);
    return undefined;
  }
  let connection;
  try {
    connection = ctx.get?.('connection');
  } catch {
    connection = undefined;
  }
  if (connection === undefined) return reject(503);
  if (typeof connection.requestRejection === 'function') {
    try {
      return connection.requestRejection(req);
    } catch {
      return reject(503);
    }
  }
  return reject(503);
}

function todayIso() {
  const now = new Date();
  const pad = (v) => String(v).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function listSubdirectories(target) {
  const result = [];
  for (const entry of readdirSync(target, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    if (entry.name.startsWith('.')) continue;
    result.push({ name: entry.name, path: join(target, entry.name) });
  }
  result.sort((a, b) => a.name.localeCompare(b.name, 'zh-Hans-CN'));
  return result;
}

function windowsRoots() {
  const roots = [];
  const letters = 'CDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
  for (const letter of letters) {
    const drive = `${letter}:\\`;
    try {
      if (existsSync(drive)) roots.push({ name: `${letter}:\\`, path: drive });
    } catch {
      // skip unreadable drive
    }
  }
  return roots;
}

function isWritable(dir) {
  try {
    renderer.assertWritableDir(dir);
    return { writable: true };
  } catch (error) {
    return { writable: false, error: error.message };
  }
}

function summariseMessages(messages) {
  const byGroup = new Map();
  for (const message of messages) {
    const key = message.groupId || message.groupName || 'unknown';
    const bucket = byGroup.get(key) || { groupId: key, name: message.groupName || key, count: 0, lastTs: '' };
    bucket.count += 1;
    if ((message.ts || '') > bucket.lastTs) bucket.lastTs = message.ts || '';
    byGroup.set(key, bucket);
  }
  return [...byGroup.values()].sort((a, b) => b.count - a.count);
}

function normaliseGroup(raw) {
  return {
    id: raw.id || `g-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    name: String(raw.name || '').trim(),
    source: raw.source === 'manual' ? 'manual' : 'wechat',
    enabled: raw.enabled !== false,
    note: String(raw.note || '').trim(),
  };
}

function buildRoutes(ctx, store) {
  const stateHandler = async (req, res) => {
    const config = store.loadConfig();
    const messages = store.readMessages();
    const template = renderer.resolveTemplate(config.templatePath);
    const outputDir = config.outputDir || defaultOutputDir();
    let outputExists = false;
    try {
      outputExists = existsSync(outputDir);
    } catch {
      outputExists = false;
    }
    sendJson(res, 200, {
      ok: true,
      plugin: { name: PLUGIN_NAME, version: '0.1.0', base: BASE },
      config,
      today: todayIso(),
      groups: config.groups,
      messages: { total: messages.length, byGroup: summariseMessages(messages) },
      reports: store.readReports().slice(0, 12),
      env: {
        platform: process.platform,
        template: { path: template, exists: Boolean(template), bundled: renderer.bundledTemplate },
        outputDir,
        outputExists,
        output: outputExists ? isWritable(outputDir) : { writable: null },
        python: await renderer.resolvePython(config.pythonPath).then((r) => ({
          ok: r.ok,
          path: r.python,
          reason: r.reason,
        })),
      },
      fields: FIELD_LABELS,
    });
  };

  const configHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const patch = {};
    for (const key of ['department', 'reportDate', 'templatePath', 'outputDir', 'fileNamePattern', 'pythonPath', 'fieldDefaults', 'wechat']) {
      if (body[key] !== undefined) patch[key] = body[key];
    }
    const config = store.saveConfig(patch);
    sendJson(res, 200, { ok: true, config });
  };

  const groupsHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const config = store.loadConfig();
    let groups = config.groups.slice();
    const action = body.action || 'add';
    if (action === 'add') {
      const incoming = normaliseGroup(body.group || {});
      if (!incoming.name) {
        sendError(res, 400, '群名称不能为空');
        return;
      }
      const existing = groups.find((g) => g.name === incoming.name);
      if (existing) {
        groups = groups.map((g) => (g.name === incoming.name ? { ...g, ...incoming, id: g.id } : g));
      } else {
        groups.push(incoming);
      }
    } else if (action === 'remove') {
      groups = groups.filter((g) => g.id !== body.id && g.name !== body.name);
      const doomed = config.groups.filter((g) => g.id === body.id || g.name === body.name).map((g) => g.id);
      const remaining = store.readMessages().filter((m) => !doomed.includes(m.groupId));
      if (remaining.length !== store.readMessages().length) {
        store.removeMessages(
          store
            .readMessages()
            .filter((m) => doomed.includes(m.groupId))
            .map((m) => m.key),
        );
      }
    } else if (action === 'toggle') {
      groups = groups.map((g) => (g.id === body.id ? { ...g, enabled: body.enabled !== false } : g));
    } else if (action === 'set') {
      groups = (Array.isArray(body.groups) ? body.groups : []).map(normaliseGroup).filter((g) => g.name);
    }
    const saved = store.saveConfig({ groups });
    sendJson(res, 200, { ok: true, groups: saved.groups });
  };

  const detectHandler = async (req, res) => {
    const config = store.loadConfig();
    let status;
    try {
      status = await wechat.status(config.wechat);
    } catch (error) {
      sendJson(res, 200, {
        ok: false,
        available: false,
        error: `无法启动微信采集脚本：${error?.message || error}`,
        status: { running: false, window: '' },
        groups: [],
      });
      return;
    }
    if (!status.ok || !status.available) {
      sendJson(res, 200, {
        ok: false,
        available: false,
        error: status.error || status.detail || '微信客户端不可用',
        status: { running: Boolean(status.running), window: status.window || '' },
        groups: [],
      });
      return;
    }
    const detected = await wechat.listGroups(config.wechat);
    if (!detected.ok) {
      sendJson(res, 200, { ok: false, available: true, error: detected.error || '读取微信群列表失败', groups: [] });
      return;
    }
    const known = new Set(config.groups.map((g) => g.name));
    const groups = (detected.groups || []).map((groupName) => ({
      name: groupName,
      added: known.has(groupName),
    }));
    sendJson(res, 200, { ok: true, available: true, window: detected.window || status.window || '', groups });
  };

  const collectHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const config = store.loadConfig();
    const selectedIds = Array.isArray(body.groupIds) ? body.groupIds : [];
    const targets = config.groups.filter(
      (g) => g.enabled !== false && (selectedIds.length === 0 || selectedIds.includes(g.id)),
    );
    if (targets.length === 0) {
      sendError(res, 400, '还没有选择要采集的微信群');
      return;
    }
    const limit = Number.parseInt(String(body.limit ?? 60), 10) || 60;
    const report = [];
    let addedTotal = 0;
    for (const group of targets) {
      if (group.source === 'manual') {
        report.push({ group: group.name, ok: true, added: 0, note: '手工群：请用「粘贴导入」添加消息' });
        continue;
      }
      const pull = await wechat.collectGroup(group.name, {
        limit,
        timeoutMs: config.wechat?.timeoutMs || 90000,
      });
      if (!pull.ok) {
        report.push({ group: group.name, ok: false, added: 0, error: pull.error || '采集失败' });
        continue;
      }
      const incoming = (pull.messages || [])
        .map((m) => ({
          groupId: group.id,
          groupName: group.name,
          sender: m.sender || '',
          text: m.text || '',
          ts: m.ts || new Date().toISOString().replace('T', ' ').slice(0, 19),
          source: 'wechat',
        }))
        .filter((m) => m.text.trim());
      const added = store.appendMessages(incoming);
      addedTotal += added.length;
      report.push({ group: group.name, ok: true, added: added.length, seen: incoming.length, hint: pull.hint || '' });
    }
    store.saveConfig({ lastCollectedAt: new Date().toISOString() });
    sendJson(res, 200, {
      ok: report.some((r) => r.ok),
      added: addedTotal,
      groups: report,
      total: store.readMessages().length,
    });
  };

  const importHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const config = store.loadConfig();
    const text = String(body.text || '').trim();
    if (!text) {
      sendError(res, 400, '粘贴内容为空');
      return;
    }
    let group = config.groups.find((g) => g.id === body.groupId) || config.groups.find((g) => g.name === body.groupName);
    if (!group) {
      group = normaliseGroup({ name: String(body.groupName || '手工导入').trim(), source: 'manual' });
      store.saveConfig({ groups: [...config.groups, group] });
    }
    const ts = String(body.ts || '').trim() || new Date().toISOString().replace('T', ' ').slice(0, 19);
    const records = text
      .split(/^-{3,}$/m)
      .map((block) => block.trim())
      .filter(Boolean)
      .map((block) => ({
        groupId: group.id,
        groupName: group.name,
        sender: String(body.sender || '手工导入').trim(),
        text: block,
        ts,
        source: 'import',
      }));
    const added = store.appendMessages(records);
    sendJson(res, 200, { ok: true, added: added.length, group });
  };

  const messagesHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const config = store.loadConfig();
    if (body.action === 'remove') {
      const keys = Array.isArray(body.keys) ? body.keys : [];
      const before = store.readMessages().length;
      store.removeMessages(keys);
      sendJson(res, 200, { ok: true, removed: before - store.readMessages().length });
      return;
    }
    if (body.action === 'clear') {
      const keys = store.readMessages().map((m) => m.key);
      store.removeMessages(keys);
      sendJson(res, 200, { ok: true, removed: keys.length });
      return;
    }
    const groupFilter = body.groupId ? config.groups.find((g) => g.id === body.groupId) : undefined;
    const messages = store.readMessages()
      .filter((m) => (groupFilter ? m.groupId === groupFilter.id : true))
      .slice(-(Number.parseInt(String(body.limit ?? 200), 10) || 200));
    sendJson(res, 200, { ok: true, messages: messages.reverse() });
  };

  const collectMessages = (config, body) => {
    const all = store.readMessages();
    const selected = Array.isArray(body.groupIds) && body.groupIds.length > 0 ? body.groupIds : undefined;
    const filtered = selected ? all.filter((m) => selected.includes(m.groupId)) : all;
    if (body.scope === 'today') {
      const day = (body.date || config.reportDate || todayIso()).slice(0, 10);
      const sameDay = filtered.filter((m) => String(m.ts || '').slice(0, 10) === day);
      return sameDay.length > 0 ? sameDay : filtered;
    }
    return filtered;
  };

  const previewHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const config = store.loadConfig();
    const date = String(body.date || config.reportDate || todayIso()).slice(0, 10);
    const messages = collectMessages(config, body);
    const result = extract({ messages, config, date });
    const previous = store.readDataFile('last-data.json');
    sendJson(res, 200, {
      ok: true,
      date,
      data: result.data,
      stats: result.stats,
      issues: result.issues,
      missing: result.missing,
      unmatched: result.unmatched.slice(0, 40),
      previous: previous ? { date: previous.__meta?.date || '' } : undefined,
      fields: FIELD_LABELS,
    });
  };

  const generateHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const config = store.loadConfig();
    const date = String(body.date || config.reportDate || todayIso()).slice(0, 10);
    const messages = collectMessages(config, body);
    const result = extract({ messages, config, date });
    const data = body.data && typeof body.data === 'object' ? { ...result.data, ...body.data } : result.data;

    const outputDir = String(body.outputDir || config.outputDir || defaultOutputDir()).trim();
    const python = await renderer.resolvePython(config.pythonPath);
    if (!python.ok) {
      sendError(res, 400, python.reason || '找不到可用的 Python');
      return;
    }
    const template = renderer.resolveTemplate(String(config.templatePath || ''));
    if (!template) {
      sendError(res, 400, '模板文件不存在：请在设置里指定模板 docx 的完整路径');
      return;
    }
    try {
      renderer.assertWritableDir(outputDir);
    } catch (error) {
      sendError(res, 400, error.message);
      return;
    }
    const fileName = renderer.safeFileName(config.fileNamePattern, date);
    const outputPath = renderer.uniquePath(outputDir, fileName);
    let rendered;
    try {
      rendered = await renderer.renderReport({
        python: python.python,
        template,
        data,
        outputPath,
        workDir: join(store.root, 'build'),
      });
    } catch (error) {
      sendJson(res, 500, { ok: false, error: String(error.message || error) });
      return;
    }
    store.saveConfig({ outputDir });
    store.writeDataFile('last-data.json', { ...data, __meta: { date, generatedAt: new Date().toISOString() } });
    const record = {
      date,
      fileName: parsePath(outputPath).base,
      path: outputPath,
      bytes: rendered.bytes,
      at: new Date().toISOString(),
      stats: result.stats,
    };
    store.addReport(record);
    sendJson(res, 200, {
      ok: true,
      report: record,
      path: outputPath,
      stats: result.stats,
      issues: result.issues,
    });
  };

  const browseHandler = async (req, res) => {
    const url = new URL(req.url ?? '/', 'http://local');
    let target = (url.searchParams.get('path') || '').trim();
    if (process.platform === 'win32' && !target) {
      sendJson(res, 200, { ok: true, path: '', parent: '', entries: windowsRoots(), drives: true });
      return;
    }
    if (!target) target = defaultOutputDir();
    target = resolve(target);
    let info;
    try {
      info = statSync(target);
    } catch {
      const parent = parsePath(target).dir;
      sendJson(res, 200, {
        ok: true,
        path: parent,
        parent: parsePath(parent).dir === parent ? '' : parsePath(parent).dir,
        entries: existsSync(parent) ? listSubdirectories(parent) : [],
        warning: `目录不存在：${target}`,
      });
      return;
    }
    if (!info.isDirectory()) {
      sendError(res, 400, '路径不是目录');
      return;
    }
    let entries = [];
    try {
      entries = listSubdirectories(target);
    } catch (error) {
      sendJson(res, 200, { ok: false, path: target, entries: [], error: `无法读取目录：${error.message}` });
      return;
    }
    const parentDir = parsePath(target).dir;
    const writable = isWritable(target);
    sendJson(res, 200, {
      ok: true,
      path: target,
      parent: parentDir === target ? '' : parentDir,
      entries,
      writable: writable.writable,
      writableError: writable.error || '',
    });
  };

  const openHandler = async (req, res) => {
    const body = await readJsonBody(req);
    const target = String(body.path || '').trim();
    if (!target) {
      sendError(res, 400, '没有指定路径');
      return;
    }
    const dir = resolve(target);
    try {
      if (!statSync(dir).isDirectory()) {
        sendError(res, 400, '目标不是目录');
        return;
      }
    } catch {
      sendError(res, 400, '目录不存在');
      return;
    }
    try {
      execFile('explorer.exe', [dir], { windowsHide: false }, () => {});
      sendJson(res, 200, { ok: true, path: dir });
    } catch (error) {
      sendError(res, 500, `打开失败：${error.message}`);
    }
  };

  return [
    { path: `${BASE}/state`, handler: stateHandler },
    { path: `${BASE}/config`, handler: configHandler },
    { path: `${BASE}/groups`, handler: groupsHandler },
    { path: `${BASE}/detect`, handler: detectHandler },
    { path: `${BASE}/collect`, handler: collectHandler },
    { path: `${BASE}/import`, handler: importHandler },
    { path: `${BASE}/messages`, handler: messagesHandler },
    { path: `${BASE}/preview`, handler: previewHandler },
    { path: `${BASE}/generate`, handler: generateHandler },
    { path: `${BASE}/browse`, handler: browseHandler },
    { path: `${BASE}/open`, handler: openHandler },
  ];
}

/** Reads that must answer without a request body. Everything else is POST-only. */
const GET_ROUTES = new Set([`${BASE}/state`, `${BASE}/browse`, `${BASE}/detect`]);

export function apply(ctx, config = {}) {
  const store = new Store(config.rootDir);
  void messageKey;
  ctx.inject(['webServer'], (scope) => {
    const server = scope.webServer;
    for (const route of buildRoutes(ctx, store)) {
      ctx.effect(
        () =>
          server.register({
            kind: 'exact',
            path: route.path,
            auth: 'required',
            handler: async (req, res, peer) => {
              const rejection = rejectionFor(ctx, req, peer);
              if (rejection !== undefined) {
                sendJson(res, rejection, {
                  ok: false,
                  error: rejection === 503 ? 'authentication unavailable' : rejection === 401 ? 'unauthorized' : 'forbidden',
                });
                return;
              }
              if (req.method !== 'POST' && req.method !== 'GET') {
                res.writeHead(405, { allow: 'GET, POST', 'cache-control': 'no-store' });
                res.end();
                return;
              }
              if (GET_ROUTES.has(route.path) === false && req.method !== 'POST') {
                res.writeHead(405, { allow: 'POST', 'cache-control': 'no-store' });
                res.end();
                return;
              }
              try {
                await route.handler(req, res);
              } catch (error) {
                if (!res.headersSent) sendJson(res, 500, { ok: false, error: String(error?.message || error) });
                else res.end();
              }
            },
          }),
        `${PLUGIN_NAME}: ${route.path}`,
      );
    }
  });
}
