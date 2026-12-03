/**
 * 微信日报 —— Client（Web UI）半边。
 *
 * 在左侧栏注册一个「微信日报」入口（sidebar.panellist），
 * 并在主区域渲染同一套面板（main / key=wechat-daily-report）：
 *   - 环境自检（Python / 依赖 / 微信 / 引擎模板 / 日报模板）；
 *   - 群列表刷新、筛选、多选；
 *   - 报告日期、日报模板（可上传 .doc / .docx）、输出目录、参考日报来源；
 *   - 生成日报 / 仅采集消息 / 保存为默认配置；
 *   - 结果路径、消息条数、使用模型、警告与错误展示。
 *
 * 所有操作都通过 Host 的 POST /wechat-daily-report/api/* 调用同一实现，
 * 因此面板操作与 Agent 工具（wechat_report_*）走的是同一条代码路径。
 */
window.__ModuleLoader__.load({
  id: 'dsh-wechat-daily-report',
  factory(require) {
    const React = require('react')
    const h = React.createElement
    const { useCallback, useEffect, useMemo, useRef, useState } = React

    const PANEL_ID = 'wechat-daily-report'
    const API_BASE = '/wechat-daily-report/api/'
    const TITLE = '微信日报'

    const T = {
      text: 'var(--dsw-alias-label-primary, #1f2328)',
      secondary: 'var(--dsw-alias-label-secondary, #57606a)',
      tertiary: 'var(--dsw-alias-state-idle-primary, #6e7781)',
      border: 'var(--dsw-alias-border-l1, rgba(127,127,127,0.24))',
      borderStrong: 'var(--dsw-alias-border-l2, rgba(127,127,127,0.42))',
      layer: 'var(--dsw-alias-bg-layer-1, rgba(127,127,127,0.05))',
      layer2: 'var(--dsw-alias-bg-layer-2, rgba(127,127,127,0.08))',
      base: 'var(--dsw-alias-bg-base, transparent)',
      accent: 'var(--dsw-alias-brand-primary, #1f6feb)',
      accentSoft: 'color-mix(in srgb, var(--dsw-alias-brand-primary, #1f6feb) 14%, transparent)',
      accentInk: '#ffffff',
      danger: 'var(--dsw-alias-state-error-primary, #cf222e)',
      success: 'var(--dsw-alias-state-success-primary, #1a7f37)',
      warn: 'var(--dsw-alias-state-warn-primary, #9a6700)',
      font: 'inherit',
      mono: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    }

    /** 调用 Host 面板接口；失败统一抛 Error（带后端 message）。 */
    async function callApi(method, payload) {
      const url = new URL(API_BASE + method, document.baseURI).href
      let response
      try {
        response = await fetch(url, {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify(payload ?? {}),
        })
      } catch (error) {
        throw new Error(`无法连接 Harness 宿主接口（${url}）：${error instanceof Error ? error.message : String(error)}`)
      }
      const text = await response.text()
      let body
      try {
        body = JSON.parse(text)
      } catch {
        throw new Error(`宿主接口返回了非 JSON 响应（HTTP ${response.status}）：${text.slice(0, 300)}`)
      }
      if (!response.ok || body?.ok === false) {
        throw new Error(body?.error?.message ?? `请求失败（HTTP ${response.status}）`)
      }
      return body.value
    }

    function todayString() {
      const now = new Date()
      const pad = (value) => String(value).padStart(2, '0')
      return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
    }

    function joinPath(directory, name) {
      if (directory.endsWith('\\') || directory.endsWith('/')) return `${directory}${name}`
      return `${directory}${directory.includes('\\') ? '\\' : '/'}${name}`
    }

    function toBase64(bytes) {
      let binary = ''
      const chunk = 0x8000
      for (let index = 0; index < bytes.length; index += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(index, index + chunk))
      }
      return btoa(binary)
    }

    // ------------------------------------------------------------ 小控件
    function Field(props) {
      return h('label', {
        style: {
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
          flex: props.wide ? '1 1 100%' : '1 1 220px',
          minWidth: 0,
        },
      },
      h('span', { style: { fontSize: 12, color: T.secondary } }, props.label),
      props.children,
      props.hint ? h('span', { style: { fontSize: 11, color: T.tertiary, lineHeight: 1.5 } }, props.hint) : null)
    }

    const inputStyle = {
      padding: '7px 10px',
      borderRadius: 8,
      border: `1px solid ${T.borderStrong}`,
      background: 'transparent',
      color: T.text,
      fontFamily: T.font,
      fontSize: 13,
      minWidth: 0,
      width: '100%',
      boxSizing: 'border-box',
      colorScheme: 'light dark',
    }

    const monoInputStyle = { ...inputStyle, fontFamily: T.mono, fontSize: 12 }

    function Button(props) {
      const primary = props.variant === 'primary'
      const disabled = props.disabled === true
      return h('button',
        {
          type: 'button',
          onClick: props.onClick,
          disabled,
          title: props.title,
          style: {
            padding: '7px 14px',
            borderRadius: 8,
            border: `1px solid ${primary ? T.accent : T.borderStrong}`,
            background: disabled ? T.layer : primary ? T.accent : T.layer,
            color: primary ? T.accentInk : T.text,
            fontFamily: T.font,
            fontSize: 13,
            fontWeight: primary ? 600 : 500,
            cursor: disabled ? 'default' : 'pointer',
            opacity: disabled ? 0.6 : 1,
            whiteSpace: 'nowrap',
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
          },
        },
        props.children)
    }

    function LinkButton(props) {
      return h('button', {
        type: 'button',
        onClick: props.onClick,
        disabled: props.disabled === true,
        style: {
          padding: '2px 6px',
          borderRadius: 6,
          border: 'none',
          background: 'transparent',
          color: T.accent,
          fontFamily: T.font,
          fontSize: 12,
          cursor: props.disabled === true ? 'default' : 'pointer',
          opacity: props.disabled === true ? 0.5 : 1,
        },
      }, props.children)
    }

    function StatusChip(props) {
      const tone = props.tone === 'ok' ? T.success : props.tone === 'warn' ? T.warn : props.tone === 'error' ? T.danger : T.tertiary
      return h('span', {
        style: {
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          padding: '3px 9px',
          borderRadius: 999,
          border: `1px solid ${T.border}`,
          background: T.layer,
          fontSize: 12,
          color: props.tone === 'neutral' ? T.secondary : tone,
          whiteSpace: 'nowrap',
        },
      },
      h('span', {
        'aria-hidden': true,
        style: { width: 7, height: 7, borderRadius: '50%', background: tone, display: 'inline-block' },
      }),
      props.children)
    }

    function Card(props) {
      return h('section', {
        style: {
          border: `1px solid ${T.border}`,
          borderRadius: 12,
          background: T.layer,
          padding: 14,
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        },
      },
      props.title
        ? h('div', { style: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' } },
          h('div', { style: { fontSize: 13, fontWeight: 600, color: T.text } }, props.title),
          props.hint ? h('span', { style: { fontSize: 12, color: T.tertiary } }, props.hint) : null,
          props.extra ?? null)
        : null,
      props.children)
    }

    // ------------------------------------------------------------ 图标
    function SidebarIcon(props) {
      const size = props && typeof props.size === 'number' ? props.size : 16
      return h('svg', {
        'aria-hidden': true,
        focusable: false,
        width: size,
        height: size,
        viewBox: '0 0 16 16',
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: props && props.active ? 1.35 : 1.1,
        strokeLinecap: 'round',
        strokeLinejoin: 'round',
        style: { display: 'block' },
      },
      // 对话气泡
      h('path', { d: 'M1.6 4.1A2 2 0 0 1 3.6 2.1h5.2a2 2 0 0 1 2 2v2.6a2 2 0 0 1-2 2H6.2L3.6 10.9V8.7h0a2 2 0 0 1-2-2z' }),
      // 日报文档
      h('path', { d: 'M9.4 7.1h3.3a1.7 1.7 0 0 1 1.7 1.7v3.1a1.7 1.7 0 0 1-1.7 1.7H10l-1.9 1.2v-1.2h-.2a1.7 1.7 0 0 1-1.7-1.7V8.8a1.7 1.7 0 0 1 1.7-1.7z' }),
      h('path', { d: 'M10.6 9.4h2.2M10.6 11.2h1.5' }))
    }

    // ------------------------------------------------------------ 主面板
    function WechatDailyReportPage() {
      const [config, setConfig] = useState(null)
      const [doctor, setDoctor] = useState(null)
      const [groups, setGroups] = useState([])
      const [selected, setSelected] = useState([])
      const [date, setDate] = useState(todayString)
      const [templatePath, setTemplatePath] = useState('')
      const [outputDir, setOutputDir] = useState('')
      const [referenceSource, setReferenceSource] = useState('auto')
      const [engineDir, setEngineDir] = useState('')
      const [pythonPath, setPythonPath] = useState('')
      const [groupFilter, setGroupFilter] = useState('')
      const [busy, setBusy] = useState('')
      const [error, setError] = useState('')
      const [result, setResult] = useState(null)
      const [savedNote, setSavedNote] = useState('')
      const [copied, setCopied] = useState('')
      const mounted = useRef(true)
      const fileInput = useRef(null)

      useEffect(() => () => { mounted.current = false }, [])

      const applyConfig = useCallback((value) => {
        setConfig(value)
        if (!value) return
        if (typeof value.templatePath === 'string' && value.templatePath !== '') setTemplatePath(value.templatePath)
        if (typeof value.outputDir === 'string' && value.outputDir !== '') setOutputDir(value.outputDir)
        if (typeof value.referenceSource === 'string' && value.referenceSource !== '') setReferenceSource(value.referenceSource)
        if (typeof value.engineDir === 'string' && value.engineDir !== '') setEngineDir(value.engineDir)
        if (typeof value.pythonPath === 'string' && value.pythonPath !== '') setPythonPath(value.pythonPath)
        if (Array.isArray(value.groups) && value.groups.length > 0) setSelected(value.groups.map(String))
      }, [])

      const loadConfig = useCallback(async () => {
        const value = await callApi('config', {})
        if (mounted.current) applyConfig(value?.config ?? value)
      }, [applyConfig])

      const runDoctor = useCallback(async () => {
        setBusy('doctor')
        setError('')
        try {
          const value = await callApi('doctor', {})
          if (mounted.current) setDoctor(value)
        } catch (doctorError) {
          if (mounted.current) setError(String(doctorError?.message ?? doctorError))
        } finally {
          if (mounted.current) setBusy('')
        }
      }, [])

      const loadGroups = useCallback(async () => {
        setBusy('groups')
        setError('')
        try {
          const value = await callApi('groups', {})
          if (!mounted.current) return
          const list = Array.isArray(value?.groups) ? value.groups : []
          setGroups(list)
          const names = list.map((item) => item.name)
          setSelected((current) => current.filter((name) => names.includes(name)))
        } catch (groupsError) {
          if (mounted.current) setError(String(groupsError?.message ?? groupsError))
        } finally {
          if (mounted.current) setBusy('')
        }
      }, [])

      useEffect(() => {
        loadConfig().catch((configError) => {
          if (mounted.current) setError(String(configError?.message ?? configError))
        })
        runDoctor().catch(() => {})
        // 只跑一次
        // eslint-disable-next-line react-hooks/exhaustive-deps
      }, [])

      // 自检通过后自动加载一次群列表，避免首屏「已选 7 个」和「还没有加载群列表」同时出现。
      const groupsAutoLoaded = useRef(false)
      useEffect(() => {
        if (!doctor || doctor?.engine?.ok === false || groupsAutoLoaded.current) return
        groupsAutoLoaded.current = true
        loadGroups().catch(() => {})
      }, [doctor, loadGroups])

      const toggleGroup = (name) => {
        setSelected((current) => (current.includes(name)
          ? current.filter((item) => item !== name)
          : [...current, name]))
      }

      const visibleGroups = useMemo(() => {
        const keyword = groupFilter.trim()
        if (keyword === '') return groups
        return groups.filter((item) => item.name.includes(keyword))
      }, [groups, groupFilter])

      const runCollect = useCallback(async () => {
        setBusy('collect')
        setError('')
        setSavedNote('')
        try {
          if (selected.length === 0) throw new Error('请先在「微信群」里选择至少一个群，再采集消息。')
          const value = await callApi('collect', { date, groups: selected })
          if (mounted.current) setResult({ kind: 'collect', ...value })
        } catch (collectError) {
          if (mounted.current) setError(String(collectError?.message ?? collectError))
        } finally {
          if (mounted.current) setBusy('')
        }
      }, [date, selected])

      const runGenerate = useCallback(async () => {
        setBusy('generate')
        setError('')
        setSavedNote('')
        setResult(null)
        try {
          if (selected.length === 0) throw new Error('请先在「微信群」里选择至少一个群，或点「刷新群列表」加载群。')
          if (templatePath.trim() === '') throw new Error('请先选择或填写日报模板（.doc / .docx）。')
          if (!/\.docx?$/i.test(templatePath.trim())) throw new Error('日报模板必须是 .doc 或 .docx 文件，请用「上传模板」选择。')
          const payload = { date, groups: selected, template: templatePath.trim(), referenceSource }
          if (outputDir.trim() !== '') payload.output = joinPath(outputDir.trim(), `生产管控日报-${date}.doc`)
          const value = await callApi('generate', payload)
          if (mounted.current) setResult({ kind: 'generate', ...value })
        } catch (generateError) {
          if (mounted.current) setError(String(generateError?.message ?? generateError))
        } finally {
          if (mounted.current) setBusy('')
        }
      }, [date, selected, templatePath, outputDir, referenceSource])

      const saveDefaults = useCallback(async () => {
        setBusy('save')
        setError('')
        setSavedNote('')
        try {
          const value = await callApi('saveConfig', {
            templatePath: templatePath.trim(),
            outputDir: outputDir.trim(),
            referenceSource,
            groups: selected,
            engineDir: engineDir.trim(),
            pythonPath: pythonPath.trim(),
          })
          if (mounted.current) setSavedNote(value?.restart ?? '已保存为默认配置。')
        } catch (saveError) {
          if (mounted.current) setError(String(saveError?.message ?? saveError))
        } finally {
          if (mounted.current) setBusy('')
        }
      }, [templatePath, outputDir, referenceSource, selected, engineDir, pythonPath])

      const onPickTemplate = useCallback(async (event) => {
        const file = event?.target?.files?.[0]
        if (event?.target) event.target.value = ''
        if (!file) return
        if (!/\.docx?$/i.test(file.name)) {
          setError('请选择 .doc 或 .docx 格式的日报模板。')
          return
        }
        if (file.size > 10 * 1024 * 1024) {
          setError('模板文件不能超过 10MB，请压缩或换一个模板。')
          return
        }
        setBusy('template')
        setError('')
        setSavedNote('')
        try {
          const bytes = new Uint8Array(await file.arrayBuffer())
          const value = await callApi('saveTemplate', { name: file.name, dataBase64: toBase64(bytes) })
          if (!mounted.current) return
          setTemplatePath(value.path)
          setSavedNote(`模板已保存：${value.path}`)
        } catch (uploadError) {
          if (mounted.current) setError(String(uploadError?.message ?? uploadError))
        } finally {
          if (mounted.current) setBusy('')
        }
      }, [])

      const copyText = useCallback(async (text) => {
        try {
          await navigator.clipboard.writeText(text)
          if (mounted.current) {
            setCopied(text)
            setTimeout(() => { if (mounted.current) setCopied('') }, 1500)
          }
        } catch {
          setError('复制失败：浏览器不允许访问剪贴板。')
        }
      }, [])

      const checks = doctor?.checks ?? doctor?.engine?.checks ?? null
      const wechatCheck = checks?.wechat ?? null
      const engineOk = doctor === null ? null : doctor?.engine?.ok !== false
      const report = doctor?.report ?? null

      const engineChip = doctor === null
        ? h(StatusChip, { tone: 'neutral' }, '正在自检…')
        : h(StatusChip, { tone: engineOk ? 'ok' : 'error' }, engineOk ? '引擎可用' : '引擎自检未通过')
      const wechatChip = !wechatCheck
        ? null
        : wechatCheck.ok === true
          ? h(StatusChip, { tone: 'ok' }, '微信已就绪')
          : h(StatusChip, { tone: 'warn' }, '微信未就绪')
      const templateChip = !report
        ? null
        : h(StatusChip, { tone: report.templateExists === true ? 'ok' : 'warn' },
          report.templateExists === true ? '模板已就绪' : '模板未就绪')

      // 微信未就绪时，把引擎给出的操作建议也展示出来
      const wechatIssue = wechatCheck && wechatCheck.ok !== true
        ? [doctor?.engine?.error?.action, wechatCheck.detail]
          .filter((item) => typeof item === 'string' && item.trim() !== '')
          .join('\n')
        : ''

      const busyAny = busy !== ''
      const groupCountHint = groups.length > 0
        ? `共 ${groups.length} 个群`
        : selected.length > 0
          ? `已选 ${selected.length} 个默认群，点「刷新群列表」可核对`
          : '还没有加载群列表'

      return h('div', {
        style: {
          height: '100%',
          minHeight: '100%',
          overflowY: 'auto',
          boxSizing: 'border-box',
          padding: '22px 26px 40px',
          fontFamily: T.font,
          color: T.text,
          fontSize: 13,
          background: T.base,
        },
      },
      h('div', { style: { maxWidth: 1080, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 } },

        // 标题
        h('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 } },
          h('div', { style: { flex: '1 1 260px', minWidth: 0 } },
            h('div', { style: { fontSize: 18, fontWeight: 650, letterSpacing: 0.2 } }, TITLE),
            h('div', { style: { fontSize: 12, color: T.secondary, marginTop: 4, lineHeight: 1.6 } },
              '从本机微信群收集消息，用大模型提炼要点，再按你提供的 Word 模板生成日报。')),
          engineChip,
          wechatChip,
          templateChip,
          h(Button, { onClick: runDoctor, disabled: busyAny }, busy === 'doctor' ? '自检中…' : '环境自检')),

        // 自检明细
        checks !== null || report !== null ? CheckStrip({ checks, report }) : null,
        wechatCheck && wechatCheck.ok !== true && wechatIssue !== ''
          ? h('div', {
            style: {
              fontSize: 12,
              color: T.warn,
              whiteSpace: 'pre-wrap',
              lineHeight: 1.6,
              borderLeft: `2px solid ${T.warn}`,
              paddingLeft: 10,
            },
          }, wechatIssue)
          : null,
        engineOk === false && doctor?.engine?.error
          ? h('details', {
            open: true,
            role: 'alert',
            style: { fontSize: 12, color: T.danger, lineHeight: 1.6 },
          },
          h('summary', { style: { cursor: 'pointer', userSelect: 'none' } }, '自检未通过，查看详情'),
          h('pre', {
            style: {
              margin: '8px 0 0',
              padding: '8px 10px',
              border: `1px solid ${T.border}`,
              borderRadius: 8,
              background: T.layer,
              color: T.text,
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              fontFamily: T.mono,
              fontSize: 11,
              maxHeight: 260,
              overflowY: 'auto',
            },
          }, [
            doctor.engine.error.message ? `错误：${doctor.engine.error.message}` : '',
            doctor.engine.error.action ? `建议：${doctor.engine.error.action}` : '',
            failedCheckText(checks),
            doctor.engine.stderr ? `stderr：${String(doctor.engine.stderr).slice(-900)}` : '',
          ].filter((line) => line !== '').join('\n')))
          : null,

        // 参数与模板
        h(Card, { title: '日报设置', hint: '模板由你提供，支持上传 .doc / .docx 或直接填写本机路径。' },
          h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 12 } },
            h(Field, { label: '报告日期' },
              h('input', {
                type: 'date',
                value: date,
                onChange: (event) => setDate(event.target.value),
                style: inputStyle,
              })),
            h(Field, { label: '参考日报来源', hint: '自动：优先用日期更早的历史日报，缺失时用官方样例' },
              h('select', {
                value: referenceSource,
                onChange: (event) => setReferenceSource(event.target.value),
                style: inputStyle,
              },
              h('option', { value: 'auto' }, '自动'),
              h('option', { value: 'recent' }, '只用历史日报'),
              h('option', { value: 'example' }, '只用官方样例'))),
            h(Field, { label: '输出目录', hint: config?.outputDir ? `默认：${config.outputDir}` : '' },
              h('input', {
                type: 'text',
                value: outputDir,
                placeholder: '留空则由引擎配置决定输出位置',
                onChange: (event) => setOutputDir(event.target.value),
                style: monoInputStyle,
              }))),
          h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'flex-end' } },
            h('div', { style: { flex: '1 1 420px', minWidth: 0 } },
              h(Field, {
                label: '日报模板（.doc / .docx）',
                wide: true,
                hint: config?.resolvedTemplatePath
                  ? `当前生效：${config.resolvedTemplatePath}`
                  : '还没有默认模板：上传一个，或填写本机 .doc / .docx 的完整路径。',
              },
              h('input', {
                type: 'text',
                value: templatePath,
                placeholder: 'D:\\...\\生产管控日报.template.doc',
                onChange: (event) => setTemplatePath(event.target.value),
                style: monoInputStyle,
              }))),
            h(Button, { onClick: () => fileInput.current?.click(), disabled: busyAny },
              busy === 'template' ? '上传中…' : '上传模板'),
            h('input', {
              type: 'file',
              accept: '.doc,.docx',
              ref: fileInput,
              onChange: onPickTemplate,
              style: { display: 'none' },
            }))),

        // 群列表
        h(Card, {
          title: `微信群（已选 ${selected.length} 个）`,
          hint: groupCountHint,
          extra: h(Button, { onClick: loadGroups, disabled: busyAny }, busy === 'groups' ? '刷新中…' : '刷新群列表'),
        },
        groups.length > 0
          ? h('div', { style: { display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' } },
            h('input', {
              type: 'text',
              value: groupFilter,
              placeholder: '按群名筛选…',
              onChange: (event) => setGroupFilter(event.target.value),
              style: { ...inputStyle, flex: '1 1 200px' },
            }),
            h(Button, {
              onClick: () => setSelected((current) => {
                const next = new Set(current)
                for (const item of visibleGroups) next.add(item.name)
                return [...next]
              }),
            }, '加入筛选结果'),
            h(Button, { onClick: () => setSelected([]) }, '清空'))
          : null,
        groups.length === 0
          ? h('div', { style: { fontSize: 12, color: T.tertiary, lineHeight: 1.7 } },
            '点「刷新群列表」从本机微信读取群；需要微信已登录并正在运行。')
          : h('div', {
            style: {
              maxHeight: 260,
              overflowY: 'auto',
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))',
              gap: 4,
            },
          },
          visibleGroups.map((group) => {
            const checked = selected.includes(group.name)
            return h('label', {
              key: group.username || group.name,
              style: {
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                padding: '5px 8px',
                borderRadius: 7,
                background: checked ? T.accentSoft : 'transparent',
                cursor: 'pointer',
                minWidth: 0,
              },
            },
            h('input', {
              type: 'checkbox',
              checked,
              onChange: () => toggleGroup(group.name),
              style: { margin: 0, flex: '0 0 auto' },
            }),
            h('span', {
              style: { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' },
              title: group.username || group.name,
            }, group.name),
            group.member_count !== null && group.member_count !== undefined
              ? h('span', { style: { marginLeft: 'auto', fontSize: 11, color: T.tertiary, flex: '0 0 auto' } }, `${group.member_count} 人`)
              : null)
          }))),

        // 操作
        h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' } },
          h(Button, {
            variant: 'primary',
            onClick: runGenerate,
            disabled: busyAny,
            title: '采集 → 大模型提炼 → 渲染 Word',
          }, busy === 'generate' ? '正在生成日报…' : '生成日报'),
          h(Button, { onClick: runCollect, disabled: busyAny }, busy === 'collect' ? '采集中…' : '仅采集消息'),
          h(Button, { onClick: saveDefaults, disabled: busyAny }, busy === 'save' ? '保存中…' : '保存为默认配置'),
          busy === 'generate'
            ? h('span', { style: { fontSize: 12, color: T.tertiary } }, '首次生成通常需要 1–3 分钟，请保持页面打开。')
            : null),

        // 结果 / 错误
        error !== ''
          ? h('div', {
            role: 'alert',
            'aria-live': 'assertive',
            style: {
              border: `1px solid ${T.danger}`,
              borderRadius: 10,
              padding: '10px 12px',
              color: T.danger,
              whiteSpace: 'pre-wrap',
              lineHeight: 1.6,
              fontSize: 12,
              fontFamily: T.mono,
              background: T.layer,
            },
          }, error)
          : null,
        savedNote !== ''
          ? h('div', { role: 'status', 'aria-live': 'polite', style: { fontSize: 12, color: T.success, lineHeight: 1.6 } }, savedNote)
          : null,
        result !== null ? ResultView({ result, copied, copyText }) : null,

        // 高级
        h('details', { style: { borderTop: `1px solid ${T.border}`, paddingTop: 12 } },
          h('summary', { style: { fontSize: 12, color: T.secondary, cursor: 'pointer', userSelect: 'none' } }, '高级：引擎与解释器路径'),
          h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 12, marginTop: 12 } },
            h(Field, { label: '引擎目录', hint: '包含 scripts/wdr_engine.py 的 wechat-daily-report 目录' },
              h('input', {
                type: 'text',
                value: engineDir,
                placeholder: 'D:\\...\\wechat-daily-report',
                onChange: (event) => setEngineDir(event.target.value),
                style: monoInputStyle,
              })),
            h(Field, { label: 'Python 解释器', hint: '一般用引擎目录下 .venv\\Scripts\\python.exe' },
              h('input', {
                type: 'text',
                value: pythonPath,
                placeholder: 'D:\\...\\.venv\\Scripts\\python.exe',
                onChange: (event) => setPythonPath(event.target.value),
                style: monoInputStyle,
              }))))))
    }

    // ------------------------------------------------------------ 结果视图
    function PathRow({ label, value, copied, copyText }) {
      if (value === undefined || value === null || value === '') return null
      const text = String(value)
      return h('div', { style: { display: 'flex', gap: 10, fontSize: 12, alignItems: 'flex-start' } },
        h('span', { style: { color: T.tertiary, minWidth: 68, flex: '0 0 auto' } }, label),
        h('span', { style: { fontFamily: T.mono, color: T.text, wordBreak: 'break-all', flex: '1 1 auto' } }, text),
        h(LinkButton, { onClick: () => copyText(text) }, copied === text ? '已复制' : '复制'))
    }

    function ResultView({ result, copied, copyText }) {
      const warnings = Array.isArray(result.warnings) ? result.warnings : []
      const generated = result.kind === 'generate'
      const hasOutput = generated && typeof result.output === 'string' && result.output !== ''
      return h(Card, {
        title: generated ? (hasOutput ? '日报生成完成' : '生成结束，但没有拿到 Word 路径') : '采集完成',
      },
      h('div', { 'aria-live': 'polite', style: { display: 'flex', flexDirection: 'column', gap: 8 } },
        generated
          ? h(React.Fragment, null,
            h(PathRow, { label: '日报 Word', value: result.output, copied, copyText }),
            h(PathRow, { label: '内容 JSON', value: result.content_path, copied, copyText }),
            h(PathRow, { label: '采集结果', value: result.collected_path, copied, copyText }),
            h(PathRow, { label: '作业计划表', value: result.work_plan_xlsx, copied, copyText }),
            h(PathRow, { label: '参考日报', value: result.reference_used, copied, copyText }),
            h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 16, fontSize: 12, color: T.secondary } },
              h('span', null, `消息 ${result.message_count ?? '—'} 条`),
              h('span', null, `群 ${Array.isArray(result.groups) ? result.groups.length : selectedCountOf(result)} 个`),
              h('span', null, `模型 ${result.model ?? '—'}`),
              h('span', null, `当天附件 ${result.attachments ?? 0} 个`),
              result.reference_date ? h('span', null, `参考日期 ${result.reference_date}`) : null,
              result.partial === true ? h('span', { style: { color: T.warn } }, '采集有警告（部分群可能失败）') : null))
          : h(React.Fragment, null,
            h(PathRow, { label: '采集结果', value: result.data_path, copied, copyText }),
            h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 16, fontSize: 12, color: T.secondary } },
              h('span', null, `日期 ${result.date ?? '—'}`),
              h('span', null, `消息 ${result.message_count ?? '—'} 条`),
              h('span', null, `群 ${result.group_count ?? selectedCountOf(result)} 个`))),
        warnings.length > 0
          ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: 4, marginTop: 4 } },
            h('div', { style: { fontSize: 12, color: T.warn } }, `警告（${warnings.length}）`),
            warnings.map((warning, index) => h('div', {
              key: `${index}`,
              style: { fontSize: 12, color: T.secondary, whiteSpace: 'pre-wrap', lineHeight: 1.55 },
            }, `• ${String(warning)}`)))
          : null))
    }

    /** 把未通过的自检项汇总成可读文本，供「自检详情」展开显示。 */
    function failedCheckText(checks) {
      if (!checks || typeof checks !== 'object') return ''
      const lines = []
      for (const [key, label] of CHECK_LABELS) {
        const check = checks[key]
        if (check && check.ok === false) {
          lines.push(`未通过：${label}（${check.detail ?? '没有给出原因'}）`)
        }
      }
      return lines.join('\n')
    }

    function selectedCountOf(result) {
      return Array.isArray(result?.groups) ? result.groups.length : 0
    }

    // ------------------------------------------------------------ 自检明细
    const CHECK_LABELS = [
      ['python', 'Python'],
      ['dependencies', '依赖'],
      ['wechat', '微信'],
      ['template', '引擎模板'],
    ]

    function CheckStrip({ checks, report }) {
      const items = CHECK_LABELS
        .filter(([key]) => checks?.[key] !== undefined)
        .map(([key, label]) => {
          const check = checks[key]
          return h(StatusDot, { key, label, ok: check?.ok === true, detail: check?.detail })
        })
      if (report?.template !== undefined) {
        items.push(h(StatusDot, {
          key: 'report-template',
          label: '日报模板',
          ok: report.templateExists === true,
          detail: report.template,
        }))
      }
      if (items.length === 0) return null
      return h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 8 } }, items)
    }

    function StatusDot({ label, ok, detail }) {
      return h('span', {
        title: detail ?? '',
        style: {
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          padding: '3px 9px',
          borderRadius: 7,
          border: `1px solid ${T.border}`,
          background: T.layer,
          fontSize: 12,
          color: ok ? T.secondary : T.warn,
        },
      },
      h('span', {
        'aria-hidden': true,
        style: { width: 6, height: 6, borderRadius: '50%', background: ok ? T.success : T.warn, display: 'inline-block' },
      }),
      label,
      ok ? null : h('span', { style: { color: T.tertiary } }, '未通过'))
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        // 主区域面板：左侧栏条目 id 与这里的 key 必须一致
        ctx.slots.inject('main', () => ctx.slots.register({
          name: 'main',
          key: PANEL_ID,
        }, WechatDailyReportPage))

        // 左侧栏入口图标
        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist',
          id: PANEL_ID,
          order: 12,
          label: () => TITLE,
        }, SidebarIcon))
      },
    }
  },
})
