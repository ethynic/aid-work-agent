const main = document.querySelector('#main')
const dialog = document.querySelector('#dialog')
const scenarioControl = document.querySelector('#scenario')
const themeControl = document.querySelector('#theme')
const screenDemo = document.querySelector('#screen-demo')
const desktopStage = document.querySelector('#desktop-stage')
const previewTitle = document.querySelector('#preview-title')
const previewMode = document.querySelector('#preview-mode')
const fullscreenControl = document.querySelector('#fullscreen')
const exitFullscreen = document.querySelector('#exit-fullscreen')
const desktopOverlay = document.querySelector('#desktop-overlay')
const desktopTaskbar = document.querySelector('#desktop-taskbar')
const runtimeWindow = document.querySelector('#runtime-window')
const runtimeTitle = runtimeWindow.querySelector('.runtime-window-title')
const runtimeProductVersion = document.querySelector('#runtime-version')
const minimizeRuntime = document.querySelector('#minimize-runtime')
const restoreRuntime = document.querySelector('#restore-runtime')
const announcement = document.querySelector('#announcement')
const toast = document.querySelector('#toast')
const titles = { connection: '连接', plugins: '插件', settings: '设置', logs: '日志' }
const baseServer = 'https://agent.aidingyi.cn'
const runtimeVersion = '2.0.0'
const nextRuntime = '2.0.1'
const catalog = [
  { id: 'boss', icon: 'B', name: 'BOSS 直聘', description: '在本机浏览器执行受权招聘任务。', version: '1.0.3' },
  { id: 'wecom', icon: '企', name: '企业微信', description: '通过本机企业微信读取会话和处理受权消息。', version: '1.0.0', needsLogin: true },
  { id: 'weixin', icon: '微', name: '微信', description: '通过本机微信处理受权会话任务。', version: '0.1.8' },
]
const labels = { runtime: 'Runtime 更新', plugin: '插件', connection: '连接', screen: '桌面实时画面' }
const screenScenarios = {
  'screen-request': 'connecting', 'screen-live': 'streaming', 'screen-locked': 'locked',
  'screen-renewing': 'renewing', 'screen-degraded': 'degraded', 'screen-task': 'streaming',
}
let model
let generation = 0
let toastTimer

function reset(scenario) {
  generation += 1
  clearTimeout(toastTimer)
  toast.hidden = true
  announcement.textContent = ''
  if (dialog.open) dialog.close()
  const hasUpdate = ['busy', 'auto', 'failed'].includes(scenario)
  const now = Date.now()
  const activeTasks = []
  if (['task-running', 'serial-wait', 'mixed-running', 'busy', 'auto', 'screen-task'].includes(scenario)) {
    activeTasks.push({ lane: 'serial', name: '筛选 BOSS 直聘新简历', startedAt: now - 2 * 60_000, desktopLocked: scenario !== 'serial-wait' })
  }
  if (['parallel-running', 'mixed-running', 'screen-degraded'].includes(scenario)) {
    activeTasks.push({ lane: 'parallel', name: '读取企业微信本地会话', startedAt: now - 45_000 })
  }
  const screenState = screenScenarios[scenario]
  model = {
    page: 'connection', pluginTab: 'installed', scenario, device: '招聘工作站 01', server: baseServer,
    connection: { unpaired: 'unpaired', offline: 'offline', recovery: 'recovery' }[scenario] ?? 'online',
    running: scenario !== 'unpaired' && scenario !== 'recovery',
    activeTasks, desktopPreview: activeTasks.length > 0, runtimeMinimized: false,
    screen: screenState ? { state: screenState, startedAt: now - 2 * 60_000 } : null,
    screenOutcome: '',
    lastTask: scenario === 'unpaired' ? null : { name: '汇总今日招聘进展', status: scenario === 'task-running' ? '执行失败' : '执行成功', finishedAt: now - 18 * 60_000 },
    catalogError: scenario === 'catalog-error', hasUpdate, checking: false, checkedAt: '',
    autoRuntime: scenario === 'auto', autoPlugins: scenario === 'auto', runtime: runtimeVersion,
    deferred: new Set(),
    job: scenario === 'failed' ? { kind: 'runtime', phase: 'failed', target: nextRuntime, name: 'Runtime' } : null,
    plugins: scenario === 'unpaired' ? {} : {
      boss: { version: '1.0.2', enabled: true }, wecom: { version: '1.0.0', enabled: true },
    },
    logRange: '24', logType: 'all', events: [],
  }
  if (model.connection === 'online') record('connection', 'info', '设备已连接企业服务，可以领取任务。', 6)
  if (model.connection === 'offline') record('connection', 'warn', '连接暂时中断，正在后台重试。', 3)
  if (model.connection === 'recovery') record('connection', 'warn', '原配对凭据未能通过核验，需要重新配对。', 3)
  if (model.plugins.boss) record('plugin', 'info', 'BOSS 直聘最近一次检查已就绪。', 12)
  if (scenario !== 'unpaired') record('runtime', 'info', `Runtime ${runtimeVersion} 已启动。`, 82)
  if (scenario === 'failed') record('runtime', 'error', `Runtime ${nextRuntime} 校验未通过，继续使用 ${runtimeVersion}。`, 1)
  if (screenState) record('screen', 'info', screenState === 'connecting' ? '收到网页远程查看请求。' : '桌面实时画面会话已连接。', 2)
  if (scenario === 'auto') queueAutomaticUpdate()
  render()
}

