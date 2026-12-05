window.__ModuleLoader__.load({
  id: 'dsh-daily-report',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const { useState, useEffect, useCallback, useRef, useMemo } = React;

    const PANEL_ID = 'dsh-daily-report.panel';
    const BASE = '/plugins/dsh-daily-report';
    const STYLE_ID = 'dsh-daily-report-style';

    const STYLE = `
.dsh-daily-report-root, .dr-root {
  --dr-bg: var(--dsw-alias-bg-base, #f7f8fa);
  --dr-card: var(--dsw-alias-bg-layer, #ffffff);
  --dr-border: var(--dsw-alias-border-card, rgba(20, 24, 36, 0.10));
  --dr-text: var(--dsw-alias-label-primary, #1c2230);
  --dr-muted: var(--dsw-alias-label-secondary, #6b7385);
  --dr-brand: var(--dsw-alias-brand-primary, #3b6ef5);
  --dr-danger: #d9534f;
  --dr-success: #2f9e6a;
  --dr-warning: #c7891a;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--dr-bg);
  color: var(--dr-text);
  font-size: 14px;
  line-height: 1.55;
}
.dr-root *, .dr-root *::before, .dr-root *::after { box-sizing: border-box; }
.dr-head {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 16px;
  padding: 20px 24px 12px;
}
.dr-head-title { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: 0.2px; }
.dr-head-sub { margin: 4px 0 0; color: var(--dr-muted); font-size: 13px; }
.dr-head-status { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.dr-tabs {
  display: flex; gap: 4px; padding: 0 24px; border-bottom: 1px solid var(--dr-border);
  overflow-x: auto; scrollbar-width: none;
}
.dr-tabs::-webkit-scrollbar { display: none; }
.dr-tab {
  appearance: none; border: none; background: transparent; color: var(--dr-muted);
  padding: 9px 12px; font: inherit; font-size: 13.5px; cursor: pointer; border-radius: 8px 8px 0 0;
  border-bottom: 2px solid transparent; white-space: nowrap;
}
.dr-tab:hover { color: var(--dr-text); background: rgba(127, 140, 170, 0.08); }
.dr-tab.is-active { color: var(--dr-brand); border-bottom-color: var(--dr-brand); font-weight: 600; }
.dr-tab-count {
  display: inline-block; margin-left: 6px; padding: 0 6px; border-radius: 999px;
  background: rgba(127, 140, 170, 0.16); font-size: 11.5px; line-height: 18px; color: var(--dr-muted);
}
.dr-body { flex: 1; min-height: 0; overflow-y: auto; padding: 18px 24px 32px; }
.dr-stack { display: flex; flex-direction: column; gap: 16px; max-width: 1080px; }
.dr-card { background: var(--dr-card); border: 1px solid var(--dr-border); border-radius: 12px; overflow: hidden; }
.dr-card-head {
  display: flex; align-items: flex-start; justify-content: space-between; gap: 12px;
  padding: 14px 18px 0;
}
.dr-card-title { margin: 0; font-size: 15px; font-weight: 620; }
.dr-card-desc { margin: 4px 0 0; color: var(--dr-muted); font-size: 12.5px; }
.dr-card-extra { display: flex; gap: 8px; align-items: center; flex-shrink: 0; }
.dr-card-body { display: flex; flex-direction: column; gap: 12px; padding: 14px 18px 18px; }
.dr-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px 14px; }
.dr-field { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.dr-field.is-wide { grid-column: 1 / -1; }
.dr-field-label { font-size: 12.5px; font-weight: 600; color: var(--dr-muted); }
.dr-field-hint { font-size: 11.5px; color: var(--dr-muted); opacity: 0.85; word-break: break-all; }
.dr-input, .dr-textarea {
  width: 100%; font: inherit; font-size: 13.5px; color: var(--dr-text);
  background: var(--dsw-alias-input-bg, rgba(127, 140, 170, 0.06));
  border: 1px solid var(--dr-border); border-radius: 8px; padding: 7px 10px; outline: none;
}
.dr-input:focus, .dr-textarea:focus { border-color: var(--dr-brand); box-shadow: 0 0 0 3px rgba(59, 110, 245, 0.14); }
.dr-textarea { resize: vertical; min-height: 64px; line-height: 1.5; }
.dr-textarea-sm { min-height: 46px; }
.dr-btn {
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer;
  font: inherit; font-size: 13px; font-weight: 550; padding: 7px 13px; border-radius: 8px;
  border: 1px solid var(--dr-border); background: transparent; color: var(--dr-text);
  transition: background 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;
}
.dr-btn:hover:not(:disabled) { background: rgba(127, 140, 170, 0.10); }
.dr-btn:disabled { opacity: 0.55; cursor: default; }
.dr-btn-primary { background: var(--dr-brand); border-color: transparent; color: #fff; }
.dr-btn-primary:hover:not(:disabled) { background: var(--dr-brand); filter: brightness(1.06); }
.dr-btn-ghost { border-color: transparent; color: var(--dr-muted); }
.dr-btn-ghost:hover:not(:disabled) { color: var(--dr-danger); background: rgba(217, 83, 79, 0.08); }
.dr-actions-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.dr-inline { display: flex; gap: 8px; align-items: center; }
.dr-spinner {
  width: 12px; height: 12px; border-radius: 50%; display: inline-block;
  border: 2px solid currentColor; border-right-color: transparent; opacity: 0.8;
  animation: dr-spin 0.7s linear infinite;
}
@keyframes dr-spin { to { transform: rotate(360deg); } }
.dr-badge {
  display: inline-flex; align-items: center; padding: 1px 8px; border-radius: 999px;
  font-size: 11.5px; line-height: 18px; border: 1px solid transparent; white-space: nowrap;
}
.dr-badge-neutral { background: rgba(127, 140, 170, 0.14); color: var(--dr-muted); }
.dr-badge-info { background: rgba(59, 110, 245, 0.12); color: var(--dr-brand); }
.dr-badge-success { background: rgba(47, 158, 106, 0.14); color: var(--dr-success); }
.dr-badge-warning { background: rgba(199, 137, 26, 0.16); color: var(--dr-warning); }
.dr-banner { display: flex; gap: 10px; align-items: flex-start; justify-content: space-between;
  border-radius: 10px; padding: 10px 13px; font-size: 13px; }
.dr-banner-text { min-width: 0; word-break: break-word; }
.dr-banner-danger { background: rgba(217, 83, 79, 0.10); color: var(--dr-danger); }
.dr-banner-warning { background: rgba(199, 137, 26, 0.12); color: var(--dr-warning); }
.dr-banner-success { background: rgba(47, 158, 106, 0.10); color: var(--dr-success); }
.dr-banner-close { appearance: none; border: none; background: transparent; color: inherit; cursor: pointer; font-size: 16px; line-height: 1; padding: 0 2px; }
.dr-empty { margin: 0; color: var(--dr-muted); font-size: 13px; }
.dr-loading { display: flex; align-items: center; gap: 8px; padding: 40px 28px; color: var(--dr-muted); }
.dr-group-list, .dr-pick-list, .dr-msg-list, .dr-report-list, .dr-detail-list, .dr-unmatched, .dr-issues ul {
  list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px;
}
.dr-group { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border: 1px solid var(--dr-border); border-radius: 9px; }
.dr-group.is-off { opacity: 0.55; }
.dr-group-main { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.dr-group-name { font-size: 13.5px; font-weight: 560; word-break: break-word; }
.dr-group-meta { font-size: 11.5px; color: var(--dr-muted); }
.dr-check { width: 15px; height: 15px; accent-color: var(--dr-brand); cursor: pointer; flex-shrink: 0; }
.dr-pick-item { display: flex; align-items: center; gap: 9px; padding: 6px 8px; border-radius: 8px; }
.dr-pick-item:hover { background: rgba(127, 140, 170, 0.08); }
.dr-pick-name { flex: 1; min-width: 0; font-size: 13.5px; word-break: break-word; }
.dr-detect-list { display: flex; flex-direction: column; gap: 4px; max-height: 260px; overflow-y: auto; border: 1px solid var(--dr-border); border-radius: 9px; padding: 6px; }
.dr-detect-item { display: flex; align-items: center; gap: 9px; padding: 4px 6px; font-size: 13.5px; border-radius: 6px; }
.dr-detect-item:hover { background: rgba(127, 140, 170, 0.08); }
.dr-msg { border: 1px solid var(--dr-border); border-radius: 9px; padding: 8px 11px; background: rgba(127, 140, 170, 0.03); }
.dr-msg-head { display: flex; justify-content: space-between; gap: 10px; font-size: 11.5px; color: var(--dr-muted); }
.dr-msg-group { font-weight: 600; }
.dr-msg-sender { font-size: 12px; color: var(--dr-muted); margin-top: 2px; }
.dr-msg-text { font-size: 13px; white-space: pre-wrap; word-break: break-word; margin-top: 2px; }
.dr-report-item { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 11px; border-radius: 9px; border: 1px solid var(--dr-border); }
.dr-report-item.is-ok { background: rgba(47, 158, 106, 0.06); }
.dr-report-item.is-bad { background: rgba(217, 83, 79, 0.07); }
.dr-report-name { font-size: 13px; font-weight: 570; word-break: break-all; }
.dr-report-text { font-size: 12.5px; color: var(--dr-muted); }
.dr-history-main { display: flex; flex-direction: column; min-width: 0; }
.dr-history-meta { font-size: 11.5px; color: var(--dr-muted); }
.dr-issues { border: 1px solid rgba(199, 137, 26, 0.35); background: rgba(199, 137, 26, 0.07); border-radius: 10px; padding: 10px 13px; }
.dr-issues-title { margin: 0 0 6px; font-size: 12.5px; font-weight: 620; color: var(--dr-warning); }
.dr-issues li { font-size: 12.5px; color: var(--dr-text); padding-left: 14px; position: relative; }
.dr-issues li::before { content: '·'; position: absolute; left: 4px; color: var(--dr-warning); }
.dr-details { border: 1px solid var(--dr-border); border-radius: 10px; padding: 8px 12px; }
.dr-details summary { cursor: pointer; font-size: 12.5px; color: var(--dr-muted); }
.dr-unmatched { margin-top: 8px; max-height: 200px; overflow-y: auto; }
.dr-unmatched li { font-size: 12px; color: var(--dr-muted); word-break: break-word; }
.dr-table-wrap { overflow-x: auto; border: 1px solid var(--dr-border); border-radius: 10px; }
.dr-table { border-collapse: collapse; width: 100%; font-size: 12px; min-width: 720px; }
.dr-table th, .dr-table td { border-bottom: 1px solid var(--dr-border); border-right: 1px solid var(--dr-border); padding: 5px 7px; text-align: center; white-space: nowrap; }
.dr-table th { background: rgba(127, 140, 170, 0.10); font-weight: 620; }
.dr-table-unit { text-align: left !important; font-weight: 560; }
.dr-detail { border: 1px solid var(--dr-border); border-radius: 9px; padding: 8px 11px; }
.dr-detail-head { display: flex; align-items: center; gap: 8px; font-size: 13px; flex-wrap: wrap; }
.dr-detail-text { font-size: 13px; margin-top: 3px; word-break: break-word; }
.dr-detail-meta { font-size: 11.5px; color: var(--dr-muted); margin-top: 2px; }
.dr-result { border: 1px solid rgba(47, 158, 106, 0.35); background: rgba(47, 158, 106, 0.07); border-radius: 10px; padding: 10px 13px; display: flex; flex-direction: column; gap: 6px; }
.dr-result-title { font-size: 13px; font-weight: 620; color: var(--dr-success); }
.dr-result-path { font-size: 12.5px; word-break: break-all; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.dr-toast {
  position: sticky; bottom: 12px; margin: 0 24px 12px; padding: 9px 13px; border-radius: 10px;
  font-size: 13px; box-shadow: 0 6px 20px rgba(16, 22, 36, 0.14); border: 1px solid var(--dr-border);
  background: var(--dr-card); color: var(--dr-text); align-self: flex-start;
}
.dr-toast-success { border-color: rgba(47, 158, 106, 0.4); color: var(--dr-success); }
.dr-toast-danger { border-color: rgba(217, 83, 79, 0.4); color: var(--dr-danger); }
.dr-toast-warning { border-color: rgba(199, 137, 26, 0.4); color: var(--dr-warning); }
.dr-modal-backdrop {
  position: fixed; inset: 0; background: rgba(12, 16, 26, 0.42); display: flex;
  align-items: center; justify-content: center; z-index: 60; padding: 24px;
}
.dr-modal {
  width: min(620px, 100%); max-height: min(76vh, 720px); display: flex; flex-direction: column;
  background: var(--dr-card); border-radius: 14px; border: 1px solid var(--dr-border);
  box-shadow: 0 24px 60px rgba(10, 14, 24, 0.28); overflow: hidden; color: var(--dr-text);
}
.dr-modal-head { display: flex; align-items: center; justify-content: space-between; padding: 13px 16px; border-bottom: 1px solid var(--dr-border); }
.dr-modal-head h3 { margin: 0; font-size: 15px; }
.dr-icon-btn { appearance: none; border: none; background: transparent; font-size: 18px; line-height: 1; cursor: pointer; color: var(--dr-muted); padding: 2px 6px; border-radius: 6px; }
.dr-icon-btn:hover { background: rgba(127, 140, 170, 0.12); }
.dr-crumbs { display: flex; flex-wrap: wrap; gap: 4px; padding: 9px 14px; border-bottom: 1px solid var(--dr-border); font-size: 12px; }
.dr-crumb { appearance: none; border: none; background: rgba(127, 140, 170, 0.10); color: var(--dr-muted); cursor: pointer; padding: 2px 8px; border-radius: 6px; font: inherit; font-size: 12px; }
.dr-crumb:hover { color: var(--dr-text); }
.dr-entry-list { flex: 1; min-height: 180px; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 2px; }
.dr-entry { display: flex; align-items: center; gap: 9px; width: 100%; text-align: left; appearance: none; border: none; background: transparent; color: var(--dr-text); font: inherit; font-size: 13px; padding: 7px 9px; border-radius: 8px; cursor: pointer; }
.dr-entry:hover { background: rgba(127, 140, 170, 0.12); }
.dr-entry-icon { width: 16px; text-align: center; }
.dr-entry-name { word-break: break-all; }
.dr-entry-up { color: var(--dr-muted); }
.dr-modal-loading, .dr-modal-error { padding: 6px 16px; font-size: 12.5px; color: var(--dr-muted); display: flex; align-items: center; gap: 8px; }
.dr-modal-error { color: var(--dr-warning); }
.dr-modal-foot { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 11px 16px; border-top: 1px solid var(--dr-border); }
.dr-modal-path { font-size: 11.5px; color: var(--dr-muted); word-break: break-all; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.dr-modal-actions { display: flex; gap: 8px; flex-shrink: 0; }
@media (prefers-color-scheme: dark) {
  .dr-root { --dr-bg: var(--dsw-alias-bg-base, #171a21); --dr-card: var(--dsw-alias-bg-layer, #1e222b); --dr-border: var(--dsw-alias-border-card, rgba(255, 255, 255, 0.10)); --dr-text: var(--dsw-alias-label-primary, #e8ebf2); --dr-muted: var(--dsw-alias-label-secondary, #98a1b3); }
  .dr-input, .dr-textarea { background: rgba(255, 255, 255, 0.04); }
  .dr-toast { box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45); }
}
`;

    function ensureStyle() {
      if (typeof document === 'undefined') return () => {};
      const existing = document.getElementById(STYLE_ID);
      if (existing) return () => {};
      const node = document.createElement('style');
      node.id = STYLE_ID;
      node.textContent = STYLE;
      document.head.appendChild(node);
      return () => {
        if (node.parentNode) node.parentNode.removeChild(node);
      };
    }

    const TEXT = {
      nav: '日报助手',
      title: '生产管控日报',
      subtitle: '从微信群收集信息，按模板生成日报',
      tabSettings: '设置',
      tabGroups: '微信群',
      tabMessages: '消息',
      tabPreview: '预览',
      tabOutput: '生成',
    };

    const STATUS_KEYS = [
      ['substation_status', '变电'],
      ['dc_status', '直流'],
      ['transmission_status', '输电'],
      ['distribution_status', '配网'],
      ['hydro_status', '水电'],
    ];

    const TRACKING_KEYS = [
      ['substation_tracking', '变电'],
      ['dc_tracking', '直流'],
      ['transmission_tracking', '输电'],
      ['distribution_tracking', '配网'],
      ['hydro_tracking', '水电'],
    ];

    const MATRIX_COLUMNS = [
      '配农网≥35',
      '配农网10',
      '技改≥35',
      '技改10',
      '大修≥220',
      '大修≤110',
      '例行检修≥220',
      '例行检修≤110',
      '消缺≥220',
      '消缺≤110',
      '业扩≥35',
      '业扩10',
      '迁改≥220',
      '迁改≤110',
      '带电作业≥220',
      '带电作业≤110',
      '发电检修改造≥220',
      '发电检修改造≤110',
    ];

    const PROSE_FIELDS = [
      ['work_overview', '工作概况'],
      ['level2_work_text', '二级作业'],
      ['switching_work_text', '倒闸操作'],
      ['construction_overview', '基建施工'],
      ['weather_text', '天气'],
      ['activity_text_yesterday', '昨日活动'],
      ['activity_text_today', '今日活动'],
    ];

    async function api(path, body, options) {
      const init =
        body === undefined
          ? { method: 'GET', credentials: 'same-origin', headers: { accept: 'application/json' } }
          : {
              method: 'POST',
              credentials: 'same-origin',
              headers: { accept: 'application/json', 'content-type': 'application/json' },
              body: JSON.stringify(body),
            };
      let res;
      try {
        res = await fetch(BASE + path, init);
      } catch (error) {
        throw new Error(`无法连接插件后端：${error.message}`);
      }
      const raw = await res.text();
      let payload = {};
      if (raw) {
        try {
          payload = JSON.parse(raw);
        } catch {
          payload = {};
        }
      }
      if (!res.ok || (payload && payload.ok === false && !(options && options.allowFail))) {
        throw new Error((payload && payload.error) || `请求失败（HTTP ${res.status}）`);
      }
      return payload || {};
    }

    function cx(...values) {
      return values.filter(Boolean).join(' ');
    }

    function Spinner(props) {
      return h('span', { className: 'dr-spinner', 'aria-hidden': 'true' });
    }

    function Button(props) {
      const { variant = 'secondary', busy, disabled, children, ...rest } = props;
      return h(
        'button',
        {
          type: 'button',
          className: cx('dr-btn', `dr-btn-${variant}`, busy && 'is-busy'),
          disabled: Boolean(busy || disabled),
          ...rest,
        },
        busy ? h(Spinner, null) : null,
        h('span', null, children),
      );
    }

    function Field(props) {
      const { label, hint, children, wide } = props;
      return h(
        'label',
        { className: cx('dr-field', wide && 'is-wide') },
        h('span', { className: 'dr-field-label' }, label),
        children,
        hint ? h('span', { className: 'dr-field-hint' }, hint) : null,
      );
    }

    function Badge(props) {
      const { tone = 'neutral', children } = props;
      return h('span', { className: `dr-badge dr-badge-${tone}` }, children);
    }

    function Card(props) {
      const { title, description, extra, children } = props;
      return h(
        'section',
        { className: 'dr-card' },
        h(
          'header',
          { className: 'dr-card-head' },
          h(
            'div',
            { className: 'dr-card-titles' },
            h('h2', { className: 'dr-card-title' }, title),
            description ? h('p', { className: 'dr-card-desc' }, description) : null,
          ),
          extra ? h('div', { className: 'dr-card-extra' }, extra) : null,
        ),
        h('div', { className: 'dr-card-body' }, children),
      );
    }

    function Banner(props) {
      const { tone = 'danger', children, onClose } = props;
      return h(
        'div',
        { className: `dr-banner dr-banner-${tone}`, role: tone === 'danger' ? 'alert' : 'status' },
        h('div', { className: 'dr-banner-text' }, children),
        onClose ? h('button', { type: 'button', className: 'dr-banner-close', onClick: onClose, 'aria-label': '关闭' }, '×') : null,
      );
    }

    function Tabs(props) {
      const { value, onChange, items } = props;
      return h(
        'div',
        { className: 'dr-tabs', role: 'tablist' },
        items.map((item) =>
          h(
            'button',
            {
              key: item.id,
              type: 'button',
              role: 'tab',
              'aria-selected': value === item.id,
              className: cx('dr-tab', value === item.id && 'is-active'),
              onClick: () => onChange(item.id),
            },
            item.label,
            item.count !== undefined ? h('span', { className: 'dr-tab-count' }, String(item.count)) : null,
          ),
        ),
      );
    }

    function DirPicker(props) {
      const { initialPath, onCancel, onPick } = props;
      const [state, setState] = useState({ loading: true, path: '', parent: '', entries: [], error: '', drives: false });
      const load = useCallback(
        async (target) => {
          setState((prev) => ({ ...prev, loading: true, error: '' }));
          try {
            const url = `${BASE}/browse${target ? `?path=${encodeURIComponent(target)}` : ''}`;
            const res = await fetch(url, { credentials: 'same-origin', headers: { accept: 'application/json' } });
            const payload = await res.json();
            setState({
              loading: false,
              path: payload.path || '',
              parent: payload.parent || '',
              entries: Array.isArray(payload.entries) ? payload.entries : [],
              drives: Boolean(payload.drives),
              writable: payload.writable,
              error: payload.error || payload.warning || '',
            });
          } catch (error) {
            setState((prev) => ({ ...prev, loading: false, error: `读取目录失败：${error.message}` }));
          }
        },
        [],
      );
      useEffect(() => {
        void load(initialPath || '');
      }, [load, initialPath]);
      const path = state.path;
      const segments = path ? path.split(/[\\/]+/).filter(Boolean) : [];
      const crumbBase = path && /^[A-Za-z]:$/.test(segments[0]) ? `${segments[0]}\\` : path && path.startsWith('/') ? '/' : '';
      const crumbs = [];
      let acc = crumbBase;
      if (crumbBase === '/') {
        crumbs.push({ label: '/', value: '/' });
      }
      segments.forEach((segment, index) => {
        if (index === 0 && /^[A-Za-z]:$/.test(segment)) {
          acc = `${segment}\\`;
          crumbs.push({ label: `${segment}\\`, value: acc });
          return;
        }
        acc = acc.endsWith('\\') || acc.endsWith('/') ? `${acc}${segment}` : `${acc}\\${segment}`;
        crumbs.push({ label: segment, value: acc });
      });
      return h(
        'div',
        { className: 'dr-modal-backdrop', role: 'dialog', 'aria-modal': 'true', 'aria-label': '选择输出目录' },
        h(
          'div',
          { className: 'dr-modal' },
          h(
            'header',
            { className: 'dr-modal-head' },
            h('h3', null, '选择输出目录'),
            h('button', { type: 'button', className: 'dr-icon-btn', onClick: onCancel, 'aria-label': '关闭' }, '×'),
          ),
          h(
            'div',
            { className: 'dr-crumbs' },
            crumbs.map((crumb, index) =>
              h(
                'button',
                {
                  key: `${crumb.value}-${index}`,
                  type: 'button',
                  className: 'dr-crumb',
                  onClick: () => void load(crumb.value),
                  title: crumb.value,
                },
                crumb.label,
              ),
            ),
          ),
          state.loading ? h('div', { className: 'dr-modal-loading' }, h(Spinner, null), ' 读取中…') : null,
          state.error ? h('div', { className: 'dr-modal-error' }, state.error) : null,
          h(
            'div',
            { className: 'dr-entry-list' },
            state.parent
              ? h(
                  'button',
                  { type: 'button', className: 'dr-entry dr-entry-up', onClick: () => void load(state.parent) },
                  h('span', { className: 'dr-entry-icon' }, '↑'),
                  h('span', null, '上一级'),
                )
              : null,
            state.entries.length === 0 && !state.loading
              ? h('p', { className: 'dr-empty' }, '这个目录下没有子文件夹')
              : state.entries.map((entry) =>
                  h(
                    'button',
                    {
                      key: entry.path,
                      type: 'button',
                      className: 'dr-entry',
                      onClick: () => void load(entry.path),
                      title: entry.path,
                    },
                    h('span', { className: 'dr-entry-icon' }, '📁'),
                    h('span', { className: 'dr-entry-name' }, entry.name),
                  ),
                ),
          ),
          h(
            'footer',
            { className: 'dr-modal-foot' },
            h('span', { className: 'dr-modal-path', title: path }, path || '（未选择）'),
            h(
              'div',
              { className: 'dr-modal-actions' },
              h(Button, { onClick: onCancel }, '取消'),
              h(
                Button,
                {
                  variant: 'primary',
                  disabled: !path,
                  onClick: () => {
                    if (path) onPick(path);
                  },
                },
                '使用此目录',
              ),
            ),
          ),
        ),
      );
    }

    function SettingsPanel(props) {
      const { state, onSaved, notify } = props;
      const config = state.config || {};
      const [form, setForm] = useState({
        department: config.department || '',
        reportDate: config.reportDate || '',
        templatePath: config.templatePath || '',
        outputDir: config.outputDir || '',
        fileNamePattern: config.fileNamePattern || '',
        pythonPath: config.pythonPath || '',
      });
      const [busy, setBusy] = useState(false);
      const [picker, setPicker] = useState(false);

      useEffect(() => {
        setForm({
          department: config.department || '',
          reportDate: config.reportDate || '',
          templatePath: config.templatePath || '',
          outputDir: config.outputDir || '',
          fileNamePattern: config.fileNamePattern || '',
          pythonPath: config.pythonPath || '',
        });
      }, [config.department, config.reportDate, config.templatePath, config.outputDir, config.fileNamePattern, config.pythonPath]);

      const update = (key) => (event) => setForm((prev) => ({ ...prev, [key]: event.target.value }));

      const save = async (patch) => {
        setBusy(true);
        try {
          const payload = await api('/config', patch || form);
          onSaved(payload.config);
          notify('设置已保存', 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusy(false);
        }
      };

      const env = state.env || {};
      const template = env.template || {};
      const python = env.python || {};
      const output = env.output || {};

      return h(
        'div',
        { className: 'dr-stack' },
        h(
          Card,
          { title: '日报基本信息', description: '这些内容会写进日报的版头与日期位置。' },
          h(
            'div',
            { className: 'dr-grid' },
            h(Field, { label: '部门', hint: '留空则使用模板默认部门' }, h('input', { className: 'dr-input', value: form.department, onChange: update('department'), placeholder: '如：运检部' })),
            h(
              Field,
              { label: '日报日期', hint: '留空则用当天日期' },
              h('input', { className: 'dr-input', type: 'date', value: form.reportDate, onChange: update('reportDate') }),
            ),
            h(
              Field,
              { label: '模板文件（docx）', hint: template.exists ? '✓ 模板可用' : '⚠ 模板路径无效，需要填写完整路径', wide: true },
              h('input', { className: 'dr-input', value: form.templatePath, onChange: update('templatePath'), placeholder: template.path || 'C:\\...\\生产管控日报-模板.docx' }),
            ),
          ),
        ),
        h(
          Card,
          {
            title: '输出位置',
            description: '生成的日报会保存到下面这个文件夹，文件名可以自定义。',
            extra: h(Button, { onClick: () => setPicker(true) }, '浏览目录…'),
          },
          h(
            'div',
            { className: 'dr-grid' },
            h(
              Field,
              { label: '输出文件夹', hint: env.outputExists ? (output.writable ? '✓ 可写入' : `⚠ ${output.error || '不可写入'}`) : '目录会在首次生成时自动创建', wide: true },
              h('input', { className: 'dr-input', value: form.outputDir, onChange: update('outputDir'), placeholder: env.outputDir || 'D:\\报表' }),
            ),
            h(
              Field,
              { label: '文件名样式', hint: '可用占位符：{date} {label} {yyyy} {MM} {dd}' },
              h('input', { className: 'dr-input', value: form.fileNamePattern, onChange: update('fileNamePattern'), placeholder: '生产管控日报-{date}.docx' }),
            ),
            h(
              Field,
              { label: 'Python 解释器', hint: python.ok ? `✓ 已就绪：${python.path}` : `⚠ ${python.reason || '未找到可用的 Python'}` },
              h('input', { className: 'dr-input', value: form.pythonPath, onChange: update('pythonPath'), placeholder: '留空自动查找' }),
            ),
          ),
        ),
        h(
          'div',
          { className: 'dr-actions-row' },
          h(Button, { variant: 'primary', busy, onClick: () => void save() }, '保存设置'),
          h(Button, { onClick: () => void save({ outputDir: env.outputDir || '' }) }, '恢复默认输出目录'),
        ),
        picker
          ? h(DirPicker, {
              initialPath: form.outputDir || env.outputDir || '',
              onCancel: () => setPicker(false),
              onPick: (picked) => {
                setPicker(false);
                setForm((prev) => ({ ...prev, outputDir: picked }));
                void save({ outputDir: picked });
              },
            })
          : null,
      );
    }

    function GroupsPanel(props) {
      const { state, refresh, notify } = props;
      const groups = state.groups || [];
      const [detecting, setDetecting] = useState(false);
      const [detected, setDetected] = useState(null);
      const [manualName, setManualName] = useState('');
      const [chosen, setChosen] = useState({});
      const [busyId, setBusyId] = useState('');

      const detect = async () => {
        setDetecting(true);
        try {
          const payload = await api('/detect', {}, { allowFail: true });
          setDetected(payload);
          if (!payload.ok) notify(payload.error || '没有检测到可用的微信会话列表', 'warning');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setDetecting(false);
        }
      };

      const addSelected = async () => {
        const names = Object.keys(chosen).filter((name) => chosen[name]);
        if (names.length === 0) {
          notify('先勾选要收集的微信群', 'warning');
          return;
        }
        setBusyId('add');
        try {
          for (const groupName of names) {
            await api('/groups', { action: 'add', group: { name: groupName, source: 'wechat' } });
          }
          setChosen({});
          await refresh();
          notify(`已添加 ${names.length} 个微信群`, 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusyId('');
        }
      };

      const addManual = async () => {
        const name = manualName.trim();
        if (!name) return;
        setBusyId('manual');
        try {
          await api('/groups', { action: 'add', group: { name, source: 'manual' } });
          setManualName('');
          await refresh();
          notify('已添加手工群，可在「消息」页粘贴内容', 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusyId('');
        }
      };

      const toggle = async (group, enabled) => {
        setBusyId(group.id);
        try {
          await api('/groups', { action: 'toggle', id: group.id, enabled });
          await refresh();
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusyId('');
        }
      };

      const remove = async (group) => {
        setBusyId(group.id);
        try {
          await api('/groups', { action: 'remove', id: group.id, name: group.name });
          await refresh();
          notify(`已移除「${group.name}」及其已收集的消息`, 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusyId('');
        }
      };

      const notAdded = detected && detected.ok ? detected.groups.filter((g) => !g.added) : [];

      return h(
        'div',
        { className: 'dr-stack' },
        h(
          Card,
          {
            title: '已选择的微信群',
            description: '只有勾选的群会被采集。群消息由本机微信客户端读取，不会上传到别处。',
            extra: h(Badge, { tone: groups.length > 0 ? 'success' : 'neutral' }, `${groups.length} 个群`),
          },
          groups.length === 0
            ? h('p', { className: 'dr-empty' }, '还没有选择微信群。点击下面的「检测微信群」从本机微信读取群列表。')
            : h(
                'ul',
                { className: 'dr-group-list' },
                groups.map((group) =>
                  h(
                    'li',
                    { key: group.id, className: cx('dr-group', group.enabled === false && 'is-off') },
                    h('input', {
                      type: 'checkbox',
                      className: 'dr-check',
                      checked: group.enabled !== false,
                      disabled: busyId === group.id,
                      onChange: (event) => void toggle(group, event.target.checked),
                      'aria-label': `启用 ${group.name}`,
                    }),
                    h('div', { className: 'dr-group-main' }, h('span', { className: 'dr-group-name' }, group.name), h('span', { className: 'dr-group-meta' }, group.source === 'manual' ? '手工粘贴' : '微信采集')),
                    h(Button, { variant: 'ghost', busy: busyId === group.id, onClick: () => void remove(group) }, '移除'),
                  ),
                ),
              ),
        ),
        h(
          Card,
          {
            title: '从本机微信选择群',
            description: '检测会打开微信的会话列表并读取群名，全过程只在本机进行。',
            extra: h(Button, { variant: 'primary', busy: detecting, onClick: () => void detect() }, detected ? '重新检测' : '检测微信群'),
          },
          detected && detected.available === false
            ? h(Banner, { tone: 'warning' }, detected.error || '未检测到微信客户端，请先登录电脑版微信并打开会话列表。')
            : null,
          detected && detected.ok
            ? notAdded.length === 0
              ? h('p', { className: 'dr-empty' }, '微信里的群都已经添加过了。')
              : h(
                  'div',
                  { className: 'dr-detect-list' },
                  notAdded.map((item) =>
                    h(
                      'label',
                      { key: item.name, className: 'dr-detect-item' },
                      h('input', {
                        type: 'checkbox',
                        className: 'dr-check',
                        checked: Boolean(chosen[item.name]),
                        onChange: (event) => setChosen((prev) => ({ ...prev, [item.name]: event.target.checked })),
                      }),
                      h('span', null, item.name),
                    ),
                  ),
                  h(Button, { variant: 'primary', busy: busyId === 'add', onClick: () => void addSelected() }, '添加勾选的群'),
                )
            : null,
        ),
        h(
          Card,
          {
            title: '手工群 / 粘贴来源',
            description: '如果无法读取微信，或想手工整理，可以添加一个手工群，然后在「消息」页粘贴文字。',
          },
          h(
            'div',
            { className: 'dr-inline' },
            h('input', {
              className: 'dr-input',
              value: manualName,
              placeholder: '群名称，如：变电运维工作群',
              onChange: (event) => setManualName(event.target.value),
              onKeyDown: (event) => {
                if (event.key === 'Enter') void addManual();
              },
            }),
            h(Button, { busy: busyId === 'manual', onClick: () => void addManual() }, '添加'),
          ),
        ),
      );
    }

    function MessagesPanel(props) {
      const { state, refresh, notify } = props;
      const groups = state.groups || [];
      const [collecting, setCollecting] = useState(false);
      const [collectResult, setCollectResult] = useState(null);
      const [selected, setSelected] = useState({});
      const [list, setList] = useState([]);
      const [listBusy, setListBusy] = useState(false);
      const [importGroup, setImportGroup] = useState('');
      const [importText, setImportText] = useState('');
      const [importBusy, setImportBusy] = useState(false);

      const enabledGroups = useMemo(() => groups.filter((g) => g.enabled !== false), [groups]);

      useEffect(() => {
        setSelected((prev) => {
          const next = { ...prev };
          for (const group of enabledGroups) if (next[group.id] === undefined) next[group.id] = true;
          return next;
        });
      }, [enabledGroups]);

      const loadMessages = useCallback(async () => {
        setListBusy(true);
        try {
          const payload = await api('/messages', { limit: 200 });
          setList(Array.isArray(payload.messages) ? payload.messages : []);
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setListBusy(false);
        }
      }, [notify]);

      useEffect(() => {
        void loadMessages();
      }, [loadMessages, state.messages && state.messages.total]);

      const collect = async () => {
        const ids = enabledGroups.filter((g) => selected[g.id]).map((g) => g.id);
        if (ids.length === 0) {
          notify('先勾选至少一个要采集的群', 'warning');
          return;
        }
        setCollecting(true);
        setCollectResult(null);
        try {
          const payload = await api('/collect', { groupIds: ids, limit: 60 });
          setCollectResult(payload);
          await refresh();
          await loadMessages();
          notify(payload.added > 0 ? `新收集 ${payload.added} 条消息` : '没有新的消息', payload.added > 0 ? 'success' : 'warning');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setCollecting(false);
        }
      };

      const doImport = async () => {
        if (!importText.trim()) {
          notify('粘贴的内容为空', 'warning');
          return;
        }
        setImportBusy(true);
        try {
          const payload = await api('/import', { groupId: importGroup || undefined, text: importText, sender: '手工导入' });
          setImportText('');
          await refresh();
          await loadMessages();
          notify(`已导入 ${payload.added} 条消息`, 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setImportBusy(false);
        }
      };

      const clearAll = async () => {
        setListBusy(true);
        try {
          const payload = await api('/messages', { action: 'clear' });
          await refresh();
          await loadMessages();
          notify(`已清空 ${payload.removed} 条消息`, 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setListBusy(false);
        }
      };

      return h(
        'div',
        { className: 'dr-stack' },
        h(
          Card,
          {
            title: '采集微信群消息',
            description: '读取所选微信群最近的消息，按「#标签」解析成日报字段。',
            extra: h(Badge, { tone: 'neutral' }, `已存 ${(state.messages && state.messages.total) || 0} 条`),
          },
          enabledGroups.length === 0
            ? h('p', { className: 'dr-empty' }, '先在「微信群」页添加并勾选群。')
            : h(
                'div',
                { className: 'dr-pick-list' },
                enabledGroups.map((group) =>
                  h(
                    'label',
                    { key: group.id, className: 'dr-pick-item' },
                    h('input', {
                      type: 'checkbox',
                      className: 'dr-check',
                      checked: Boolean(selected[group.id]),
                      onChange: (event) => setSelected((prev) => ({ ...prev, [group.id]: event.target.checked })),
                    }),
                    h('span', { className: 'dr-pick-name' }, group.name),
                    h(Badge, { tone: group.source === 'manual' ? 'neutral' : 'info' }, group.source === 'manual' ? '手工' : '微信'),
                  ),
                ),
              ),
          h(
            'div',
            { className: 'dr-actions-row' },
            h(Button, { variant: 'primary', busy: collecting, disabled: enabledGroups.length === 0, onClick: () => void collect() }, '采集所选群消息'),
            h(Button, { busy: listBusy, onClick: () => void loadMessages() }, '刷新消息列表'),
            h(Button, { variant: 'ghost', onClick: () => void clearAll() }, '清空全部消息'),
          ),
          collectResult
            ? h(
                'ul',
                { className: 'dr-report-list' },
                (collectResult.groups || []).map((item) =>
                  h(
                    'li',
                    { key: item.group, className: cx('dr-report-item', item.ok ? 'is-ok' : 'is-bad') },
                    h('span', { className: 'dr-report-name' }, item.group),
                    h('span', { className: 'dr-report-text' }, item.ok ? `新增 ${item.added} 条${item.note ? `（${item.note}）` : ''}` : item.error || '失败'),
                  ),
                ),
              )
            : null,
        ),
        h(
          Card,
          {
            title: '粘贴导入',
            description: '直接粘贴群消息文本；用单独一行「---」分隔多条。支持「#标签 值」或「#明细 单位=… 内容=…」。',
          },
          h(
            'div',
            { className: 'dr-grid' },
            h(
              Field,
              { label: '归属群' },
              h(
                'select',
                { className: 'dr-input', value: importGroup, onChange: (event) => setImportGroup(event.target.value) },
                h('option', { value: '' }, '（默认：手工导入）'),
                groups.map((group) => h('option', { key: group.id, value: group.id }, group.name)),
              ),
            ),
          ),
          h('textarea', {
            className: 'dr-textarea',
            rows: 6,
            value: importText,
            placeholder: '#输电_status 220kV 甲乙线巡视正常\n#明细 单位=变电运维室 专业=变电 类型=例行检修 电压=110kV 地点=××变电站 内容=主变例行试验 开始=09:00 结束=17:00 风险=三级 人数=6',
            onChange: (event) => setImportText(event.target.value),
          }),
          h(
            'div',
            { className: 'dr-actions-row' },
            h(Button, { variant: 'primary', busy: importBusy, onClick: () => void doImport() }, '导入粘贴内容'),
          ),
        ),
        h(
          Card,
          { title: '已收集的消息', description: '最新的 200 条。生成日报时只会用这里的内容。' },
          list.length === 0
            ? h('p', { className: 'dr-empty' }, '还没有消息。先采集或粘贴导入。')
            : h(
                'ul',
                { className: 'dr-msg-list' },
                list.map((message) =>
                  h(
                    'li',
                    { key: message.key, className: 'dr-msg' },
                    h('div', { className: 'dr-msg-head' }, h('span', { className: 'dr-msg-group' }, message.groupName || '未知群'), h('span', { className: 'dr-msg-ts' }, message.ts || '')),
                    h('div', { className: 'dr-msg-sender' }, message.sender || ''),
                    h('div', { className: 'dr-msg-text' }, message.text || ''),
                  ),
                ),
              ),
        ),
      );
    }

    function PreviewPanel(props) {
      const { state, refresh, notify } = props;
      const [scope, setScope] = useState('all');
      const [date, setDate] = useState(state.config?.reportDate || state.today || '');
      const [busy, setBusy] = useState(false);
      const [preview, setPreview] = useState(null);
      const [draft, setDraft] = useState(null);

      const run = async () => {
        setBusy(true);
        try {
          const payload = await api('/preview', { scope, date });
          setPreview(payload);
          setDraft(payload.data || {});
          if ((payload.issues || []).length > 0) {
            notify(`有 ${payload.issues.length} 个字段需要补充，已用占位内容或默认值填充`, 'warning');
          }
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusy(false);
        }
      };

      useEffect(() => {
        void run();
        // eslint-disable-next-line react-hooks/exhaustive-deps
      }, []);

      const updateField = (key) => (event) => setDraft((prev) => ({ ...(prev || {}), [key]: event.target.value }));

      const setStatusGroup = (key) => (event) => setDraft((prev) => ({ ...(prev || {}), [key]: event.target.value }));

      const fillEmptyWith = async (value) => {
        setBusy(true);
        try {
          const payload = await api('/preview', { scope, date });
          const next = { ...(payload.data || {}) };
          for (const item of payload.missing || []) {
            if (next[item] === undefined || next[item] === '' || next[item] === null) next[item] = value;
          }
          setDraft(next);
          setPreview(payload);
          notify('已用默认值补齐缺失字段', 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusy(false);
        }
      };

      const matrix = (draft && draft.work_site_matrix) || [];
      const details = (draft && draft.detail_items) || [];
      const issues = (preview && preview.issues) || [];
      const unmatched = (preview && preview.unmatched) || [];

      return h(
        'div',
        { className: 'dr-stack' },
        h(
          Card,
          {
            title: '解析预览',
            description: '下面是解析出的日报内容，可以直接修改，然后去「生成」页输出 docx。',
            extra: h(Button, { variant: 'primary', busy, onClick: () => void run() }, '重新解析'),
          },
          h(
            'div',
            { className: 'dr-grid' },
            h(
              Field,
              { label: '统计范围', hint: scope === 'today' ? '只统计所选日期的消息' : '使用全部已收集消息' },
              h(
                'select',
                { className: 'dr-input', value: scope, onChange: (event) => setScope(event.target.value) },
                h('option', { value: 'all' }, '全部消息'),
                h('option', { value: 'today' }, '仅当天消息'),
              ),
            ),
            h(Field, { label: '日报日期' }, h('input', { className: 'dr-input', type: 'date', value: date, onChange: (event) => setDate(event.target.value) })),
          ),
          h(
            'div',
            { className: 'dr-actions-row' },
            h(Button, { busy, onClick: () => void fillEmptyWith('无。') }, '用「无。」补齐空字段'),
          ),
          issues.length > 0
            ? h(
                'div',
                { className: 'dr-issues' },
                h('p', { className: 'dr-issues-title' }, `需要关注（${issues.length}）`),
                h('ul', null, issues.map((issue, index) => h('li', { key: index }, issue))),
              )
            : h(Banner, { tone: 'success' }, '所有字段都有内容了，可以直接生成。'),
          unmatched.length > 0
            ? h(
                'details',
                { className: 'dr-details' },
                h('summary', null, `未识别的消息（${preview.unmatched.length} 条，已忽略）`),
                h('ul', { className: 'dr-unmatched' }, unmatched.map((item, index) => h('li', { key: index }, item))),
              )
            : null,
        ),
        h(
          Card,
          { title: '单位状态', description: '各专业运行/检修状态与跟踪情况。' },
          h(
            'div',
            { className: 'dr-grid' },
            STATUS_KEYS.map(([key, label]) =>
              h(
                Field,
                { key },
                `${label}状态`,
                h('textarea', { className: 'dr-textarea dr-textarea-sm', rows: 2, value: draft?.[key] ?? '', onChange: updateField(key) }),
              ),
            ),
            TRACKING_KEYS.map(([key, label]) =>
              h(
                Field,
                { key },
                `${label}跟踪`,
                h('textarea', { className: 'dr-textarea dr-textarea-sm', rows: 2, value: draft?.[key] ?? '', onChange: updateField(key) }),
              ),
            ),
          ),
        ),
        h(
          Card,
          { title: '作业与活动', description: '工作概况、二级作业、倒闸操作等文字段落。' },
          PROSE_FIELDS.map(([key, label]) =>
            h(Field, { key, wide: true }, label, h('textarea', { className: 'dr-textarea', rows: 3, value: draft?.[key] ?? '', onChange: updateField(key) })),
          ),
        ),
        h(
          Card,
          { title: '作业地点矩阵', description: '由「#明细」自动汇总；表格内容来自明细，不能在预览里直接改。' },
          matrix.length === 0
            ? h('p', { className: 'dr-empty' }, '没有明细数据，矩阵会写成空表。')
            : h(
                'div',
                { className: 'dr-table-wrap' },
                h(
                  'table',
                  { className: 'dr-table' },
                  h('thead', null, h('tr', null, h('th', null, '单位'), MATRIX_COLUMNS.map((column) => h('th', { key: column }, column)))),
                  h(
                    'tbody',
                    null,
                    matrix.map((row, index) =>
                      h(
                        'tr',
                        { key: `${row.unit}-${index}` },
                        h('td', { className: 'dr-table-unit' }, row.unit),
                        MATRIX_COLUMNS.map((column, columnIndex) => h('td', { key: column }, String((row.cells && row.cells[columnIndex]) ?? ''))),
                      ),
                    ),
                  ),
                ),
              ),
        ),
        h(
          Card,
          { title: '作业明细', description: '每条形如：单位 / 专业 / 类型 / 电压 / 地点 / 内容 / 时间 / 风险 / 人数。' },
          details.length === 0
            ? h('p', { className: 'dr-empty' }, '没有明细。用「#明细 …」消息或手工补充。')
            : h(
                'ul',
                { className: 'dr-detail-list' },
                details.map((item, index) =>
                  h(
                    'li',
                    { key: index, className: 'dr-detail' },
                    h('div', { className: 'dr-detail-head' }, h('strong', null, item.unit || '未指定单位'), h(Badge, { tone: 'info' }, item.specialty || '未分类'), h(Badge, { tone: 'neutral' }, item.risk_level || '未定级')),
                    h('div', { className: 'dr-detail-text' }, item.content || ''),
                    h('div', { className: 'dr-detail-meta' }, [item.work_type, item.voltage, item.location, `${item.start_time || ''} - ${item.end_time || ''}`, item.personnel ? `${item.personnel}人` : ''].filter(Boolean).join(' · ')),
                  ),
                ),
              ),
        ),
      );
    }

    function OutputPanel(props) {
      const { state, refresh, notify, onDone } = props;
      const [date, setDate] = useState(state.config?.reportDate || state.today || '');
      const [outputDir, setOutputDir] = useState(state.config?.outputDir || '');
      const [busy, setBusy] = useState(false);
      const [result, setResult] = useState(null);
      const [picker, setPicker] = useState(false);
      const [opening, setOpening] = useState(false);

      useEffect(() => {
        setOutputDir(state.config?.outputDir || '');
      }, [state.config && state.config.outputDir]);

      const generate = async () => {
        setBusy(true);
        try {
          const payload = await api('/generate', { scope: 'all', date, outputDir });
          setResult(payload);
          await refresh();
          onDone && onDone(payload.report);
          notify('日报已生成', 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setBusy(false);
        }
      };

      const openDir = async (path) => {
        setOpening(true);
        try {
          await api('/open', { path });
          notify('已在文件管理器中打开', 'success');
        } catch (error) {
          notify(error.message, 'danger');
        } finally {
          setOpening(false);
        }
      };

      const reports = state.reports || [];

      return h(
        'div',
        { className: 'dr-stack' },
        h(
          Card,
          {
            title: '生成日报',
            description: '按已保存的模板渲染 Word 文档，并保存到你指定的输出文件夹。',
            extra: h(Button, { onClick: () => setPicker(true) }, '选择输出目录…'),
          },
          h(
            'div',
            { className: 'dr-grid' },
            h(Field, { label: '日报日期' }, h('input', { className: 'dr-input', type: 'date', value: date, onChange: (event) => setDate(event.target.value) })),
            h(
              Field,
              { label: '输出文件夹', hint: state.env.outputExists ? (state.env.output.writable ? '✓ 可写入' : `⚠ ${state.env.output.error || '不可写入'}`) : '首次生成时创建', wide: true },
              h('input', { className: 'dr-input', value: outputDir, onChange: (event) => setOutputDir(event.target.value), placeholder: state.env.outputDir }),
            ),
          ),
          h(
            'div',
            { className: 'dr-actions-row' },
            h(Button, { variant: 'primary', busy, onClick: () => void generate() }, '生成 Word 日报'),
            h(Button, { busy: opening, onClick: () => void openDir(outputDir || state.env.outputDir) }, '打开输出目录'),
          ),
          result && result.report
            ? h(
                'div',
                { className: 'dr-result' },
                h('div', { className: 'dr-result-title' }, '✓ 已生成'),
                h('div', { className: 'dr-result-path' }, result.report.path),
                h(
                  'div',
                  { className: 'dr-actions-row' },
                  h(Button, { onClick: () => void openDir(result.report.path.replace(/[\\/][^\\/]+$/, '')) }, '打开所在文件夹'),
                ),
              )
            : null,
        ),
        h(
          Card,
          { title: '生成历史', description: '最近生成的日报文件。' },
          reports.length === 0
            ? h('p', { className: 'dr-empty' }, '还没有生成过日报。')
            : h(
                'ul',
                { className: 'dr-report-list' },
                reports.map((report) =>
                  h(
                    'li',
                    { key: `${report.path}-${report.at}`, className: 'dr-report-item is-ok' },
                    h('div', { className: 'dr-history-main' },
                      h('span', { className: 'dr-report-name' }, report.fileName),
                      h('span', { className: 'dr-history-meta' }, `${report.date} · ${new Date(report.at).toLocaleString()} · ${Math.max(1, Math.round((report.bytes || 0) / 1024))} KB`),
                    ),
                    h(Button, { variant: 'ghost', busy: opening, onClick: () => void openDir(report.path.replace(/[\\/][^\\/]+$/, '')) }, '打开'),
                  ),
                ),
              ),
        ),
        picker
          ? h(DirPicker, {
              initialPath: outputDir || state.env.outputDir || '',
              onCancel: () => setPicker(false),
              onPick: (picked) => {
                setPicker(false);
                setOutputDir(picked);
                void api('/config', { outputDir: picked }).then(() => refresh());
              },
            })
          : null,
      );
    }

    function Panel() {
      const [state, setState] = useState(null);
      const [error, setError] = useState('');
      const [loading, setLoading] = useState(true);
      const [tab, setTab] = useState('groups');
      const [toast, setToast] = useState(null);
      const toastTimer = useRef(null);

      const notify = useCallback((message, tone) => {
        setToast({ message, tone: tone || 'info', at: Date.now() });
        if (toastTimer.current) clearTimeout(toastTimer.current);
        toastTimer.current = setTimeout(() => setToast(null), 4200);
      }, []);

      const refresh = useCallback(async () => {
        try {
          const payload = await api('/state');
          setState(payload);
          setError('');
          setLoading(false);
          return payload;
        } catch (err) {
          setError(err.message);
          setLoading(false);
          return null;
        }
      }, []);

      useEffect(() => {
        void refresh();
      }, [refresh]);

      useEffect(() => () => toastTimer.current && clearTimeout(toastTimer.current), []);

      const totalMessages = (state && state.messages && state.messages.total) || 0;
      const groupsCount = (state && state.groups && state.groups.length) || 0;

      if (loading) {
        return h('div', { className: 'dr-root' }, h('div', { className: 'dr-loading' }, h(Spinner, null), h('span', null, '正在读取日报助手数据…')));
      }

      return h(
        'div',
        { className: 'dr-root' },
        h(
          'header',
          { className: 'dr-head' },
          h(
            'div',
            { className: 'dr-head-titles' },
            h('h1', { className: 'dr-head-title' }, TEXT.title),
            h('p', { className: 'dr-head-sub' }, TEXT.subtitle),
          ),
          h(
            'div',
            { className: 'dr-head-status' },
            h(Badge, { tone: groupsCount > 0 ? 'success' : 'neutral' }, `群 ${groupsCount}`),
            h(Badge, { tone: totalMessages > 0 ? 'info' : 'neutral' }, `消息 ${totalMessages}`),
            h(Button, { variant: 'ghost', onClick: () => void refresh() }, '刷新'),
          ),
        ),
        error ? h(Banner, { tone: 'danger' }, `读取失败：${error}`, () => void refresh()) : null,
        h(Tabs, {
          value: tab,
          onChange: setTab,
          items: [
            { id: 'groups', label: TEXT.tabGroups, count: groupsCount },
            { id: 'messages', label: TEXT.tabMessages, count: totalMessages },
            { id: 'preview', label: TEXT.tabPreview },
            { id: 'output', label: TEXT.tabOutput },
            { id: 'settings', label: TEXT.tabSettings },
          ],
        }),
        h(
          'div',
          { className: 'dr-body' },
          state
            ? tab === 'settings'
              ? h(SettingsPanel, { state, refresh, notify })
              : tab === 'groups'
                ? h(GroupsPanel, { state, refresh, notify })
                : tab === 'messages'
                  ? h(MessagesPanel, { state, refresh, notify })
                  : tab === 'preview'
                    ? h(PreviewPanel, { state, refresh, notify })
                    : h(OutputPanel, { state, refresh, notify })
            : h('p', { className: 'dr-empty' }, '数据未就绪'),
        ),
        toast
          ? h('div', { className: `dr-toast dr-toast-${toast.tone}`, role: 'status' }, toast.message)
          : null,
      );
    }

    function NavIcon() {
      return h(
        'svg',
        { viewBox: '0 0 24 24', width: 20, height: 20, fill: 'none', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': 'true' },
        h('path', { d: 'M7 3.75h7.5L19.5 8.5V19a1.25 1.25 0 0 1-1.25 1.25H7A1.25 1.25 0 0 1 5.75 19V5A1.25 1.25 0 0 1 7 3.75Z' }),
        h('path', { d: 'M14.25 4v4.5H19' }),
        h('path', { d: 'M8.75 12.5h5.5M8.75 16h3.5' }),
        h('circle', { cx: 17.25, cy: 8.5, r: 2.25, fill: 'currentColor', stroke: 'none' }),
      );
    }

    function mount(ctx) {
      return ctx.slots.inject('main', () => {
        const disposePanel = ctx.slots.register(
          {
            name: 'main',
            key: PANEL_ID,
            inject: () => ({}),
          },
          Panel,
        );
        // Nested registration mirrors the host contract: the sidebar entry must
        // live inside the main slot's injection scope, and its id is the main
        // panel key the sidebar selects on click.
        const disposeEntry = ctx.slots.inject('sidebar.panellist', () => {
          const disposeNav = ctx.slots.register(
            {
              name: 'sidebar.panellist',
              id: PANEL_ID,
              order: 24,
              label: () => TEXT.nav,
            },
            NavIcon,
          );
          return disposeNav;
        });
        return [disposePanel, disposeEntry];
      });
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.effect(() => ensureStyle(), 'dsh-daily-report: styles');
        ctx.effect(() => {
          const disposers = mount(ctx);
          const list = Array.isArray(disposers) ? disposers.flat(2) : [disposers];
          return () => {
            for (const dispose of list) {
              if (typeof dispose === 'function') {
                try {
                  dispose();
                } catch {
                  // keep disposing the rest
                }
              }
            }
          };
        }, 'dsh-daily-report: sidebar and panel');
      },
    };
  },
});
