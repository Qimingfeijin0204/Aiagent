/**
 * Message -> daily-report data.
 *
 * Every collected WeChat message is read line by line. Two shapes are
 * understood, so a group can stay as chatty or as disciplined as it likes:
 *
 *   1. Tagged lines:  #天气 晴，-12~-3℃        (label + space/：/:/= + value)
 *   2. Detail lines:  #明细 单位=哈尔滨 专业=变电 类型=例行检修 电压=220kV
 *                            地点=220kV 松北变 内容=主变例行检修
 *                            开始=2025-12-05 08:00 结束=2025-12-05 17:00
 *                            风险=Ⅲ级 人数=12
 *
 * Anything else is heuristically attached to the section it mentions and, when
 * nothing matches, reported back as "未归类" so the operator can retag it.
 */

const TAG_ALIASES = new Map(
  Object.entries({
    发文部门: 'issue_dept',
    部门: 'issue_dept',
    日期: 'date',
    日报日期: 'date',
    变电: 'substation_status',
    变电站: 'substation_status',
    变电跟踪: 'substation_tracking',
    变电异常: 'substation_tracking',
    直流: 'dc_status',
    直流跟踪: 'dc_tracking',
    输电: 'transmission_status',
    输电跟踪: 'transmission_tracking',
    配网: 'distribution_status',
    配网跟踪: 'distribution_tracking',
    水电: 'hydro_status',
    水电跟踪: 'hydro_tracking',
    作业综述: 'work_overview',
    作业概况: 'work_overview',
    工作概况: 'work_overview',
    概况: 'work_overview',
    生产作业: 'work_overview',
    'Ⅱ级': 'level2_work_text',
    二级风险: 'level2_work_text',
    倒闸: 'switching_work_text',
    倒闸操作: 'switching_work_text',
    基建: 'construction_overview',
    基建作业: 'construction_overview',
    天气: 'weather_text',
    保电昨日: 'activity_text_yesterday',
    前一日保电: 'activity_text_yesterday',
    保电: 'activity_text_today',
    保电当日: 'activity_text_today',
    明细: '__detail__',
    作业明细: '__detail__',
  }),
);

const DETAIL_ALIASES = new Map(
  Object.entries({
    单位: 'unit',
    主管单位: 'unit',
    专业: 'specialty',
    专业分类: 'specialty',
    类型: 'work_type',
    作业类型: 'work_type',
    电压: 'voltage',
    电压等级: 'voltage',
    地点: 'location',
    作业地点: 'location',
    内容: 'content',
    作业内容: 'content',
    开始: 'start_time',
    开工: 'start_time',
    开始时间: 'start_time',
    结束: 'end_time',
    竣工: 'end_time',
    结束时间: 'end_time',
    风险: 'risk_level',
    风险等级: 'risk_level',
    人数: 'personnel',
    人员: 'personnel',
    作业人数: 'personnel',
  }),
);

const SECTION_KEYWORDS = [
  [/变电|变电站|主变/, 'substation_status'],
  [/直流|换流站/, 'dc_status'],
  [/输电|线路/, 'transmission_status'],
  [/配网|配电|台区/, 'distribution_status'],
  [/水电|水电站/, 'hydro_status'],
  [/天气|气温|降雪|降雨|大风|晴|多云|阴天|℃|风力/, 'weather_text'],
  [/保电|重大活动/, 'activity_text_today'],
  [/基建|在建工程/, 'construction_overview'],
  [/倒闸/, 'switching_work_text'],
];

/** 18 matrix columns: [work_type, high-voltage-or-low] mirror of template-spec §2. */
const MATRIX_COLUMNS = [
  { type: '配农网工程', high: true },
  { type: '配农网工程', high: false },
  { type: '技改项目', high: true },
  { type: '技改项目', high: false },
  { type: '大修项目', high: true },
  { type: '大修项目', high: false },
  { type: '例行检修', high: true },
  { type: '例行检修', high: false },
  { type: '消缺', high: true },
  { type: '消缺', high: false },
  { type: '业扩工程', high: true },
  { type: '业扩工程', high: false },
  { type: '迁改工程', high: true },
  { type: '迁改工程', high: false },
  { type: '带电作业', high: true },
  { type: '带电作业', high: false },
  { type: '发电检修改造', high: true },
  { type: '发电检修改造', high: false },
];