const html = value => String(value).replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char])
const icon = name => `<span class="icon icon-${name}" aria-hidden="true"></span>`
const pill = (label, tone = '') => `<span class="pill ${tone}">${label}</span>`
const button = (action, text, variant = '', data = '', disabled = false) =>
  `<button class="action ${variant}" type="button" data-action="${action}" ${data} ${disabled ? 'disabled' : ''}>${text}</button>`
const heading = (title, description, actions = '') => `<header class="page-head"><div><h1>${title}</h1><p class="muted">${description}</p></div>${actions ? `<div class="cluster">${actions}</div>` : ''}</header>`
const notice = (title, body, actions = '', tone = '') => `<div class="notice ${tone}"><div><strong>${title}</strong><p>${body}</p></div>${actions}</div>`
const online = () => model.connection === 'online'
const tasksRunning = () => model.activeTasks.length > 0
const ongoing = () => model.job && !['failed', 'done'].includes(model.job.phase)
const availableRuntime = () => model.hasUpdate && model.runtime !== nextRuntime
const catalogVersion = item => item.id === 'boss' && !model.hasUpdate ? '1.0.2' : item.version
const availablePlugin = item => {
  const installed = model.plugins[item.id]?.version
  if (!installed) return false
  const candidate = catalogVersion(item).split('.').map(Number)
  const current = installed.split('-')[0].split('.').map(Number)
  const firstChange = candidate.findIndex((number, index) => number !== current[index])
  return firstChange === -1 ? installed.includes('-') : candidate[firstChange] > current[firstChange]
}
const record = (type, level, message, minutesAgo = 0) => model.events.push({ type, level, message, time: Date.now() - minutesAgo * 60_000 })

function say(message, showToast = false) {
  announcement.textContent = message
  if (!showToast) return
  clearTimeout(toastTimer)
  toast.textContent = message
  toast.hidden = false
  toastTimer = setTimeout(() => { toast.hidden = true }, 3300)
}

function go(page, tab) {
  model.page = page
  if (tab) model.pluginTab = tab
  render()
  main.focus()
  main.scrollTop = 0
}

function renderPreview(desktopOccupied) {
  const { desktopPreview, runtimeMinimized } = model
  desktopStage.classList.toggle('is-desktop', desktopPreview)
  previewTitle.textContent = desktopPreview ? 'Windows 桌面预览' : '客户端预览'
  previewMode.textContent = desktopPreview ? '客户端预览' : '桌面预览'
  previewMode.setAttribute('aria-pressed', String(desktopPreview))
  desktopStage.querySelector('.desk-window').hidden = !desktopPreview
  desktopTaskbar.hidden = !desktopPreview
  runtimeTitle.hidden = !desktopPreview
  runtimeWindow.hidden = desktopPreview && runtimeMinimized
  restoreRuntime.setAttribute('aria-expanded', String(!runtimeMinimized))
  const viewing = model.screen && model.screen.state !== 'connecting'
  const windowLabel = runtimeMinimized ? '显示 Runtime 窗口' : '收起 Runtime 窗口'
  restoreRuntime.querySelector('span').textContent = viewing ? `${windowLabel} · 正在被远程查看` : windowLabel
  restoreRuntime.title = viewing ? '正在被远程查看' : ''

  const overlayWasHidden = desktopOverlay.hidden
  desktopOverlay.hidden = !desktopPreview || !desktopOccupied
  if (overlayWasHidden && !desktopOverlay.hidden) say(desktopOverlay.textContent.trim())
}

function render() {
  const active = document.activeElement
  const focusKey = main.contains(active) ? [active.dataset.action, active.dataset.id, active.id] : []
  document.querySelectorAll('.nav-button').forEach(item => {
    if (item.dataset.page === model.page) item.setAttribute('aria-current', 'page')
    else item.removeAttribute('aria-current')
  })
  const count = document.querySelector('#plugin-count')
  const candidates = catalog.filter(availablePlugin).length
  count.hidden = candidates === 0
  count.textContent = String(candidates)
  count.setAttribute('aria-label', `${candidates} 个插件可升级`)
  const desktopOccupied = model.activeTasks.some(task => task.lane === 'serial' && task.desktopLocked)
  runtimeProductVersion.textContent = `v${model.runtime}`
  renderPreview(desktopOccupied)
  screenDemo.hidden = !model.screen
  if (model.screen) {
    screenDemo.textContent = {
      connecting: '模拟建连成功', locked: '模拟解锁', renewing: '模拟续期超时', degraded: '模拟资源不足', streaming: '模拟网页结束',
    }[model.screen.state]
  }
  main.setAttribute('aria-label', titles[model.page])
  const reminder = model.page !== 'connection' && model.screen ? `<div class="screen-reminder">${screenPanel()}</div>` : ''
  main.innerHTML = reminder + { connection: connectionPage, plugins: pluginPage, settings: settingsPage, logs: logsPage }[model.page]()
  if (focusKey.length && active !== main) {
    const replacement = focusKey[2] ? document.getElementById(focusKey[2]) : [...main.querySelectorAll('[data-action]')]
      .find(element => element.dataset.action === focusKey[0] && element.dataset.id === focusKey[1])
    if (replacement && !replacement.disabled) replacement.focus({ preventScroll: true })
    else main.focus({ preventScroll: true })
  }
}

