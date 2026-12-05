import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';

export const PLUGIN_NAME = 'dsh-daily-report';

const DEFAULT_FIELDS = {
  substation_status: '正常。',
  substation_tracking: '无。',
  dc_status: '正常。',
  dc_tracking: '无。',
  transmission_status: '正常。',
  transmission_tracking: '无。',
  distribution_status: '正常。',
  distribution_tracking: '无。',
  hydro_status: '正常。',
  hydro_tracking: '无。',
  weather_text: '晴，气温适宜，无影响作业的恶劣天气。',
  activity_text_yesterday: '无。',
  activity_text_today: '无。',
};

export function defaultConfig() {
  return {
    version: 1,
    department: '设备管理部',
    reportDate: '',
    templatePath: '',
    outputDir: '',
    fileNamePattern: '生产管控日报-{date}.docx',
    groups: [],
    fieldDefaults: { ...DEFAULT_FIELDS },
    wechat: { windowTitle: '微信', timeoutMs: 15000 },
    lastCollectedAt: '',
  };
}

function safeHome() {
  try {
    return homedir();
  } catch {
    return process.env.USERPROFILE || process.cwd();
  }
}

export function defaultRootDir() {
  return join(safeHome(), '.dsh', PLUGIN_NAME);
}

export function defaultOutputDir() {
  const docs = process.env.USERPROFILE ? join(process.env.USERPROFILE, 'Documents') : safeHome();
  return join(docs, 'DSH日报');
}

function atomicWrite(file, text) {
  const tmp = `${file}.tmp-${process.pid}-${Date.now()}`;
  writeFileSync(tmp, text, 'utf8');
  renameSync(tmp, file);
}

export function messageKey(record) {
  const h = createHash('sha1');
  h.update(String(record.groupId || ''));
  h.update('\u0000');
  h.update(String(record.sender || ''));
  h.update('\u0000');
  h.update(String(record.ts || ''));
  h.update('\u0000');
  h.update(String(record.text || '').trim());
  return h.digest('hex').slice(0, 20);
}

export class Store {
  constructor(rootDir) {
    this.root = rootDir || defaultRootDir();
    this.configPath = join(this.root, 'config.json');
    this.messagesPath = join(this.root, 'messages.jsonl');
    this.reportsPath = join(this.root, 'reports.json');
    mkdirSync(this.root, { recursive: true });
  }

  loadConfig() {
    const base = defaultConfig();
    if (!existsSync(this.configPath)) return base;
    try {
      const raw = JSON.parse(readFileSync(this.configPath, 'utf8'));
      const merged = {
        ...base,
        ...raw,
        fieldDefaults: { ...base.fieldDefaults, ...(raw.fieldDefaults || {}) },
        wechat: { ...base.wechat, ...(raw.wechat || {}) },
        groups: Array.isArray(raw.groups) ? raw.groups : [],
      };
      return merged;
    } catch {
      return base;
    }
  }

  saveConfig(patch) {
    const current = this.loadConfig();
    const next = {
      ...current,
      ...patch,
      fieldDefaults: { ...current.fieldDefaults, ...(patch?.fieldDefaults || {}) },
      wechat: { ...current.wechat, ...(patch?.wechat || {}) },
    };
    atomicWrite(this.configPath, `${JSON.stringify(next, null, 2)}\n`);
    return next;
  }

  readMessages() {
    if (!existsSync(this.messagesPath)) return [];
    const out = [];
    const text = readFileSync(this.messagesPath, 'utf8');
    for (const line of text.split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const rec = JSON.parse(trimmed);
        if (rec && typeof rec === 'object' && typeof rec.key === 'string') out.push(rec);
      } catch {
        // A torn line from a previous crash is skipped; the rest stays readable.
      }
    }
    return out;
  }

  appendMessages(records) {
    const existing = this.readMessages();
    const seen = new Set(existing.map((r) => r.key));
    const added = [];
    for (const records_ of [records]) {
      for (const rec of records_) {
        const key = rec.key || messageKey(rec);
        if (seen.has(key)) continue;
        seen.add(key);
        added.push({ ...rec, key });
      }
    }
    if (added.length > 0) {
      const text = added.map((r) => JSON.stringify(r)).join('\n');
      const prefix = existsSync(this.messagesPath) ? '\n' : '';
      writeFileSync(this.messagesPath, `${prefix}${text}\n`, { encoding: 'utf8', flag: 'a' });
    }
    return added;
  }

  removeMessages(keys) {
    const drop = new Set(keys);
    const remaining = this.readMessages().filter((r) => !drop.has(r.key));
    atomicWrite(this.messagesPath, remaining.map((r) => JSON.stringify(r)).join('\n') + (remaining.length ? '\n' : ''));
    return remaining.length;
  }

  readReports() {
    if (!existsSync(this.reportsPath)) return [];
    try {
      const raw = JSON.parse(readFileSync(this.reportsPath, 'utf8'));
      return Array.isArray(raw) ? raw : [];
    } catch {
      return [];
    }
  }

  addReport(record) {
    const list = this.readReports();
    list.unshift(record);
    atomicWrite(this.reportsPath, `${JSON.stringify(list.slice(0, 200), null, 2)}\n`);
    return record;
  }

  readDataFile(name) {
    const file = join(this.root, name);
    if (!existsSync(file)) return undefined;
    try {
      return JSON.parse(readFileSync(file, 'utf8'));
    } catch {
      return undefined;
    }
  }

  writeDataFile(name, value) {
    atomicWrite(join(this.root, name), `${JSON.stringify(value, null, 2)}\n`);
    return join(this.root, name);
  }
}