/** Work types split at 35kV (配农网/业扩) or 220kV (everything else). */
const SPLIT_35 = new Set(['配农网工程', '业扩工程']);

export const FIELD_LABELS = {
  issue_dept: '发文部门',
  date: '日期',
  substation_status: '变电运行情况',
  substation_tracking: '变电异常跟踪',
  dc_status: '直流运行情况',
  dc_tracking: '直流异常跟踪',
  transmission_status: '输电运行情况',
  transmission_tracking: '输电异常跟踪',
  distribution_status: '配网运行情况',
  distribution_tracking: '配网异常跟踪',
  hydro_status: '水电运行情况',
  hydro_tracking: '水电异常跟踪',
  work_overview: '生产作业综述',
  work_site_matrix: '作业统计矩阵',
  level2_work_text: 'Ⅱ级风险现场',
  switching_work_text: '倒闸操作现场',
  construction_overview: '基建作业现场',
  weather_text: '天气情况',
  activity_text_yesterday: '前一日保电',
  activity_text_today: '当日保电',
  detail_date: '附件日期',
  detail_items: '作业明细',
};

export const PROSE_FIELDS = [
  'substation_status',
  'substation_tracking',
  'dc_status',
  'dc_tracking',
  'transmission_status',
  'transmission_tracking',
  'distribution_status',
  'distribution_tracking',
  'hydro_status',
  'hydro_tracking',
  'work_overview',
  'level2_work_text',
  'switching_work_text',
  'construction_overview',
  'weather_text',
  'activity_text_yesterday',
  'activity_text_today',
];

function splitTag(line) {
  const m = /^#\s*([^\s：:=#]+)\s*(?:[:：=]\s*|\s+)?(.*)$/.exec(line);
  if (!m) return undefined;
  return { tag: m[1].trim(), value: (m[2] || '').trim() };
}

/** Accept `#变电`, `#变电_status`, `#变电状态` and friends for the same field. */
function resolveTag(tag) {
  const direct = TAG_ALIASES.get(tag);
  if (direct) return direct;
  const trimmed = tag.replace(/[_\-—.]?(status|tracking|状态|情况|跟踪)$/i, '').trim();
  return trimmed && trimmed !== tag ? TAG_ALIASES.get(trimmed) : undefined;
}

function voltageKv(voltage) {
  const text = String(voltage || '');
  const kv = /(\d+(?:\.\d+)?)\s*(?:kv|千伏)/i.exec(text);
  if (kv) return Number(kv[1]);
  const mv = /(\d+(?:\.\d+)?)\s*(?:mv|兆伏)/i.exec(text);
  if (mv) return Number(mv[1]) * 1000;
  const bare = /^(\d+(?:\.\d+)?)$/.exec(text.trim());
  if (bare) return Number(bare[1]);
  return undefined;
}

export function matrixColumnIndex(workType, voltage) {
  const type = String(workType || '').trim();
  const kv = voltageKv(voltage);
  const high = kv === undefined ? true : kv >= (SPLIT_35.has(type) ? 35 : 220);
  for (let i = 0; i < MATRIX_COLUMNS.length; i += 1) {
    const col = MATRIX_COLUMNS[i];
    if (type.includes(col.type) && col.high === high) return i;
  }
  // Unknown work type: fall back to the voltage split of 例行检修 so numbers
  // still land somewhere reasonable instead of disappearing.
  return high ? 6 : 7;
}

function parseDetail(value) {
  const trimmed = value.trim();
  if (trimmed.startsWith('{')) {
    try {
      const obj = JSON.parse(trimmed);
      if (obj && typeof obj === 'object') return normalizeDetail(obj);
    } catch {
      // fall through to key=value parsing
    }
  }
  const out = {};
  const keyRe = /(?:^|[\s,，;；、])([^\s=,，;；:：]{1,12})\s*[=:：]\s*/g;
  const marks = [];
  let m;
  while ((m = keyRe.exec(trimmed)) !== null) {
    const key = DETAIL_ALIASES.get(m[1].trim());
    if (key) marks.push({ key, start: m.index, valueStart: keyRe.lastIndex });
  }
  marks.forEach((mark, index) => {
    const end = index + 1 < marks.length ? marks[index + 1].start : trimmed.length;
    const raw = trimmed.slice(mark.valueStart, end).replace(/[\s,，;；、]+$/, '');
    if (raw) out[mark.key] = raw;
  });
  return normalizeDetail(out);
}