function connectionPage() {
  const status = {
    online: ['已连接', 'good', '这台电脑已连接到企业服务。'],
    offline: ['连接中断', 'warn', '正在后台重试，已保留这台电脑的配对信息。'],
    unpaired: ['尚未配对', '', '在企业服务的设备管理中生成一次性配对码，然后连接这台电脑。'],
    recovery: ['连接需处理', 'bad', '原配对凭据未能通过核验，请查看处理方式。'],
    connecting: ['正在连接', 'warn', '正在联系企业服务。'],
  }[model.connection]
  let actions = ''
  if (model.connection === 'unpaired') actions = button('pair', '连接这台电脑', 'primary')
  if (model.connection === 'offline') actions = button('reconnect', '重试连接', 'primary')
  if (model.connection === 'recovery') actions = button('recover', '查看处理方式', 'primary')
  const paired = model.connection !== 'unpaired'
  const events = [...model.events].sort((a, b) => b.time - a.time).slice(0, 2)
  return heading('连接', '管理这台电脑与企业服务的连接和执行状态。', button('go-settings', '服务器设置')) + `<div class="stack">
    ${updateNotice()}
    <section class="panel connection-card" aria-label="连接概览">
      <div class="connection-summary">
        ${pill(status[0], status[1])}<h2>${paired ? html(model.device) : '连接这台电脑'}</h2><p class="muted">${status[2]}</p>
        <dl class="connection-server"><dt>服务器地址</dt><dd class="mono">${html(model.server)}</dd></dl>
        ${actions ? `<div class="cluster">${actions}${model.connection === 'offline' ? button('go-logs', '查看日志', 'quiet') : ''}</div>` : ''}
      </div>
      <div class="connection-visual" aria-label="本机与企业服务${online() ? '已连接' : '未连接'}">
        <div class="visual-node">${icon('device')}<span>这台电脑</span></div><div class="visual-link ${online() ? '' : 'broken'}" aria-hidden="true"><span class="status-dot"></span></div><div class="visual-node">${icon('server')}<span>企业服务</span></div>
      </div>
    </section>
    ${model.screen ? screenPanel() : ''}
    ${executionPanel()}
    ${model.screen ? '' : screenPanel()}
    <div class="home-lower">
      <section class="panel panel-body"><div class="panel-head"><h2>插件状态</h2>${button('go-plugins', '管理插件 →', 'quiet')}</div>${Object.keys(model.plugins).length ? `<div class="small-rows">${catalog.filter(item => model.plugins[item.id]).map(item => `<div class="small-row"><strong>${item.name}</strong>${pluginHealth(item)}</div>`).join('')}</div>` : '<p class="muted">尚未安装插件。</p>'}</section>
      <section class="panel panel-body"><div class="panel-head"><h2>最近活动</h2>${button('go-logs', '查看日志 →', 'quiet')}</div>${events.length ? `<div class="small-rows">${events.map(event => `<div class="small-row"><span>${html(event.message)}</span><time class="muted mono" datetime="${new Date(event.time).toISOString()}">${formatTime(event.time)}</time></div>`).join('')}</div>` : '<p class="muted">暂无运行记录。</p>'}</section>
    </div>
  </div>`
}

function screenPanel() {
  const session = model.screen
  if (!session) {
    return `<section class="panel panel-body screen-panel" aria-labelledby="screen-title">
      <div class="screen-info"><div class="cluster"><h2 id="screen-title">桌面实时画面</h2>${pill('未在查看')}</div>
        ${model.screenOutcome ? `<p role="status">${model.screenOutcome}</p>` : ''}
        <p class="muted">在企业网页的「本地工具」找到这台设备，点击「实时画面」。</p>
      </div>
      <a class="screen-demo-link" href="../../design/prototypes/runtime-screen-stream-prototype.html" target="_blank" rel="noopener">浏览器观看端演示 ↗</a>
    </section>`
  }

  const [status, description] = {
    connecting: ['正在建立连接', '收到远程查看请求，当前尚未采集画面。'],
    streaming: ['正在被远程查看', '浏览器正在查看本机桌面画面，仅可观看。'],
    locked: ['本机已锁屏', '画面暂停，解锁后自动恢复。'],
    renewing: ['等待服务器确认', '已 18 秒未收到确认，满 30 秒后将自动停止查看。'],
    degraded: ['已降低画质', '本机正在执行任务。资源仍不足时，Runtime 会停止远程查看。'],
  }[session.state]
  const connecting = session.state === 'connecting'
  return `<section class="panel panel-body screen-panel screen-panel-active" aria-labelledby="screen-title">
    <div class="screen-info">
      <div class="cluster"><h2 id="screen-title">桌面实时画面</h2>${pill(status, 'warn')}</div>
      <p>${description}</p>
      ${connecting ? '<p class="muted">网页无法连接时，请检查 Windows 防火墙是否允许 Runtime 访问网络。</p>' : `<p class="muted">开始于 <time class="mono" datetime="${new Date(session.startedAt).toISOString()}">${formatTime(session.startedAt)}</time></p>`}
    </div>
    ${button('screen-stop', connecting ? '拒绝' : '停止查看', 'danger')}
  </section>`
}

function endScreen(message, level = 'info') {
  model.screen = null
  model.screenOutcome = message
  record('screen', level, message)
  say(message, true)
  render()
}

function executionPanel() {
  const { activeTasks, lastTask, stopPending } = model
  const serial = activeTasks.find(task => task.lane === 'serial')
  let state = ['等待任务', 'good', '设备可领取新的企业任务。']
  if (tasksRunning()) {
    if (stopPending) state = ['正在收尾', 'warn', '已暂停领取新任务，等待当前任务完成。']
    else if (activeTasks.length === 1 && serial && !serial.desktopLocked) state = ['等待桌面', 'warn', '取得桌面锁后开始执行。']
    else state = [activeTasks.length > 1 ? `${activeTasks.length} 项在途` : '执行中', 'good', '']
  }
  else if (model.connection === 'unpaired') state = ['待配对', '', '连接企业服务后即可领取任务。']
  else if (!online()) state = ['等待连接', 'warn', '恢复连接后可继续领取任务。']
  else if (ongoing()) state = ['更新维护中', 'warn', '安装完成后将恢复原执行状态。']
  else if (!model.running) state = ['执行已停止', '', '手动启动后可继续领取任务。']

  const time = (value, full = false) => `<time class="mono" datetime="${new Date(value).toISOString()}">${formatTime(value, full)}</time>`
  const taskActions = activeTasks.map(task => {
    const lane = task.lane === 'serial' ? '串行' : '并行'
    const waiting = task.lane === 'serial' && !task.desktopLocked
    const endLabel = activeTasks.length === 1 ? '模拟任务结束' : `模拟${lane}任务结束`
    return button('settle', waiting ? '模拟取消等待' : endLabel, 'quiet', `data-id="${task.lane}"`)
  }).join('')
  const taskRows = activeTasks.map(task => {
    const laneStatus = task.lane === 'parallel' ? '并行 · 后台执行' : task.desktopLocked ? '串行 · 占用桌面' : '串行 · 等待桌面'
    const started = task.desktopLocked || task.lane === 'parallel' ? ` · 开始于 ${time(task.startedAt)}` : ''
    return `<li><strong>${html(task.name)}</strong><p class="muted">${laneStatus}${started}</p></li>`
  }).join('')
  return `<section class="panel panel-body" aria-labelledby="execution-title">
    <div class="panel-head"><h2 id="execution-title">执行状态</h2>
      <div class="cluster">
        ${serial && !serial.desktopLocked ? button('acquire-desktop', '模拟取得桌面锁', 'quiet') : ''}
        ${taskActions}
        ${online() ? button(model.running ? 'stop' : 'start', model.running ? '停止执行' : '启动执行', model.running ? '' : 'primary', '', ongoing() || stopPending) : ''}
      </div>
    </div>
    <div class="task-grid">
      <div class="task-detail"><div class="task-heading"><h3>当前任务</h3>${pill(state[0], state[1])}</div>
        ${taskRows ? `<ul class="active-tasks">${taskRows}</ul>` : ''}
        ${state[2] ? `<p class="muted">${state[2]}</p>` : ''}
      </div>
      <div class="task-detail"><div class="task-heading"><h3>最近一次执行</h3>${lastTask ? pill(lastTask.status, lastTask.status === '执行成功' ? 'good' : 'bad') : ''}</div>
        ${lastTask ? `<strong>${html(lastTask.name)}</strong><p class="muted">结束于 ${time(lastTask.finishedAt, true)}</p>` : '<p class="muted">暂无执行记录。</p>'}
      </div>
    </div>
  </section>`
}

function updateNotice() {
  const job = model.job
  if (job?.phase === 'failed') return notice('更新校验失败', `${job.name} ${job.target} 未安装，继续使用当前版本。`, button('retry-update', '重试更新') + button('go-logs', '查看日志', 'quiet'), 'bad')
  if (job?.phase === 'waiting') return notice('正在等待任务结束', `${job.name} ${job.target} 将在当前任务结束后安装。`, button('cancel-update', '取消等待'), 'warn')
  if (ongoing()) {
    const wording = { downloading: '正在下载', verifying: '正在校验', installing: '正在安装', restarting: '正在重启并检查' }[job.phase]
    return notice(`${wording} · ${job.name} ${job.target}`, `<progress aria-label="更新进度" value="${{ downloading: 28, verifying: 55, installing: 78, restarting: 93 }[job.phase]}" max="100"></progress>`)
  }
  if (job?.phase === 'done') return notice(job.firstInstall ? '安装完成' : '更新完成', `${job.name} ${job.firstInstall ? '已安装' : '已升级至'} ${job.target}。`, '', 'good')
  if (availableRuntime()) return notice(`Runtime ${nextRuntime} 可用`, '安装需要重启 Runtime，当前任务会先完成。', button('runtime-update', '查看更新', 'primary', '', !online()), 'warn')
  return ''
}

function pluginHealth(item) {
  const local = model.plugins[item.id]
  if (!local.enabled) return pill('已停用')
  if (item.needsLogin) return pill('需登录企业微信', 'warn')
  return pill('已就绪', 'good')
}