function normalizeDetail(raw) {
  const detail = {
    unit: String(raw.unit ?? '').trim(),
    specialty: String(raw.specialty ?? '').trim(),
    work_type: String(raw.work_type ?? '').trim(),
    voltage: String(raw.voltage ?? '').trim(),
    location: String(raw.location ?? '').trim(),
    content: String(raw.content ?? '').trim(),
    start_time: String(raw.start_time ?? '').trim(),
    end_time: String(raw.end_time ?? '').trim(),
    risk_level: String(raw.risk_level ?? '').trim(),
    personnel: Number.parseInt(String(raw.personnel ?? '0'), 10) || 0,
  };
  if (!detail.unit && !detail.content && !detail.location) return undefined;
  if (!detail.unit) detail.unit = '未知单位';
  if (!detail.specialty) detail.specialty = '变电';
  if (!detail.work_type) detail.work_type = '例行检修';
  if (!detail.location) detail.location = '—';
  if (!detail.content) detail.content = '—';
  if (!detail.risk_level) detail.risk_level = 'Ⅲ级';
  return detail;
}

function cnDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) return iso;
  return `${m[1]}年${Number(m[2])}月${Number(m[3])}日`;
}

function shortDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!m) return iso;
  return `${Number(m[2])}月${Number(m[3])}日`;
}

function timeOnly(value, iso) {
  const text = String(value || '').trim();
  if (!text) return '';
  const t = /(\d{1,2}):(\d{2})(?::(\d{2}))?/.exec(text);
  if (!t) return text;
  const hh = t[1].padStart(2, '0');
  return `${iso} ${hh}:${t[2]}:${t[3] || '00'}`;
}

function appendText(bucket, field, text) {
  const value = String(text || '').trim();
  if (!value) return;
  bucket[field] = bucket[field] ? `${bucket[field]}\n${value}` : value;
}