function pluginPage() {
  const isCatalog = model.pluginTab === 'catalog'
  const items = isCatalog ? catalog : catalog.filter(item => model.plugins[item.id])
  const directoryAvailable = online() && !model.catalogError
  const directoryMessage = model.catalogError ? '插件中心暂时不可用，请重试。仍可管理已安装插件和导入离线包。' : '连接企业服务后即可访问插件中心，仍可导入离线包。'
  return heading('插件', '管理本机插件，或在插件中心安装和升级第一方插件。', button('offline-import', '导入离线 ZIP', '', '', ongoing())) + `<div class="stack">
    <div class="switcher" role="tablist" aria-label="插件来源">
      <button id="installed-tab" role="tab" aria-selected="${!isCatalog}" aria-controls="plugin-panel" tabindex="${isCatalog ? -1 : 0}" type="button" data-action="tab" data-id="installed">已安装 · ${Object.keys(model.plugins).length}</button>
      <button id="catalog-tab" role="tab" aria-selected="${isCatalog}" aria-controls="plugin-panel" tabindex="${isCatalog ? 0 : -1}" type="button" data-action="tab" data-id="catalog">插件中心</button>
    </div>
    ${model.job?.kind === 'plugin' ? updateNotice() : ''}
    <section class="panel" id="plugin-panel" role="tabpanel" aria-labelledby="${model.pluginTab}-tab">
      ${isCatalog && !directoryAvailable ? `<div class="empty"><p>${directoryMessage}</p>${model.catalogError ? button('retry-catalog', '重试加载', 'quiet') : button('go-connection', '查看连接', 'quiet')}</div>` : ''}
      ${(!isCatalog || directoryAvailable) && items.length ? `<ul class="plugin-list">${items.map(item => pluginRow(item, isCatalog)).join('')}</ul>` : ''}
      ${!isCatalog && !items.length ? `<div class="empty"><p>尚未安装插件。</p>${button('open-catalog', '浏览插件中心', 'quiet')}</div>` : ''}
    </section>
  </div>`
}

function pluginRow(item, isCatalog) {
  const local = model.plugins[item.id]
  const update = availablePlugin(item)
  const data = `data-id="${item.id}"`
  const version = isCatalog ? `可用 ${catalogVersion(item)}${local ? ` · 本机 ${local.version}` : ''}` : `本机 ${local.version}`
  const state = local ? pluginHealth(item) : pill('未安装')
  const action = `${update || !local ? button('online-plugin', update ? '升级' : '安装', 'primary', data, ongoing() || !online() || model.catalogError) : ''}${local && !isCatalog ? button('manage-plugin', '管理', '', data, ongoing()) : ''}`
  return `<li class="plugin-row"><div class="plugin-info"><span class="plugin-logo" aria-hidden="true">${item.icon}</span><div><h3>${item.name}</h3><p class="muted">${item.description}</p></div></div><div class="plugin-state">${state}<small class="mono muted">${html(version)}</small></div><div class="cluster plugin-actions">${action || (isCatalog ? '<span class="muted">已安装</span>' : '')}</div></li>`
}

function settingsPage() {
  const switchRow = (type, title, help, checked) => `<div class="setting-row"><div><h3>${title}</h3><p class="muted">${help}</p></div><button class="toggle" type="button" role="switch" aria-label="${title}" aria-checked="${checked}" data-action="toggle-auto" data-id="${type}"></button></div>`
  return heading('设置', '管理服务器连接和自动升级偏好。') + `<div class="stack">
    <section class="panel panel-body"><div class="panel-head"><h2>服务器设置</h2>${button('edit-server', '修改服务器', '', '', ongoing() || tasksRunning())}</div><dl class="small-row"><dt>服务器地址</dt><dd class="mono">${html(model.server)}</dd></dl>${tasksRunning() ? '<p class="muted">当前任务完成后可修改服务器。</p>' : ''}</section>
    <section class="panel panel-body"><div class="panel-head"><h2>自动升级</h2>${button('check-update', model.checking ? '正在检查…' : '检查更新', '', '', model.checking || ongoing())}</div>
      ${switchRow('runtime', '自动升级 Runtime', '空闲时安装并重启。已接受的任务会先执行完成。', model.autoRuntime)}
      ${switchRow('plugin', '自动升级已安装插件', '只升级已安装的插件，保留各插件的启用状态。', model.autoPlugins)}
      ${model.checkedAt ? `<p class="muted">${model.checkedAt}</p>` : ''}
      ${updateNotice() ? `<div class="settings-update-state">${updateNotice()}</div>` : ''}
    </section>
    <section class="panel panel-body"><div class="panel-head"><h2>版本信息</h2></div><dl><div class="small-row"><dt>Runtime</dt><dd class="mono">${model.runtime}</dd></div><div class="small-row"><dt>更新通道</dt><dd>正式版</dd></div><div class="small-row"><dt>平台</dt><dd class="mono">Windows · x64</dd></div></dl></section>
  </div>`
}

const formatTime = (time, full = false) => new Intl.DateTimeFormat('zh-CN', { ...(full ? { month: '2-digit', day: '2-digit' } : {}), hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }).format(time)
const filteredEvents = () => model.events.filter(event => Date.now() - event.time < Number(model.logRange) * 3_600_000 && (model.logType === 'all' || event.type === model.logType)).sort((a, b) => b.time - a.time)

function logsPage() {
  const options = (values, selected) => Object.entries(values).map(([key, value]) => `<option value="${key}" ${selected === key ? 'selected' : ''}>${value}</option>`).join('')
  const events = filteredEvents()
  return heading('日志', '查看连接、桌面实时画面、插件和更新记录，或导出后交给技术支持。', button('export', '导出日志', 'primary')) + `<div class="stack">
    <div class="filters"><label for="log-range">时间范围<select id="log-range">${options({ 1: '最近 1 小时', 24: '最近 24 小时', 168: '最近 7 天' }, model.logRange)}</select></label><label for="log-type">事件类型<select id="log-type">${options({ all: '全部事件', ...labels }, model.logType)}</select></label></div>
    <section class="panel" aria-label="运行记录">${events.length ? `<ol class="log-list">${events.map(event => `<li class="log-row"><time class="mono muted" datetime="${new Date(event.time).toISOString()}">${formatTime(event.time, true)}</time><span>${pill(labels[event.type], { info: '', warn: 'warn', error: 'bad' }[event.level])}</span><p>${html(event.message)}</p></li>`).join('')}</ol>` : '<div class="empty">当前筛选条件下暂无日志。</div>'}</section>
  </div>`
}

function openDialog(title, content, actions) {
  dialog.innerHTML = `<div class="stack"><h2 id="dialog-title">${title}</h2>${content}<div class="dialog-actions">${actions}</div></div>`
  if (!dialog.open) dialog.showModal()
  else dialog.querySelector('[autofocus], button').focus()
}

function pairDialog(editServer = false) {
  const fresh = model.connection === 'unpaired'
  const title = editServer ? '修改服务器' : fresh ? '连接这台电脑' : '重新配对'
  const hint = editServer ? '请使用目标服务器生成的配对码。配对成功后会切换服务器。' : '请使用当前服务器的设备管理页面生成的一次性配对码。'
  openDialog(title, `<p class="muted">${hint}</p>
    <form class="form-grid" id="pair-form">
      <div class="field"><label for="server">服务器地址</label><input id="server" type="url" class="mono" value="${html(model.server)}" ${editServer ? 'name="server" required autofocus' : 'readonly aria-describedby="server-hint"'}>
        ${editServer ? '' : '<small id="server-hint" class="muted">如需修改地址，请前往设置。</small>'}</div>
      <div class="field"><label for="device">设备名称</label><input id="device" name="device" value="${fresh ? '' : html(model.device)}" placeholder="例如办公室电脑" maxlength="100" required ${editServer ? '' : 'autofocus'}></div>
      <div class="field"><label for="pin">一次性配对码</label><input id="pin" name="pin" type="password" required autocomplete="off"><small class="muted">原型接受任意非空演示码。</small></div>
      <p id="pair-error" class="form-error" role="alert" hidden></p>
    </form>`, button('close', '取消') + '<button class="action primary" type="submit" form="pair-form">确认配对</button>')
}

function editServer() {
  if (model.connection !== 'unpaired') { pairDialog(true); return }
  openDialog('修改服务器', `<form class="form-grid" id="server-form">
    <div class="field"><label for="server">服务器地址</label><input id="server" name="server" class="mono" type="url" value="${html(model.server)}" required autofocus></div>
    <p id="pair-error" class="form-error" role="alert" hidden></p>
  </form>`, button('close', '取消') + '<button class="action primary" type="submit" form="server-form">保存地址</button>')
}

function pluginDialog(item, source) {
  const local = model.plugins[item.id]
  const goal = { kind: 'plugin', id: item.id, target: item.version, name: item.name, source, firstInstall: !local }
  const action = local ? (source === 'offline' ? '导入' : '升级') : '安装'
  openDialog(`${action} ${item.name}`, `<p class="muted">${local ? `本机 ${html(local.version)} → 目标 ${html(item.version)}。保留原启用状态。` : `版本 ${html(item.version)}。安装成功后默认启用，就绪情况以本机检查结果为准。`}</p>`, button('close', '取消') + button('confirm-job', `确认${action}`, 'primary'))
  dialog.querySelector('[data-action="confirm-job"]').onclick = () => { dialog.close(); startJob(goal) }
}

function runtimeDialog() {
  openDialog(`更新到 Runtime ${nextRuntime}`, `<p class="muted">当前版本 ${model.runtime}。更新会等待正在执行的任务结束，然后重启 Runtime 并检查启动状态。</p>`, button('close', '取消') + button('confirm-job', '安装更新', 'primary'))
  dialog.querySelector('[data-action="confirm-job"]').onclick = () => {
    dialog.close()
    startJob({ kind: 'runtime', target: nextRuntime, name: 'Runtime' })
  }
}

function startJob(job) {
  if (ongoing()) return
  model.job = { ...job, phase: tasksRunning() ? 'waiting' : 'downloading' }
  say(tasksRunning() ? '正在等待任务结束' : '更新已开始')
  if (model.job.phase === 'downloading') advanceJob(model.job)
  render()
}

function advanceJob(job) {
  const phases = [...(job.source === 'offline' ? [] : ['downloading']), 'verifying', 'installing', ...(job.kind === 'runtime' ? ['restarting'] : [])]
  const run = () => {
    if (model.job !== job) return
    const phase = phases.shift()
    if (phase) {
      job.phase = phase
      say({ downloading: '正在下载', verifying: '正在校验', installing: '正在安装', restarting: '正在重启并检查' }[phase])
      render()
      setTimeout(run, 570)
      return
    }
    job.phase = 'done'
    if (job.kind === 'runtime') model.runtime = job.target
    else model.plugins[job.id] = { version: job.target, enabled: model.plugins[job.id]?.enabled ?? true }
    record(job.kind, 'info', `${job.name} ${job.target} ${job.kind === 'runtime' ? '已启动' : '已安装'}。`)
    say(`${job.name} ${job.target} ${job.kind === 'runtime' ? '已更新' : '已安装'}`, true)
    render()
    queueAutomaticUpdate()
  }
  run()
}