export function extract({ messages, config, date }) {
  const assigned = Object.create(null);
  const details = [];
  const unmatched = [];
  const usedFields = Object.create(null);

  for (const message of messages) {
    const sender = message.sender || message.groupName || '';
    const stamp = message.ts || '';
    const lines = String(message.text || '')
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    for (const line of lines) {
      const tagged = splitTag(line);
      if (tagged) {
        const field = resolveTag(tagged.tag);
        if (field === '__detail__') {
          const detail = parseDetail(tagged.value);
          if (detail) {
            details.push(detail);
            usedFields.detail_items = (usedFields.detail_items || 0) + 1;
          } else {
            unmatched.push({ text: line, sender, stamp, group: message.groupName });
          }
          continue;
        }
        if (field) {
          appendText(assigned, field, tagged.value);
          usedFields[field] = (usedFields[field] || 0) + 1;
          continue;
        }
      }
      let hit;
      for (const [re, field] of SECTION_KEYWORDS) {
        if (re.test(line)) {
          hit = field;
          break;
        }
      }
      if (hit) {
        appendText(assigned, hit, line.replace(/^#\s*/, ''));
        usedFields[hit] = (usedFields[hit] || 0) + 1;
      } else {
        unmatched.push({ text: line, sender, stamp, group: message.groupName });
      }
    }
  }

  const baseDate = /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : new Date().toISOString().slice(0, 10);
  const rawDate = String(assigned.date || '').trim();
  const statedIso = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(rawDate);
  const statedShort = /^(\d{1,2})月(\d{1,2})日$/.exec(rawDate);
  const data = {
    issue_dept: assigned.issue_dept || config.department || '设备管理部',
    date: statedIso ? cnDate(`${statedIso[1]}-${statedIso[2].padStart(2, '0')}-${statedIso[3].padStart(2, '0')}`) : rawDate || cnDate(baseDate),
    detail_date: statedIso
      ? shortDate(`${statedIso[1]}-${statedIso[2].padStart(2, '0')}-${statedIso[3].padStart(2, '0')}`)
      : statedShort
        ? rawDate
        : shortDate(baseDate),
  };
  for (const field of PROSE_FIELDS) {
    const provided = assigned[field];
    data[field] = provided !== undefined ? provided : config.fieldDefaults?.[field] ?? '无。';
  }

  // ---- matrix from detail rows ------------------------------------------
  const units = new Map();
  for (const detail of details) {
    const unit = detail.unit;
    if (!units.has(unit)) units.set(unit, new Array(18).fill(0));
    const idx = matrixColumnIndex(detail.work_type, detail.voltage);
    units.get(unit)[idx] += 1;
  }
  data.work_site_matrix = [...units.entries()].map(([unit, cells]) => ({ unit, cells }));

  // ---- auto work_overview when the group did not write one ---------------
  const overviewProvided = Boolean(assigned.work_overview);
  if (!overviewProvided && details.length > 0) {
    const personnel = details.reduce((sum, d) => sum + (d.personnel || 0), 0);
    const level2 = details.filter((d) => /Ⅱ|二/.test(d.risk_level));
    const level3 = details.filter((d) => /Ⅲ|三/.test(d.risk_level));
    const parts = [`${shortDate(baseDate)}，公司各级检修作业现场共${details.length}处、工作人员${personnel}名`];
    if (level2.length > 0) {
      parts.push(`其中Ⅱ级作业现场${level2.length}处、工作人员${level2.reduce((s, d) => s + (d.personnel || 0), 0)}名`);
    }
    if (level3.length > 0) {
      parts.push(`Ⅲ级作业现场${level3.length}处、工作人员${level3.reduce((s, d) => s + (d.personnel || 0), 0)}名`);
    }
    data.work_overview = `${parts.join('，')}。`;
  }

  // ---- auto Ⅱ级 / 倒闸 lists when only detail rows exist -----------------
  if (!assigned.level2_work_text) {
    const level2 = details.filter((d) => /Ⅱ|二/.test(d.risk_level));
    data.level2_work_text = level2.length
      ? level2.map((d) => `${d.unit} ${d.location}：${d.content}`).join('\n')
      : config.fieldDefaults?.level2_work_text ?? '无。';
  }
  if (!assigned.switching_work_text) {
    const switching = details.filter((d) => /倒闸/.test(d.work_type) || /倒闸/.test(d.content));
    data.switching_work_text = switching.length
      ? switching.map((d) => `${d.unit} ${d.location}：${d.content}`).join('\n')
      : config.fieldDefaults?.switching_work_text ?? '无。';
  }

  data.detail_items = details.map((detail, index) => ({
    no: index + 1,
    unit: detail.unit,
    specialty: detail.specialty,
    work_type: detail.work_type,
    voltage: detail.voltage || '—',
    location: detail.location,
    content: detail.content,
    start_time: timeOnly(detail.start_time, baseDate),
    end_time: timeOnly(detail.end_time, baseDate),
    risk_level: detail.risk_level,
    personnel: detail.personnel,
  }));

  const missing = PROSE_FIELDS.filter((field) => assigned[field] === undefined).filter(
    (field) => !data[field],
  );
  const groups = [...new Set(messages.map((m) => m.groupName).filter(Boolean))];

  return {
    data,
    usedFields,
    unmatched,
    missing,
    stats: {
      messages: messages.length,
      details: data.detail_items.length,
      units: data.work_site_matrix.length,
      groups,
    },
    issues: buildIssues({ details: data.detail_items.length, missing, unmatched: unmatched.length }),
  };
}

function buildIssues({ details, missing, unmatched }) {
  const issues = [];
  if (details === 0) {
    issues.push({ level: 'warn', text: '没有解析到任何作业明细：请在群里用「#明细 单位=… 类型=… 内容=…」的格式发送，或在下方手工补录。' });
  }
  if (unmatched > 0) {
    issues.push({ level: 'info', text: `有 ${unmatched} 行消息未能自动归类，可在「采集结果」里手工指定字段。` });
  }
  if (missing.length > 0) {
    issues.push({
      level: 'info',
      text: `以下栏目使用了默认值：${missing.map((f) => FIELD_LABELS[f] || f).join('、')}`,
    });
  }
  return issues;
}