function queueAutomaticUpdate() {
  if (!online() || ongoing() || model.job?.phase === 'failed') return
  const plugin = catalog.find(item => availablePlugin(item) && !model.deferred.has(item.id))
  if (model.autoRuntime && availableRuntime() && !model.deferred.has('runtime')) startJob({ kind: 'runtime', name: 'Runtime', target: nextRuntime, automatic: true })
  else if (model.autoPlugins && !model.catalogError && plugin) startJob({ kind: 'plugin', id: plugin.id, name: plugin.name, target: catalogVersion(plugin), automatic: true })
}

function checkUpdates() {
  const stamp = generation
  model.checking = true
  render()
  setTimeout(() => {
    if (stamp !== generation) return
    model.checking = false
    model.deferred.clear()
    model.checkedAt = !online() ? '无法连接更新服务，请检查连接后重试。' : availableRuntime() ? `发现 Runtime ${nextRuntime}。` : 'Runtime 已是当前最新版本。'
    say(model.checkedAt, true)
    queueAutomaticUpdate()
    render()
  }, 450)
}

const actions = {
  'screen-stop': () => endScreen(model.screen.state === 'connecting' ? '已拒绝远程查看请求。' : '已停止远程查看。'),
  'screen-demo': () => {
    const { state } = model.screen
    if (state === 'renewing') { endScreen('续期超时，已自动停止远程查看。', 'warn'); return }
    if (state === 'degraded') { endScreen('本机任务优先，已停止远程查看。', 'warn'); return }
    if (state === 'streaming') { endScreen('浏览器已结束查看。'); return }
    if (state === 'connecting') {
      model.screen.startedAt = Date.now()
      record('screen', 'info', '桌面实时画面会话已连接。')
    }
    model.screen.state = 'streaming'
    render()
  },
  'go-connection': () => go('connection'), 'go-settings': () => go('settings'), 'go-plugins': () => go('plugins'), 'go-logs': () => go('logs'),
  'open-catalog': () => go('plugins', 'catalog'), tab: id => { model.pluginTab = id; render(); document.getElementById(`${id}-tab`).focus() },
  close: () => dialog.close(), pair: () => pairDialog(), 'edit-server': editServer,
  recover: () => openDialog('处理连接问题', '<p class="muted">原凭据未能通过核验。请在企业服务生成新的配对码，再发起重新配对。</p>', button('show-recovery-logs', '查看日志') + button('pair', '重新配对', 'primary')),
  'show-recovery-logs': () => { dialog.close(); go('logs') },
  reconnect: () => {
    const stamp = generation
    model.connection = 'connecting'
    render()
    setTimeout(() => {
      if (stamp !== generation) return
      model.connection = 'online'
      record('connection', 'info', '原设备连接已恢复。')
      say('连接已恢复', true)
      render()
    }, 650)
  },
  start: () => { model.running = true; record('connection', 'info', '已启动任务执行。'); render(); say('执行已启动', true) },
  stop: () => openDialog('停止执行？', '<p class="muted">停止领取新任务，已接受的任务会先完成。</p>', button('close', '取消') + button('confirm-stop', '停止执行', 'primary')),
  'confirm-stop': () => {
    dialog.close()
    if (tasksRunning()) { model.stopPending = true; render(); say('等待当前任务结束后停止执行', true); return }
    model.running = false; record('connection', 'info', '已停止任务执行。'); render()
  },
  'acquire-desktop': () => {
    const serial = model.activeTasks.find(task => task.lane === 'serial')
    serial.desktopLocked = true
    serial.startedAt = Date.now()
    render()
  },
  settle: lane => {
    const task = model.activeTasks.find(item => item.lane === lane)
    if (task.lane === 'parallel' || task.desktopLocked) model.lastTask = { name: task.name, status: '执行成功', finishedAt: Date.now() }
    model.activeTasks = model.activeTasks.filter(item => item !== task)
    if (model.stopPending && !tasksRunning()) { model.running = false; model.stopPending = false; record('connection', 'info', '当前任务已结束，已停止执行。') }
    if (model.job?.phase === 'waiting' && !tasksRunning()) advanceJob(model.job)
    else { render(); say('任务已结束') }
  },
  'retry-catalog': () => { model.catalogError = false; render(); say('插件中心已更新', true) },
  'runtime-update': runtimeDialog, 'check-update': checkUpdates,
  'retry-update': () => { const oldJob = model.job; model.job = null; startJob(oldJob) },
  'cancel-update': () => { model.deferred.add(model.job.id ?? 'runtime'); model.job = null; render(); say('已取消本次等待', true) },
  'toggle-auto': id => {
    const key = id === 'runtime' ? 'autoRuntime' : 'autoPlugins'
    model[key] = !model[key]
    if (!model[key] && model.job?.automatic && model.job.kind === id && model.job.phase === 'waiting') model.job = null
    say(model[key] ? '已开启自动升级' : '已关闭自动升级', true)
    if (model[key]) queueAutomaticUpdate()
    render()
  },
  'online-plugin': id => {
    const item = catalog.find(entry => entry.id === id)
    pluginDialog({ ...item, version: catalogVersion(item) }, 'online')
  },
  'offline-import': () => openDialog('导入离线 ZIP', `<p class="muted">选择第一方签名的 <span class="mono">.aidplugin.zip</span>。演示仅识别文件名，也可直接使用示例包。</p><div class="field"><label for="zip">插件安装包</label><input id="zip" type="file" accept=".zip"><p id="zip-error" class="form-error" role="alert" hidden></p></div>`, button('close', '取消') + button('sample-zip', '使用示例包', 'primary')),
  'sample-zip': () => pluginDialog(catalog[2], 'offline'),
  'manage-plugin': id => {
    const item = catalog.find(entry => entry.id === id)
    const local = model.plugins[id]
    openDialog(`管理 ${item.name}`, `<p class="muted">本机版本 ${html(local.version)} · ${local.enabled ? '已启用' : '已停用'}${local.enabled && item.needsLogin ? '。请在本机登录企业微信。' : '。'}</p>`, button('close', '关闭') + button('uninstall-plugin', '卸载', 'danger', `data-id="${id}"`) + button('toggle-plugin', local.enabled ? '停用插件' : '启用插件', 'primary', `data-id="${id}"`))
  },
  'toggle-plugin': id => {
    dialog.close()
    model.plugins[id].enabled = !model.plugins[id].enabled
    record('plugin', 'info', `${catalog.find(item => item.id === id).name} ${model.plugins[id].enabled ? '已启用' : '已停用'}。`)
    render()
  },
  'uninstall-plugin': id => openDialog('确认卸载插件？', '<p class="muted">该插件将从本机移除，已有任务记录会保留。</p>', button('close', '取消') + button('confirm-uninstall', '确认卸载', 'danger', `data-id="${id}"`)),
  'confirm-uninstall': id => { dialog.close(); delete model.plugins[id]; record('plugin', 'info', `${catalog.find(item => item.id === id).name} 已卸载。`); render() },
  export: () => {
    const text = ['Runtime 交互原型 · 演示日志', ...filteredEvents().map(event => `${formatTime(event.time, true)}  ${labels[event.type]}  ${event.message}`)].join('\n')
    const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url; link.download = 'runtime-demo-log.txt'; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1500)
    say('演示日志已导出', true)
  },
}

document.addEventListener('click', event => {
  const target = event.target.closest('button[data-action],button[data-page]')
  if (!target || target.disabled) return
  if (target.dataset.page) go(target.dataset.page)
  else actions[target.dataset.action]?.(target.dataset.id)
})

document.addEventListener('keydown', event => {
  if (event.target.getAttribute('role') !== 'tab' || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const next = event.key === 'Home' ? 'installed' : event.key === 'End' ? 'catalog' : model.pluginTab === 'installed' ? 'catalog' : 'installed'
  actions.tab(next)
})

document.addEventListener('change', event => {
  const { id, value, files } = event.target
  if (id === 'log-range' || id === 'log-type') { model[id === 'log-range' ? 'logRange' : 'logType'] = value; render() }
  if (id !== 'zip' || !files?.length) return
  const match = /^(boss|wecom|weixin)-(\d+\.\d+\.\d+(?:-[a-z0-9.]+)?)\.aidplugin\.zip$/i.exec(files[0].name)
  if (!match) {
    const error = document.querySelector('#zip-error')
    error.textContent = '该文件名与演示中的第一方插件包格式不符。'
    error.hidden = false
    return
  }
  const item = catalog.find(entry => entry.id === match[1].toLowerCase())
  pluginDialog({ ...item, version: match[2] }, 'offline')
})

dialog.addEventListener('submit', event => {
  event.preventDefault()
  const values = new FormData(event.target)
  const showError = message => {
    const error = dialog.querySelector('#pair-error')
    error.textContent = message
    error.hidden = false
  }
  const enteredServer = values.get('server')?.trim() ?? model.server
  const server = URL.canParse(enteredServer) ? new URL(enteredServer) : null
  if (!server || !['http:', 'https:'].includes(server.protocol) || server.username || server.password || server.pathname !== '/' || server.search || server.hash) {
    showError('请输入有效的 HTTP(S) 服务器地址，可包含端口。')
    return
  }
  if (event.target.id === 'server-form') {
    model.server = server.origin
    dialog.close()
    render()
    say('服务器地址已保存', true)
    return
  }
  const device = values.get('device').trim()
  if (!device || !values.get('pin').trim()) {
    showError('请填写设备名称和一次性配对码。')
    return
  }
  model.server = server.origin
  model.device = device
  model.connection = 'online'
  model.running = true
  model.lastTask = null
  dialog.close()
  record('connection', 'info', '设备已配对并连接企业服务。')
  go('connection')
  say('设备已配对', true)
})

scenarioControl.addEventListener('change', () => reset(scenarioControl.value))
themeControl.addEventListener('change', () => { document.documentElement.dataset.theme = themeControl.value })
previewMode.addEventListener('click', () => {
  model.desktopPreview = !model.desktopPreview
  model.runtimeMinimized = false
  render()
})
minimizeRuntime.addEventListener('click', () => {
  model.runtimeMinimized = true
  render()
  restoreRuntime.focus()
})
restoreRuntime.addEventListener('click', () => {
  model.runtimeMinimized = !model.runtimeMinimized
  render()
  if (!model.runtimeMinimized) minimizeRuntime.focus()
})
fullscreenControl.hidden = !document.fullscreenEnabled
fullscreenControl.addEventListener('click', async () => {
  model.desktopPreview = true
  render()
  try {
    await desktopStage.requestFullscreen()
  } catch {
    say('当前浏览器无法启用全屏预览。', true)
  }
})
exitFullscreen.addEventListener('click', () => { document.exitFullscreen().catch(() => say('按 Esc 退出全屏。', true)) })
document.addEventListener('fullscreenchange', () => { exitFullscreen.hidden = document.fullscreenElement !== desktopStage })
scenarioControl.value = 'online'
themeControl.value = 'system'
reset('online')
