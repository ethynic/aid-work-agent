<template>
  <section class="workspace-page runtime-page" :class="{ 'runtime-page-section': inShell }" :aria-labelledby="props.section === 'logs' ? undefined : 'runtime-title'">
    <div v-if="!inShell" class="page-kicker">RUNTIME</div>
    <div v-if="inShell && (showConnection || showPlugins || showSettings)" class="console-heading">
      <div><h1 id="runtime-title">{{ pageTitle }}</h1><p>{{ props.section && pageDescriptions[props.section] }}</p></div>
      <button v-if="showConnection" type="button" class="console-button" @click="emit('navigate', 'settings')">服务器设置</button>
      <button v-if="showPlugins && controller.supportsPlugins" type="button" class="console-button" :disabled="cannotAct || !view.plugins" @click="controller.importPackage()">导入离线 ZIP</button>
    </div>
    <div v-else-if="!inShell" class="home-heading">
      <div><h1 id="runtime-title">{{ pageTitle }}</h1><p v-if="showConnection">{{ controller.automaticConnection ? '在网页安排任务，由这台电脑执行。' : '连接企业服务并管理本机第一方插件。' }}</p></div>
      <button v-if="showConnection && !controller.automaticConnection" type="button" class="runtime-secondary" :disabled="view.connecting || view.busy || recovery.busy" @click="controller.connect()">{{ view.connecting ? '连接中…' : view.connected ? '重新连接管理服务' : '连接管理服务' }}</button>
      <button v-if="showConnection && controller.automaticConnection" type="button" class="runtime-secondary" :aria-expanded="inShell ? undefined : logsVisible" @click="toggleLogs">{{ logsVisible ? '收起日志' : '查看日志' }}</button>
    </div>

    <div v-if="view.error" class="inline-notice error" role="alert">{{ view.error }} <button v-if="view.retryAvailable" type="button" class="status-action" :disabled="view.busy || recovery.busy" @click="controller.retry()">查询原请求结果</button><button v-if="controller.supportsRecovery && !controller.automaticConnection" type="button" class="status-action" @click="showRecovery">查看连接处理步骤</button></div>
    <div v-else-if="!controller.automaticConnection && view.state?.state === 'blocked'" class="inline-notice error" role="alert">{{ view.state.blocked_reason || '本机管理状态异常，请按下方步骤处理。' }}<button v-if="controller.supportsRecovery && !controller.automaticConnection" type="button" class="status-action" @click="showRecovery">查看连接处理步骤</button></div>
    <!-- Background refresh retains the current content and focus. -->

    <div v-if="!controller.automaticConnection && view.connected && view.stateDirty && !view.refreshing && view.error" class="inline-notice warning" role="status">设备状态未能完整读取，请按连接处理步骤检查。<button v-if="controller.supportsRecovery && !controller.automaticConnection" type="button" class="status-action" @click="showRecovery">查看连接处理步骤</button></div>

    <!-- A single Host session projection stays actionable across all Runtime tabs. -->
    <Teleport defer :to="inShell && showConnection ? '#runtime-screen-in-page' : '#runtime-screen-notice'" :disabled="!inShell">
      <section v-if="inShell && view.state?.screen" class="console-card console-card-content console-screen console-screen-active" aria-labelledby="runtime-screen-live-title">
        <div class="console-screen-info">
          <div class="console-cluster"><h2 id="runtime-screen-live-title">桌面实时画面</h2><span class="console-pill" data-tone="warn" role="status">{{ screenStateLabel }}</span></div>
          <p>{{ screenDescription }}</p>
          <p v-if="view.state.screen.state === 'connecting'" class="runtime-muted">若网页无法连接，请在 Windows 防火墙提示中允许 Runtime 访问网络。</p>
          <p v-else-if="view.state.screen.started_at != null" class="runtime-muted">开始于 <time class="console-mono" :datetime="new Date(view.state.screen.started_at).toISOString()">{{ executionTime(view.state.screen.started_at) }}</time>{{ screenElapsed }}</p>
          <p v-if="view.state.screen.degraded && view.state.screen.state !== 'streaming'" class="runtime-muted">本机正在执行任务，已降低画质。</p>
        </div>
        <button type="button" class="console-button console-button-danger" :disabled="view.busy || recovery.busy" @click="stopScreen">{{ view.state.screen.state === 'connecting' ? '拒绝' : '停止查看' }}</button>
      </section>
      <section v-else-if="view.state?.screen" :class="['inline-notice', 'runtime-screen-status', view.state.screen.state === 'renewing' ? 'warning' : 'error']" aria-label="桌面实时画面">
        <template v-if="view.state.screen.state === 'connecting'">
          <p role="status">收到远程查看请求，正在建立连接。此时尚未采集画面，拒绝后不会开始。</p>
          <p>若网页无法连接，请在 Windows 防火墙提示中允许 Runtime 访问网络。</p>
          <div class="runtime-actions runtime-screen-actions"><button type="button" class="runtime-secondary" :disabled="view.busy || recovery.busy" @click="stopScreen">拒绝</button></div>
        </template>
        <template v-else>
          <p><span role="status">{{ screenTitle }}</span>{{ screenTiming }}</p>
          <p v-if="view.state.screen.state === 'renewing'">已 {{ view.state.screen.seconds_since_renewal ?? 0 }} 秒没有收到服务器确认，超过 30 秒会自动停止画面。自动停止的只是画面，不会影响这台电脑上的任务。</p>
          <p v-if="view.state.screen.state === 'locked'" role="status">本机已锁屏，解锁后自动恢复。</p>
          <div class="runtime-actions runtime-screen-actions"><button type="button" class="runtime-secondary" :disabled="view.busy || recovery.busy" @click="stopScreen">停止查看</button></div>
        </template>
        <p v-if="view.state.screen.degraded">本机正在执行任务、资源不足，已降低画面画质；任务不受影响。</p>
      </section>
      <div v-else-if="inShell && screenEnded" class="console-card console-card-content runtime-screen-ended">
        <span role="status">远程查看已结束。</span>
        <button type="button" class="console-button" @click="screenEnded = false">知道了</button>
      </div>
    </Teleport>

    <div v-if="inShell" v-show="showConnection" class="console-stack">
      <slot v-if="showConnection" name="connection-update" />
      <section class="console-card runtime-connection console-connection" aria-label="连接概览">
        <div class="console-connection-copy">
          <div class="console-connection-marker">
            <span class="console-pill" :data-tone="shellConnection.tone" role="status">{{ shellConnection.label }}</span>
            <button v-if="view.state?.device || connectionFault" type="button" class="console-button console-button-quiet console-connection-toggle" :aria-expanded="recoveryExpanded" aria-controls="runtime-connection-details" @click="recoveryExpanded = !recoveryExpanded">连接详情</button>
          </div>
          <h2 id="connection-summary">{{ view.state?.device?.name || (view.state?.device ? '这台电脑' : firstPairing ? '连接这台电脑' : '连接企业服务') }}</h2>
          <p class="runtime-muted">{{ shellConnection.hint }}</p>
          <dl class="console-server runtime-server-fact"><dt>服务器地址</dt><dd class="console-mono">{{ view.state?.device ? (view.server || '暂不可读取') : pairingServer || '暂不可读取' }}</dd></dl>
          <div v-if="firstPairing || (!online && connectionFault)" class="console-cluster">
            <button v-if="firstPairing" type="button" class="console-button console-button-primary" :disabled="!canPair" @click="togglePairing">连接这台电脑</button>
            <button v-else type="button" class="console-button console-button-primary" :disabled="view.connecting || view.busy || recovery.busy" @click="checkShellConnection">{{ recovery.busy || view.connecting ? '正在检查…' : shellConnection.label === '连接中断' ? '重试连接' : '查看处理方式' }}</button>
            <button v-if="shellConnection.label === '连接中断'" type="button" class="console-button console-button-quiet" @click="emit('navigate', 'logs')">查看日志</button>
          </div>
          <p v-if="recovery.error" class="field-error" role="alert">{{ recovery.error }}</p>
          <p v-if="recovery.diagnosis && (recovery.newDevice || !recovery.diagnosis.service_verified)" class="runtime-muted" role="status">{{ recovery.diagnosis.summary }}</p>
          <div v-if="view.state?.device || connectionFault" v-show="recoveryExpanded" id="runtime-connection-details" class="console-connection-more">
            <dl v-if="view.state?.device" class="console-data-row"><dt>设备编号</dt><dd class="console-mono">{{ view.state.device.device_id }}</dd></dl>
            <p v-if="view.state?.blocked_reason" class="runtime-muted">{{ view.state.blocked_reason }}</p>
            <ol v-if="recovery.diagnosis?.steps.length" class="runtime-recovery-steps"><li v-for="(step, index) in recovery.diagnosis.steps" :key="index">{{ step }}</li></ol>
            <button v-if="connectionFault && !pendingConnection" type="button" class="console-button console-button-quiet" :disabled="!canPair" @click="togglePairing">重新配对</button>
          </div>
        </div>
        <div class="console-connection-visual" role="img" :aria-label="`这台电脑与企业服务${online ? '已连接' : '未连接'}`">
          <div class="console-visual-node"><span class="console-icon console-icon-device" aria-hidden="true"></span><span>这台电脑</span></div>
          <div class="console-visual-link" :class="{ broken: !online }" aria-hidden="true"><span class="console-dot"></span></div>
          <div class="console-visual-node"><span class="console-icon console-icon-server" aria-hidden="true"></span><span>企业服务</span></div>
        </div>
      </section>

      <div id="runtime-screen-in-page" class="console-screen-outlet"></div>

      <section class="console-card console-card-content" aria-labelledby="runtime-execution-title">
        <div class="console-card-head">
          <h2 id="runtime-execution-title">执行状态</h2>
          <button v-if="view.state?.device && view.state.state === 'stopped'" type="button" class="console-button console-button-primary" :disabled="cannotAct" @click="controller.mutate('start')">启动执行</button>
          <button v-if="view.state?.device && ['starting', 'running', 'reconciling', 'draining'].includes(view.state.state)" type="button" class="console-button" :disabled="cannotStop || view.state.state === 'draining'" @click="controller.mutate('stop')">停止执行</button>
        </div>
        <div class="console-task-grid">
          <div class="console-task-detail">
            <div class="console-task-head"><h3>当前任务</h3><span class="console-pill" :data-tone="executionStatus.tone" role="status">{{ executionStatus.label }}</span></div>
            <ul v-if="view.execution?.active.length" class="console-task-list" aria-label="当前本机工具调用">
              <li v-for="item in view.execution.active" :key="item.invocation_id">
                <strong>{{ item.tool_name }}</strong>
                <p class="runtime-muted">{{ item.parallel ? '并行' : '串行' }}<template v-if="item.desktop_phase"> · {{ desktopPhaseLabels[item.desktop_phase] }}</template><template v-if="item.desktop_phase !== 'waiting'"> · 开始于 <time class="console-mono" :datetime="new Date(item.started_at).toISOString()">{{ executionTime(item.started_at) }}</time></template></p>
              </li>
            </ul>
            <p v-if="executionStatus.hint" class="runtime-muted">{{ executionStatus.hint }}</p>
          </div>
          <div class="console-task-detail">
            <div class="console-task-head"><h3>最近一次执行</h3><span v-if="view.execution?.recent" class="console-pill" :data-tone="resultTone[view.execution.recent.status]">{{ executionResults[view.execution.recent.status] }}</span></div>
            <template v-if="view.execution?.recent">
              <strong>{{ view.execution.recent.tool_name }}</strong>
              <p class="runtime-muted">结束于 <time class="console-mono" :datetime="new Date(view.execution.recent.finished_at).toISOString()">{{ executionTime(view.execution.recent.finished_at, true) }}</time></p>
            </template>
            <p v-else class="runtime-muted">{{ view.state?.device && !view.execution ? '执行详情暂不可用。' : '暂无执行记录。' }}</p>
          </div>
        </div>
      </section>

      <section v-if="!view.state?.screen" class="console-card console-card-content console-screen" aria-labelledby="runtime-screen-title">
        <div class="console-screen-info"><div class="console-cluster"><h2 id="runtime-screen-title">桌面实时画面</h2><span class="console-pill">{{ view.state ? '未在查看' : '状态待确认' }}</span></div>
          <p class="runtime-muted">{{ view.connected && view.state ? '当前没有远程查看会话。' : '正在确认本机查看状态。' }}在企业网页的「连接中心 → 连接电脑」找到这台电脑，点击「实时画面」。</p>
        </div>
      </section>

      <div class="console-home-lower">
        <section class="console-card console-card-content" aria-labelledby="runtime-plugin-summary-title">
          <div class="console-card-head"><h2 id="runtime-plugin-summary-title">插件状态</h2><button type="button" class="console-button console-button-quiet" @click="emit('navigate', 'plugins')">管理插件 →</button></div>
          <ul v-if="view.plugins?.plugins.length" class="console-summary-list">
            <li v-for="{ plugin, presentation } in installedRows" :key="plugin.installation_id" class="console-data-row"><strong>{{ presentation.name }}</strong><span class="console-pill" :data-tone="plugin.enabled ? plugin.ready ? 'good' : 'warn' : undefined">{{ pluginBadge(plugin) }}</span></li>
          </ul>
          <p v-else class="runtime-muted">{{ view.plugins ? '尚未安装插件。' : '暂未读取到插件状态。' }}</p>
        </section>
        <section class="console-card console-card-content" aria-labelledby="runtime-activity-title">
          <div class="console-card-head"><h2 id="runtime-activity-title">最近活动</h2><button type="button" class="console-button console-button-quiet" @click="emit('navigate', 'logs')">查看日志 →</button></div>
          <ul v-if="recentActivity.length" class="console-summary-list">
            <li v-for="(entry, index) in recentActivity" :key="`${entry.at}-${index}`" class="console-data-row"><span>{{ entry.summary }}</span><time class="console-mono runtime-muted" :datetime="entry.at">{{ executionTime(Date.parse(entry.at)) }}</time></li>
          </ul>
          <p v-else class="runtime-muted">{{ activityStatus }}</p>
        </section>
      </div>
    </div>

    <section v-if="!inShell && controller.automaticConnection && !firstPairing" v-show="showConnection" class="runtime-panel runtime-connection" aria-labelledby="connection-summary">
      <div class="runtime-connection-header">
        <div class="runtime-connection-heading">
          <div class="runtime-connection-title"><h2 id="connection-summary">{{ connectionTitle }}</h2><span v-if="view.state?.device" class="runtime-device-name">{{ view.state.device.name || '这台电脑' }}</span></div>
          <p class="runtime-muted">{{ connectionHint }}</p>
          <p v-if="inShell && view.state?.device" class="runtime-muted runtime-server-fact">服务器 {{ view.server || '暂不可读取' }}</p>
        </div>
        <div class="runtime-actions runtime-connection-actions">
          <span class="runtime-connection-badge" role="status" :class="{ ready: online }">{{ online ? '已连接' : connectionStatus }}</span>
          <button v-if="connectionFault" type="button" class="runtime-secondary" :disabled="view.connecting || view.busy || recovery.busy" @click="retryConnection">{{ recovery.busy || view.connecting ? '正在检查…' : '重试连接' }}</button>
          <button v-if="connectionFault" type="button" class="runtime-secondary" :disabled="recovery.busy || view.busy" @click="togglePairing">{{ pairExpanded ? '取消重新配对' : '重新配对' }}</button>
          <button v-if="view.state?.device && view.state.state === 'stopped'" type="button" class="primary-button runtime-primary" :disabled="cannotAct" @click="controller.mutate('start')">启动执行</button>
          <button v-if="view.state?.device && ['starting', 'running', 'reconciling'].includes(view.state.state)" type="button" class="runtime-secondary" :disabled="cannotStop" @click="controller.mutate('stop')">停止执行</button>
        </div>
      </div>
      <p v-if="recovery.error" class="field-error" role="alert">{{ recovery.error }}</p>
      <p v-if="recovery.newDevice && recovery.diagnosis?.service_verified" class="runtime-muted" role="status">{{ recovery.diagnosis.summary }}</p>
      <p v-if="recovery.diagnosis && !recovery.diagnosis.service_verified" class="runtime-muted">{{ recovery.diagnosis.summary }}</p>
      <details v-if="view.state" class="runtime-details"><summary>连接详情</summary>
        <dl class="runtime-connection-facts">
          <div v-if="!inShell && props.port.connectionInfo" class="runtime-server-fact"><dt>服务器地址</dt><dd>{{ view.server || '暂不可读取' }}</dd></div>
          <div><dt>服务连接</dt><dd>{{ connectionLabels[view.state.connection] }}</dd></div>
          <div v-if="view.state.device"><dt>设备编号</dt><dd class="runtime-device-id">{{ view.state.device.device_id }}</dd></div>
          <div><dt>执行状态</dt><dd>{{ stateLabels[view.state.state] }}</dd></div>
        </dl>
        <p v-if="view.state.blocked_reason" class="runtime-muted">{{ view.state.blocked_reason }}</p>
        <div class="runtime-connection-footer">
          <p class="runtime-muted">关闭窗口后仍在后台运行；需要退出时，请使用托盘菜单。</p>
          <button v-if="inShell" type="button" class="runtime-secondary" @click="emit('navigate', 'settings')">服务器设置</button>
          <button v-else type="button" class="runtime-secondary" :disabled="recovery.busy || view.busy || view.connecting" @click="togglePairing">{{ pairExpanded ? '收起配对设置' : '更换服务器 / 重新配对' }}</button>
        </div>
      </details>
    </section>

    <section v-if="controller.supportsRecovery && !controller.automaticConnection" v-show="showConnection" ref="recoveryPanel" class="runtime-panel" aria-labelledby="recovery-title" aria-live="polite" tabindex="-1">
      <div class="runtime-section-heading"><h2 id="recovery-title">{{ controller.automaticConnection ? '连接状态' : '连接检查与恢复' }}</h2><button v-if="!controller.automaticConnection && !recoveryDetailsVisible" type="button" class="status-action" @click="showRecovery">查看处理步骤</button><button type="button" class="runtime-secondary" :disabled="recovery.busy || view.busy" @click="controller.diagnoseConnection()">{{ recovery.busy ? '正在检查…' : controller.automaticConnection ? '检查连接' : '检查连接并给出处理方式' }}</button></div>
      <div v-if="recoveryDetailsVisible">
      <p v-if="controller.automaticConnection" class="runtime-muted">有效配置自动复用；重新配对会自动切换新连接。旧版本历史状态不影响本次连接。</p>
      <p v-else class="runtime-muted">先检查本机配置与服务器连接；确认修复时再核对旧执行资源。检查不领取任务。只关闭窗口会保留后台；托盘中的“退出”才会退出客户端。</p>
      <div v-if="!recovery.diagnosis && !controller.automaticConnection" class="inline-notice warning" role="status">
        <p>{{ recovery.busy ? '正在检查本机配置、凭据与服务器连接。处理步骤仍可查看，完成后会显示可用的修复方式。' : '先点击上方“检查连接并给出处理方式”。客户端会判断能否保留原配对修复，或需要使用新配对码建立连接。' }}</p>
        <ol class="runtime-recovery-steps"><li>原设备身份和历史记录会保留。故障状态下显示不出设备信息，不代表原配对已经失效。</li><li>检查完成后，优先选择“保留原配对，修复管理连接”；只有原配置或凭据无法恢复时才重新配置。</li><li>如提示需要重启，先点击“登记重启恢复”，登记成功后正常重启 Windows，再继续处理。</li></ol>
      </div>
      <p v-else-if="recovery.busy" class="runtime-muted" role="status">正在检查或恢复，请等待当前结果。下方保留上次检查的步骤，恢复按钮暂时不可重复提交。</p>
      <p v-if="recovery.error" class="field-error" role="alert">{{ recovery.error }}</p>
      <template v-if="recovery.diagnosis">
        <p :class="['inline-notice', recovery.diagnosis.service_verified ? 'success' : 'warning']">{{ recovery.diagnosis.summary }}<template v-if="!controller.automaticConnection">（{{ recovery.diagnosis.category }}）</template></p>
        <p v-if="recovery.diagnosis.service_verified" class="runtime-muted">服务器连接已验证。BOSS插件需安装、登录并就绪。</p>
        <ol class="runtime-recovery-steps"><li v-for="(step, index) in recovery.diagnosis.steps" :key="index">{{ step }}</li></ol>
        <div v-if="!controller.automaticConnection" class="runtime-actions">
          <button v-if="recovery.diagnosis.can_preserve" type="button" class="runtime-secondary" :disabled="recovery.busy || view.busy" @click="recoveryMode = 'preserve'; recoveryConfirmed = false">保留原配对，修复管理连接</button>
          <button v-if="recovery.diagnosis.can_reconfigure" type="button" class="runtime-secondary" :disabled="recovery.busy || view.busy" @click="recoveryMode = 'new_device'; recoveryConfirmed = false">重新配置连接</button>
          <button v-if="controller.supportsRegistration && recovery.registered" type="button" class="primary-button runtime-primary" :disabled="recovery.busy || view.busy" @click="controller.reconfigureConnection({ mode: 'continue_registration', confirmed: true })">完成连接配置</button>
          <button v-if="recovery.diagnosis.requires_reboot || recovery.diagnosis.category === 'EXECUTION_ACTIVE'" type="button" class="runtime-secondary" :disabled="recovery.busy || view.busy" @click="recoveryMode = 'prepare_reboot'; recoveryConfirmed = false">登记重启恢复</button>
        </div>
      </template>
      <form v-if="recoveryMode" class="runtime-pair-form runtime-recovery-form" @submit.prevent="recoverConnection">
        <h3>{{ recoveryMode === 'preserve' ? '修复原设备' : recoveryMode === 'new_device' ? '建立新设备连接' : '登记重启恢复' }}</h3>
        <p class="runtime-muted">{{ recoveryMode === 'preserve' ? '保留设备编号、配对和插件，仅归档异常管理记录。旧任务记录保留，未确认的旧任务仍需核对。' : recoveryMode === 'new_device' ? '使用新配对码注册新设备，名称可以沿用。旧资料保留，无需查找密钥或备份；网页选择更换旧设备生成的码，可在新连接完成后注销指定旧设备。旧任务不会转移。' : '登记旧执行资源的重启核验信息，保留任务记录和已经保存的新凭据。完成登记后，请正常重启Windows；重新打开客户端，继续完成连接配置，无需再次输入配对码。' }}</p>
        <template v-if="recoveryMode === 'new_device'">
          <div class="field"><label for="recovery-server">企业服务地址</label><input id="recovery-server" v-model.trim="recoveryForm.server" type="url" required autocomplete="url" placeholder="https://企业服务地址" :disabled="recovery.busy"></div>
          <div class="field"><label for="recovery-name">设备名称</label><input id="recovery-name" v-model.trim="recoveryForm.device_name" required maxlength="100" autocomplete="off" :disabled="recovery.busy"></div>
          <div class="field"><label for="recovery-code">新的配对码</label><input id="recovery-code" v-model.trim="recoveryForm.pairing_code" required type="password" maxlength="128" autocomplete="off" :disabled="recovery.busy"></div>
        </template>
        <label class="runtime-confirm"><input v-model="recoveryConfirmed" type="checkbox" :disabled="recovery.busy">我已了解上述处理方式，确认继续</label>
        <div class="runtime-actions"><button type="submit" class="primary-button runtime-primary" :disabled="!recoveryConfirmed || recovery.busy || view.busy">{{ recovery.busy ? '处理中…' : '确认处理' }}</button><button type="button" class="runtime-secondary" :disabled="recovery.busy" @click="recoveryMode = ''; recoveryForm.pairing_code = ''">取消</button></div>
      </form>
      </div>
    </section>

    <section v-if="!controller.automaticConnection" v-show="showConnection" class="runtime-panel" aria-labelledby="connection-title">
      <div class="runtime-section-heading"><h2 id="connection-title">设备连接</h2><button type="button" class="status-action" :disabled="!view.connected || recovery.busy || view.busy" @click="controller.refresh()">刷新状态</button></div>
      <p v-if="!view.state" class="runtime-muted">{{ view.connected ? '正在读取设备状态…' : '管理连接未建立。' }}</p>
      <template v-else>
        <dl class="runtime-facts">
          <div><dt>执行状态</dt><dd>{{ stateLabels[view.state.state] }}</dd></div>
          <div><dt>服务连接</dt><dd>{{ needsRecovery && view.state.connection === 'unpaired' ? '连接尚未确认' : connectionLabels[view.state.connection] }}</dd></div>
          <div><dt>设备</dt><dd>{{ view.state.device?.name || view.state.device?.device_id || (needsRecovery ? '原配对信息暂不可读，请按上方步骤检查' : '尚未配对') }}</dd></div>
        </dl>
        <div v-if="view.state.state === 'draining'" class="inline-notice warning" role="status">正在停止领取并等待已接受的任务收尾。等待时间较长时可以刷新操作进度。</div>
        <div v-if="view.state.state === 'reconciling' || view.state.state === 'blocked'" class="inline-notice warning" role="status">{{ view.state.blocked_reason || '执行事实需要核对，请保留当前设备身份及执行记录。' }}<button v-if="controller.supportsRecovery && !controller.automaticConnection" type="button" class="status-action" @click="showRecovery">查看连接处理步骤</button></div>
        <div class="runtime-actions">
          <button class="primary-button runtime-primary" type="button" :disabled="cannotAct || view.state.state !== 'stopped' || !view.state.device" @click="controller.mutate('start')">启动执行</button>
          <button class="runtime-secondary" type="button" :disabled="cannotStop || !['starting', 'running', 'reconciling'].includes(view.state.state)" @click="controller.mutate('stop')">停止执行</button>
        </div>
      </template>

    </section>


    <RuntimeDialog v-if="inShell && showConnection && pairExpanded" :title="view.state?.device ? '重新配对' : '连接这台电脑'" title-id="runtime-pair-title" @dismiss="dismissPairing">
      <form ref="pairPanel" class="console-form runtime-pair-panel" @submit.prevent="pair">
        <p class="runtime-muted">使用企业服务设备管理页面生成的一次性配对码。<template v-if="view.state?.device">配对成功后才会切换连接。</template></p>
        <div class="field">
          <label for="runtime-server">{{ view.state?.device ? '待配对服务器' : '服务器地址' }}</label>
          <input id="runtime-server" :value="pairingServer" type="url" class="console-mono" aria-describedby="runtime-pair-server-help" readonly>
          <small id="runtime-pair-server-help" class="runtime-muted">如需修改地址，请前往<button type="button" class="status-action" :disabled="recovery.busy || view.busy" @click="changePairingServer">服务器设置</button>。</small>
        </div>
        <div class="field"><label for="runtime-device-name">设备名称</label><input id="runtime-device-name" v-model.trim="form.device_name" maxlength="100" placeholder="例如办公室电脑" autocomplete="off" required :disabled="!canPair" :autofocus="!view.state?.device"></div>
        <div class="field"><label for="runtime-pairing-code">一次性配对码</label><input id="runtime-pairing-code" v-model.trim="form.pairing_code" type="password" autocomplete="off" required :disabled="!canPair" :autofocus="!!view.state?.device"></div>
        <p v-if="pairFeedback" class="field-error" role="alert">{{ pairFeedback }}</p>
        <div class="console-dialog-actions"><button type="button" class="console-button" :disabled="recovery.busy || view.busy" @click="dismissPairing">取消</button><button type="submit" class="console-button console-button-primary" :disabled="!canSubmitPairing">{{ view.busy || recovery.busy ? '处理中…' : '确认配对' }}</button></div>
      </form>
    </RuntimeDialog>

      <form v-if="!inShell && showPairForm" v-show="showConnection" ref="pairPanel" class="runtime-pair-form runtime-panel runtime-pair-panel" @submit.prevent="pair">
        <div class="runtime-section-heading"><h3>{{ view.state?.device ? '更换服务器或重新配对' : '首次连接' }}</h3></div>
        <p v-if="controller.automaticConnection" class="runtime-muted">{{ firstPairing ? '在网页的设备管理中生成配对码，填入下方即可连接。' : inShell ? '使用目标服务器生成的配对码。配对成功后才会切换当前连接。' : '请填写目标服务器地址和该服务器生成的配对码。确认后切换连接，原任务记录保留，不会自动重放。' }}</p>
        <p v-else class="runtime-muted">执行运行时，临时网络中断会自动重试；已停止需启动执行，待核对或已阻断需处理对应原因。配对会生成新的设备编号，名称可沿用；完成后需在网页中选定新设备。配对前需停止执行，未确认的旧任务仍保留在原设备。</p>
        <div class="field"><label for="runtime-server">服务地址</label><input id="runtime-server" ref="pairServer" v-model.trim="form.server" type="url" placeholder="https://企业服务地址" autocomplete="url" required :disabled="!canPair"></div>
        <div class="field"><label for="runtime-device-name">设备名称</label><input id="runtime-device-name" v-model.trim="form.device_name" maxlength="100" placeholder="例如 办公室电脑" autocomplete="off" required :disabled="!canPair"></div>
        <div class="field"><label for="runtime-pairing-code">一次性配对码</label><input id="runtime-pairing-code" ref="pairCode" v-model.trim="form.pairing_code" type="password" autocomplete="off" placeholder="输入网页生成的配对码" required :disabled="!canPair"></div>
        <div class="runtime-actions"><button type="submit" class="primary-button runtime-primary" :disabled="!canSubmitPairing">{{ view.busy || (inShell && recovery.busy) ? '处理中…' : '确认配对' }}</button><button v-if="controller.automaticConnection && pairExpanded" type="button" class="runtime-secondary" :disabled="recovery.busy || view.busy" @click="togglePairing">取消</button></div>
      </form>

    <div v-if="inShell" v-show="showPlugins" class="console-stack">
      <div class="console-switcher" role="tablist" aria-label="插件来源" @keydown="movePluginTab">
        <button id="runtime-installed-tab" type="button" role="tab" aria-controls="runtime-installed-panel" :aria-selected="pluginPage === 'installed'" :tabindex="pluginPage === 'installed' ? 0 : -1" @click="pluginPage = 'installed'">已安装<template v-if="view.plugins"> · {{ view.plugins.plugins.length }}</template></button>
        <button id="runtime-center-tab" type="button" role="tab" aria-controls="runtime-center-panel" :aria-selected="pluginPage === 'center'" :tabindex="pluginPage === 'center' ? 0 : -1" @click="showPluginCenter">插件中心</button>
      </div>
      <section v-show="pluginPage === 'installed'" id="runtime-installed-panel" class="console-card" role="tabpanel" aria-labelledby="runtime-installed-tab">
        <div v-if="!view.plugins || !view.plugins.plugins.length" class="console-empty">
          <p>{{ view.plugins ? '尚未安装插件。' : view.refreshing ? '正在读取插件列表…' : '暂时无法读取插件列表。' }}</p>
          <button type="button" class="console-button console-button-quiet" @click="showPluginCenter">浏览插件中心</button>
        </div>
        <ul v-else class="console-plugin-rows">
          <li v-for="{ plugin, presentation } in installedRows" :key="plugin.installation_id" class="console-plugin-row">
            <div class="console-plugin-info"><span class="console-plugin-icon" aria-hidden="true">{{ presentation.icon }}</span><div><h3>{{ presentation.name }}</h3><p v-if="presentation.description" class="runtime-muted">{{ presentation.description }}</p><p v-if="plugin.reason" class="runtime-muted">{{ plugin.reason }}</p></div></div>
            <div class="console-plugin-state"><span class="console-pill" :data-tone="plugin.enabled ? plugin.ready ? 'good' : 'warn' : undefined">{{ pluginBadge(plugin) }}</span><small class="console-mono runtime-muted">本机 {{ plugin.version || '版本未知' }}</small></div>
            <div class="console-cluster console-plugin-actions">
              <button v-if="availableUpgrade(plugin.plugin_id)" type="button" class="console-button console-button-primary" :disabled="releaseState?.busy || cannotAct" @click="upgradePlugin = plugin.plugin_id">升级</button>
              <button type="button" class="console-button" :aria-label="`管理 ${presentation.name}`" @click="managePlugin = plugin.installation_id">管理</button>
            </div>
          </li>
        </ul>
        <p v-if="view.selectionLabel" class="console-card-content runtime-muted">已选择：{{ view.selectionLabel }}</p>
      </section>
      <div v-show="pluginPage === 'center'" id="runtime-center-panel" role="tabpanel" aria-labelledby="runtime-center-tab"><slot v-if="showPlugins && pluginPage === 'center'" name="plugin-center" :plugins="view.plugins?.plugins" /></div>
    </div>
    <RuntimeDialog v-if="showPlugins && managedPlugin" :title="`管理 ${installedPresentation(managedPlugin).name}`" title-id="runtime-manage-plugin-title" @dismiss="closePluginManagement">
      <template v-if="confirmRemoval === managedPlugin.installation_id">
        <p class="runtime-muted">确认卸载 {{ installedPresentation(managedPlugin).name }}？执行记录和未确认结果会保留。</p>
        <div class="console-dialog-actions"><button type="button" class="console-button" @click="confirmRemoval = ''">取消</button><button type="button" class="console-button console-button-danger" :disabled="cannotAct || !view.plugins" @click="uninstall(managedPlugin.installation_id)">确认卸载</button></div>
      </template>
      <template v-else>
        <div class="console-cluster"><span class="console-pill" :data-tone="managedPlugin.enabled ? managedPlugin.ready ? 'good' : 'warn' : undefined">{{ pluginBadge(managedPlugin) }}</span><span class="runtime-muted">本机 {{ managedPlugin.version || '版本未知' }}</span></div>
        <p v-if="managedPlugin.reason" class="runtime-muted">{{ managedPlugin.reason }}</p>
        <div class="console-dialog-actions">
          <button type="button" class="console-button" autofocus @click="closePluginManagement">关闭</button>
          <button type="button" class="console-button" :disabled="cannotAct || !view.plugins" @click="toggleManagedPlugin">{{ managedPlugin.enabled ? '停用' : '启用' }}</button>
          <button type="button" class="console-button console-button-danger" :disabled="cannotAct || !view.plugins" @click="confirmRemoval = managedPlugin.installation_id">卸载</button>
        </div>
      </template>
    </RuntimeDialog>
    <RuntimeDialog v-if="showPlugins && upgradeCandidate" :title="`升级 ${upgradePluginName}`" title-id="runtime-upgrade-plugin-title" @dismiss="upgradePlugin = ''">
      <p class="runtime-muted">本机 {{ upgradeCandidate.installedVersion }} → 目标 {{ upgradeCandidate.version }}。升级会保留当前启用状态。</p>
      <div class="console-dialog-actions"><button type="button" class="console-button" autofocus @click="upgradePlugin = ''">取消</button><button type="button" class="console-button console-button-primary" :disabled="releaseState?.busy || cannotAct" @click="confirmPluginUpgrade">确认升级</button></div>
    </RuntimeDialog>

    <section v-if="!inShell" class="runtime-panel" aria-labelledby="plugins-title">
      <div class="runtime-section-heading"><h2 id="plugins-title">{{ inShell ? '已安装插件' : '插件' }}</h2><button v-if="!inShell && controller.supportsPlugins" type="button" class="primary-button runtime-primary" :disabled="cannotAct || !view.plugins" @click="controller.importPackage()">安装 / 升级离线包</button></div>
      <p v-if="!controller.supportsPlugins" class="runtime-muted">{{ needsRecovery ? (inShell ? '暂时无法读取插件，原安装资料会保留。请在连接页检查。' : '当前故障状态下暂不读取插件列表，原安装资料会保留。先按上方连接处理步骤恢复。') : '当前 Runtime 尚未提供第一方插件管理能力。' }}</p>
      <p v-else class="runtime-muted">{{ controller.automaticConnection ? '安装插件后，即可在网页使用对应的本机工具。' : '选择已签名的兼容离线包，可安装、重装或回退。就绪状态为最近检查结果。' }}</p>
      <p v-if="view.selectionLabel" class="runtime-muted">已选择：{{ view.selectionLabel }}</p>
      <p v-if="view.plugins && !view.plugins.plugins.length" class="runtime-empty">尚未安装插件。设备连接与插件安装可分别完成。</p>
      <p v-else-if="controller.supportsPlugins && !view.plugins" class="runtime-muted">{{ view.connected ? (view.refreshing ? '正在读取插件列表…' : '插件列表未能读取，请刷新或按连接处理步骤检查。') : '连接后查看已安装插件。' }}</p>
      <ul v-if="view.plugins" class="runtime-plugin-list">
        <li v-for="{ plugin, presentation } in installedRows" :key="plugin.installation_id">
          <div class="runtime-plugin-info"><div class="runtime-plugin-heading"><h3>{{ presentation.name }}</h3><span class="runtime-muted">{{ plugin.version || '版本未知' }}</span></div><p v-if="plugin.reason" class="runtime-muted">{{ plugin.reason }}</p></div>
          <p class="runtime-plugin-state"><span>{{ plugin.enabled ? '已启用' : '已停用' }}</span><span v-if="plugin.ready || !plugin.reason" :class="plugin.ready ? 'ready' : 'pending'">{{ plugin.ready ? '最近检查：已就绪' : '最近检查：未就绪' }}</span></p>
          <div v-if="controller.supportsPlugins" class="runtime-actions runtime-plugin-actions">
            <button type="button" class="runtime-secondary" :disabled="cannotAct || !view.plugins" @click="controller.mutate(plugin.enabled ? 'plugins.disable' : 'plugins.enable', { installation_id: plugin.installation_id })">{{ plugin.enabled ? '停用' : '启用' }}</button>
            <button type="button" class="runtime-secondary runtime-danger" :disabled="cannotAct || !view.plugins" @click="confirmRemoval = plugin.installation_id">卸载</button>
          </div>
          <div v-if="confirmRemoval === plugin.installation_id" class="inline-notice warning" role="alert">
            确认卸载 {{ presentation.name }}？执行记录和未确认结果会保留。
            <div class="runtime-actions"><button class="runtime-secondary runtime-danger" type="button" :disabled="cannotAct || !view.plugins" @click="uninstall(plugin.installation_id)">确认卸载</button><button class="runtime-secondary" type="button" @click="confirmRemoval = ''">取消</button></div>
          </div>
        </li>
      </ul>
    </section>
    <div v-if="logsVisible" ref="logsPanel" tabindex="-1"><RuntimeLogsPanel :logs="logs" /></div>
    <section v-if="view.operation && (!controller.automaticConnection || view.operation.status !== 'succeeded')" v-show="!showSettings" class="runtime-panel" aria-labelledby="operation-title" aria-live="polite">
      <div class="runtime-section-heading"><h2 id="operation-title">管理操作</h2><button class="status-action" type="button" :disabled="!view.connected" @click="controller.refreshOperation()">刷新进度</button></div>
      <p>{{ operationLabels[view.operation.operation] }} · {{ operationStatusLabels[view.operation.status] }}</p>
      <p v-if="view.operation.message" class="runtime-muted">{{ view.operation.message }}</p>
      <p v-if="view.operation.error" class="field-error" role="alert">{{ view.operation.error }}（代码 {{ view.operation.code }}）</p>
      <p class="runtime-operation-id">操作编号：{{ view.operation.operation_id }}</p>
    </section>
    <div v-if="showSettings" class="console-stack">
      <section class="console-card console-card-content" aria-labelledby="server-settings-title">
        <div class="console-card-head"><h2 id="server-settings-title">服务器设置</h2><button type="button" class="console-button" :disabled="!view.state || !canPair" @click="showServerSettings">修改服务器</button></div>
        <dl class="console-data-row runtime-server-fact"><dt class="runtime-muted">服务器地址</dt><dd class="console-mono">{{ view.state?.device ? (view.server || '暂不可读取') : pairingServer || '暂不可读取' }}</dd></dl>
        <p v-if="serverSaved" class="runtime-muted" role="status">服务器地址已保存。</p>
        <RuntimeDialog v-if="serverSettingsOpen" title="修改服务器" title-id="runtime-edit-server-title" @dismiss="dismissServerSettings">
        <form class="console-form runtime-settings-form" @submit.prevent="applyServerDraft">
          <div class="field">
            <label for="runtime-settings-server">{{ view.state?.device ? '待配对服务器' : '服务器地址' }}</label>
            <input id="runtime-settings-server" v-model.trim="serverInput" type="url" class="console-mono" autocomplete="url" required autofocus :disabled="!canPair">
          </div>
          <p v-if="view.state?.device || !props.port.saveServerPreference" class="runtime-muted">{{ view.state?.device ? '使用目标服务器的配对码，配对成功后才会切换。' : '此地址用于本次运行中的配对。' }}</p>
          <p v-if="serverError" class="field-error" role="alert">{{ serverError }}</p>
          <div class="console-dialog-actions"><button type="button" class="console-button" :disabled="serverSaving" @click="dismissServerSettings">取消</button><button type="submit" class="console-button console-button-primary" :disabled="!canPair">{{ serverSaving ? '保存中…' : view.state?.device ? '继续配对' : '保存地址' }}</button></div>
        </form>
        </RuntimeDialog>
      </section>
      <slot name="settings" />
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { RuntimeController } from './controller'
import type { RuntimeManagementPort, ConnectionRecoveryInput, PluginSummary } from './contracts'
import type { RuntimeLogEntry, RuntimeLogsPort } from './logContracts'
import type { RuntimeReleaseView } from './releaseContracts'
import RuntimeLogsPanel from './RuntimeLogsPanel.vue'
import RuntimeDialog from './RuntimeDialog.vue'
import { resolvePluginPresentation } from './pluginPresentation'

const props = defineProps<{ port: RuntimeManagementPort; logs?: RuntimeLogsPort; section?: 'connection' | 'plugins' | 'settings' | 'logs'; releaseState?: RuntimeReleaseView }>()
const emit = defineEmits<{ navigate: [section: 'connection' | 'plugins' | 'settings' | 'logs']; openCatalog: []; installRelease: [selection: { id: string; version: string }] }>()
const controller = new RuntimeController(props.port)
const view = controller.view
const recovery = controller.recovery
const inShell = computed(() => props.section !== undefined)
const showConnection = computed(() => !inShell.value || props.section === 'connection')
const showPlugins = computed(() => !inShell.value || props.section === 'plugins')
const showSettings = computed(() => props.section === 'settings')
const pluginPage = ref<'installed' | 'center'>('installed')
const pageDescriptions = {
  connection: '管理这台电脑与企业服务的连接和执行状态。',
  plugins: '管理本机插件，或在插件中心安装和升级第一方插件。',
  settings: '管理服务器连接和自动升级偏好。',
  logs: '',
}
const desktopPhaseLabels = { waiting: '等待桌面', holding: '正在使用桌面', reporting: '结果回报中' }
function showPluginCenter() {
  if (pluginPage.value === 'center') return
  pluginPage.value = 'center'
  emit('openCatalog')
}
async function movePluginTab(event: KeyboardEvent) {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const next = event.key === 'Home' ? 'installed' : event.key === 'End' ? 'center' : pluginPage.value === 'installed' ? 'center' : 'installed'
  const tablist = event.currentTarget as HTMLElement
  if (next === 'center') showPluginCenter()
  else pluginPage.value = 'installed'
  await nextTick()
  tablist.querySelector<HTMLElement>('[aria-selected="true"]')?.focus()
}
function pluginBadge(plugin: PluginSummary) { return !plugin.enabled ? '已停用' : plugin.ready ? '已就绪' : '未就绪' }
function installedPresentation(plugin: PluginSummary) { return resolvePluginPresentation(plugin.plugin_id, plugin.display_name) }
const installedRows = computed(() => (view.plugins?.plugins ?? []).map(plugin => ({ plugin, presentation: installedPresentation(plugin) })))
const managePlugin = ref('')
const managedPlugin = computed(() => view.plugins?.plugins.find(plugin => plugin.installation_id === managePlugin.value))
const upgradePlugin = ref('')
function availableUpgrade(id: string) { return props.releaseState?.catalog.find(entry => entry.id === id && entry.action === 'upgrade') }
const upgradeCandidate = computed(() => availableUpgrade(upgradePlugin.value))
const upgradePluginName = computed(() => {
  const id = upgradePlugin.value
  const local = view.plugins?.plugins.find(plugin => plugin.plugin_id === id)
  return resolvePluginPresentation(id, local?.display_name).name
})
function confirmPluginUpgrade() {
  const entry = upgradeCandidate.value
  if (!entry || props.releaseState?.busy || cannotAct.value) return
  upgradePlugin.value = ''
  emit('installRelease', { id: entry.id, version: entry.version })
}
function closePluginManagement() { managePlugin.value = ''; confirmRemoval.value = '' }
async function toggleManagedPlugin() {
  const plugin = managedPlugin.value
  if (!plugin || cannotAct.value) return
  closePluginManagement()
  await controller.mutate(plugin.enabled ? 'plugins.disable' : 'plugins.enable', { installation_id: plugin.installation_id })
}
const pageTitle = computed(() => {
  if (inShell.value) return showSettings.value ? '设置' : showPlugins.value ? '插件' : '连接'
  return controller.automaticConnection ? '连接这台电脑' : '本机执行环境'
})
const recoveryPanel = ref<HTMLElement | null>(null)
const recoveryExpanded = ref(false)
const logsVisible = ref(false)
const logsPanel = ref<HTMLElement | null>(null)
async function toggleLogs() {
  if (inShell.value) { emit('navigate', 'logs'); return }
  logsVisible.value = !logsVisible.value
  if (logsVisible.value) { await nextTick(); logsPanel.value?.scrollIntoView?.({ block: 'start' }); logsPanel.value?.focus({ preventScroll: true }) }
}
const pairExpanded = ref(false)
const pairFeedback = ref('')
const pairPanel = ref<HTMLFormElement | null>(null)
const pairServer = ref<HTMLInputElement | null>(null)
const pairCode = ref<HTMLInputElement | null>(null)
async function focusPairing() {
  await nextTick()
  pairPanel.value?.scrollIntoView?.({ block: 'start' })
  const field = inShell.value ? pairCode.value : pairServer.value
  field?.focus({ preventScroll: true })
}
async function togglePairing() {
  pairExpanded.value = !pairExpanded.value
  if (!pairExpanded.value) {
    form.pairing_code = ''
    if (inShell.value && view.state?.device) form.server = ''
    return
  }
  if (!form.device_name) form.device_name = view.state?.device?.name || ''
  pairFeedback.value = ''
  if (!inShell.value) await focusPairing()
}
function dismissPairing() {
  if (recovery.busy || view.busy || !pairExpanded.value) return
  void togglePairing()
}
function changePairingServer() {
  dismissPairing()
  emit('navigate', 'settings')
}
const logs = computed(() => props.logs)
const online = computed(() => view.state?.connection === 'online' && !['blocked', 'reconciling'].includes(view.state.state))
const pendingConnection = computed(() => ['CONNECTING', 'REGISTRATION_PENDING', 'REGISTRATION_CLEANUP_PENDING'].includes(recovery.diagnosis?.category || ''))
const connectionFault = computed(() => !!recovery.error || !!view.error || ['offline', 'revoked'].includes(view.state?.connection || '') || ['blocked', 'reconciling'].includes(view.state?.state || '') || (!!recovery.diagnosis && !recovery.diagnosis.service_verified && !pendingConnection.value))
const firstPairing = computed(() => !!view.state && !view.state.device && view.state.connection === 'unpaired' && !connectionFault.value && !pendingConnection.value)
const showPairForm = computed(() => controller.automaticConnection ? pairExpanded.value || (!!view.state && !view.state.device && view.state.connection === 'unpaired' && !pendingConnection.value) : !controller.supportsRecovery || view.state?.state === 'stopped')
const connectionStatus = computed(() => connectionFault.value ? '需要处理' : view.connecting || pendingConnection.value || view.state?.connection === 'connecting' ? '连接中' : view.state?.device ? '已暂停' : '未连接')
const connectionTitle = computed(() => online.value ? '已连接企业服务' : connectionFault.value ? '连接需要检查' : view.state?.device ? '设备已配对' : '连接企业服务')
const connectionHint = computed(() => {
  if (online.value) return '保持客户端运行，即可从网页使用这台电脑。'
  if (view.state?.state === 'blocked') return '本机运行状态需要检查，可以查看连接详情或导出日志。'
  if (view.state?.state === 'reconciling') return '上次执行结果需要核对，原记录保留，不会自动重复执行。'
  if (view.state?.connection === 'revoked') return '设备授权已失效，请在网页生成新的配对码。'
  if (connectionFault.value) return '请检查服务地址和网络。运行中的连接会自动重试，原配对仍会保留。'
  if (pendingConnection.value) return '正在完成连接，请稍候，无需再次输入配对码。'
  if (view.state?.device) return '原配对已保留，启动执行即可继续使用。'
  return view.connecting || !view.state ? '正在读取本机连接信息…' : '首次使用只需完成一次配对。'
})
const shellConnection = computed(() => {
  if (online.value) return { label: '已连接', tone: 'good', hint: '这台电脑已连接到企业服务。' }
  if (view.state?.connection === 'offline' && !['blocked', 'reconciling'].includes(view.state.state)) return { label: '连接中断', tone: 'warn', hint: '正在后台重试，已保留这台电脑的配对信息。' }
  if (firstPairing.value) return { label: '尚未配对', hint: '在企业服务的设备管理中生成一次性配对码，然后连接这台电脑。' }
  if (pendingConnection.value || view.connecting || view.state?.connection === 'connecting') return { label: '正在连接', tone: 'warn', hint: connectionHint.value }
  if (connectionFault.value) return { label: '连接需处理', tone: 'bad', hint: connectionHint.value }
  if (view.state?.device) return { label: '已配对', hint: connectionHint.value }
  return { label: '状态待确认', hint: connectionHint.value }
})
async function retryConnection() {
  if (!view.connected) await controller.connect()
  else if (controller.supportsRecovery) await controller.diagnoseConnection()
  else await controller.refresh()
}
async function checkShellConnection() {
  if (shellConnection.value.label !== '连接中断') recoveryExpanded.value = true
  await retryConnection()
}
// 画面横幅的时长按秒走（契约 2.25）；开始时间取自 host-state 的 started_at
const screenNow = ref(Date.now())
const screenEnded = ref(false)
watch(() => view.state, (state, previous) => {
  if (!state || !previous || state.instance_id !== previous.instance_id || state.device?.device_id !== previous.device?.device_id || state.screen) {
    screenEnded.value = false
  } else if (previous.screen) {
    screenEnded.value = true
  }
})
const screenTicker = setInterval(() => { screenNow.value = Date.now() }, 1000)
onUnmounted(() => clearInterval(screenTicker))
const screenTitle = computed(() => view.state?.screen?.degraded ? '正在远程查看本机画面（已降低画质）' : '正在远程查看本机画面')
const screenTiming = computed(() => {
  const startedAt = view.state?.screen?.started_at
  if (!startedAt) return ''
  const seconds = Math.max(0, Math.floor((screenNow.value - startedAt) / 1000))
  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
  return `，自 ${new Date(startedAt).toLocaleTimeString()} 起已观看 ${clock}`
})
const screenStateLabel = computed(() => {
  const screen = view.state?.screen
  if (!screen) return ''
  switch (screen.state) {
    case 'connecting': return '正在建立连接'
    case 'locked': return '本机已锁屏'
    case 'renewing': return '等待服务器确认'
    case 'streaming': return screen.degraded ? '已降低画质' : '正在被远程查看'
  }
})
const screenDescription = computed(() => {
  const screen = view.state?.screen
  if (!screen) return ''
  switch (screen.state) {
    case 'connecting': return '收到远程查看请求，当前尚未采集画面。'
    case 'locked': return '画面暂停，解锁后自动恢复。'
    case 'renewing': return `已 ${screen.seconds_since_renewal ?? 0} 秒未收到确认，满 30 秒后将自动停止查看。`
    case 'streaming': return screen.degraded ? '本机正在执行任务，已降低画质。' : '浏览器正在查看本机桌面画面，仅可观看。'
  }
})
const screenElapsed = computed(() => {
  const at = view.state?.screen?.started_at
  if (at == null) return ''
  const seconds = Math.max(0, Math.floor((screenNow.value - at) / 1000))
  return ` · 已观看 ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
})
async function stopScreen() {
  const sessionId = view.state?.screen?.session_id
  if (sessionId) await controller.stopScreen(sessionId)
}
const needsRecovery = computed(() => !!view.error || view.state?.state === 'blocked' || view.state?.state === 'reconciling' || view.state?.connection === 'revoked')
const recoveryDetailsVisible = computed(() => recoveryExpanded.value || needsRecovery.value || recovery.busy || !!recovery.diagnosis || !!recovery.error)
const recoveryMode = ref<ConnectionRecoveryInput['mode'] | ''>('')
const recoveryConfirmed = ref(false)
const recoveryForm = reactive({ server: '', device_name: '', pairing_code: '' })
const form = reactive({ server: '', device_name: '', pairing_code: '' })
const defaultRuntimeServer = 'https://agent.aidingyi.cn'
const preferredServer = ref(defaultRuntimeServer)
const preferenceLoading = ref(typeof props.port.getServerPreference === 'function')
const serverSaving = ref(false)
const pairingServer = computed(() => form.server || view.server || (view.state?.connection === 'unpaired' && !view.state.device && !preferenceLoading.value ? preferredServer.value : ''))
const serverDraft = ref<string | null>(null)
const serverError = ref('')
const serverSaved = ref(false)
const serverSettingsOpen = ref(false)
const serverInput = computed({
  get: () => serverDraft.value ?? pairingServer.value,
  set: (value: string) => { serverDraft.value = value; serverError.value = '' },
})
function showServerSettings() {
  serverDraft.value = null
  serverError.value = ''
  serverSaved.value = false
  serverSettingsOpen.value = true
}
function dismissServerSettings() {
  if (serverSaving.value) return
  serverDraft.value = null
  serverSettingsOpen.value = false
}
const confirmRemoval = ref('')
const cannotAct = computed(() => !view.connected || view.busy || recovery.busy || view.retryAvailable || view.operation?.status === 'running' || (view.stateDirty && !!view.error))
const cannotStop = computed(() => !view.connected || view.busy || recovery.busy || view.retryAvailable || view.operation?.status === 'running' || (view.stateDirty && !!view.error))
const canPair = computed(() => controller.automaticConnection ? !recovery.busy && !view.busy && !view.connecting && !serverSaving.value && (!inShell.value || !!view.state?.device || !preferenceLoading.value) : !cannotAct.value && view.state?.state === 'stopped')
const canSubmitPairing = computed(() => canPair.value && (!inShell.value || !!pairingServer.value))
const stateLabels = { stopped: '已停止', starting: '启动中', running: '运行中', draining: '收尾中', reconciling: '待核对', blocked: '已阻断' }
const executionStatus = computed(() => {
  const state = view.state
  const active = view.execution?.active ?? []
  if (!state) return { label: '状态待确认', hint: '正在读取本机执行状态。' }
  if (state.state === 'draining') return { label: '正在收尾', tone: 'warn', hint: '已暂停领取新任务，等待当前任务完成。' }
  if (active.length > 1) return { label: `${active.length} 项在途`, tone: 'good' }
  if (active[0]?.desktop_phase === 'waiting') return { label: '等待桌面', tone: 'warn', hint: '取得桌面锁后开始执行。' }
  if (active[0]?.desktop_phase === 'reporting') return { label: '结果回报中', tone: 'warn' }
  if (active.length) return { label: '执行中', tone: 'good' }
  if (!state.device && state.connection === 'unpaired') return { label: '待配对', hint: '连接企业服务后即可领取任务。' }
  if (['blocked', 'reconciling'].includes(state.state)) return { label: stateLabels[state.state], tone: 'warn', hint: '请查看连接处理方式。' }
  if (state.state === 'stopped') return { label: '执行已停止', hint: '启动执行后可继续领取任务。' }
  if (state.state === 'starting') return { label: '启动中', tone: 'warn', hint: '正在准备本机执行环境。' }
  if (state.connection !== 'online') return { label: '等待连接', tone: 'warn', hint: '恢复连接后可继续领取任务。' }
  if (!view.execution) return { label: stateLabels[state.state], hint: '执行详情暂不可用。' }
  return { label: '等待任务', tone: 'good', hint: '设备可领取新的企业任务。' }
})
const executionResults = { succeeded: '已完成', failed: '失败', cancelled: '已取消', unconfirmed: '结果待确认' }
const resultTone = { succeeded: 'good', failed: 'bad', cancelled: undefined, unconfirmed: 'warn' }
function executionTime(value: number, full = false): string {
  return new Date(value).toLocaleString('zh-CN', { ...(full ? { month: '2-digit', day: '2-digit' } : {}), hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}
const recentActivity = ref<RuntimeLogEntry[]>([])
const activityStatus = ref('暂无运行记录。')
watch([showConnection, () => view.state?.device?.device_id, () => view.execution?.recent?.invocation_id], async ([visible], _previous, onCleanup) => {
  if (!visible || !inShell.value || !props.logs) return
  let current = true
  onCleanup(() => { current = false })
  recentActivity.value = []
  activityStatus.value = '正在读取运行记录…'
  try {
    const result = await props.logs.read({ hours: 24 })
    if (!current) return
    recentActivity.value = result.entries.slice(-2).reverse()
    activityStatus.value = '暂无运行记录。'
  } catch { if (current) activityStatus.value = '暂时无法读取运行记录。' }
}, { immediate: true })
const connectionLabels = { unpaired: '未配对', connecting: '连接中', online: '在线', offline: '离线', revoked: '授权已撤回' }
const operationLabels = { start: '启动', stop: '停止', pair: '配对', import: '安装 / 升级', enable: '启用', disable: '停用', uninstall: '卸载', 'screen.stop': '停止画面查看' }
const operationStatusLabels = { running: '处理中', succeeded: '已完成', failed: '失败', reconciling: '待核对' }
async function applyServerDraft() {
  if (!canPair.value || !view.state) return
  const address = serverInput.value.trim()
  let valid = false
  try {
    const url = new URL(address)
    valid = ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password && !url.search && !url.hash
  } catch { /* The renderer reports invalid input without changing the pairing target. */ }
  if (!valid) { serverError.value = '请填写管理员提供的企业服务地址。'; return }
  let target = address
  if (!view.state.device && props.port.saveServerPreference) {
    serverSaving.value = true
    try { target = await props.port.saveServerPreference(address); preferredServer.value = target }
    catch { serverError.value = '服务器地址未能保存，请检查客户端数据目录权限后重试。'; return }
    finally { serverSaving.value = false }
  }
  if (form.server !== target) form.pairing_code = ''
  form.server = target
  serverDraft.value = null
  serverSettingsOpen.value = false
  if (view.state.device) {
    pairFeedback.value = ''
    pairExpanded.value = true
    if (!form.device_name) form.device_name = view.state.device.name || ''
    emit('navigate', 'connection')
  } else {
    serverSaved.value = true
  }
}
async function pair() {
  if (!canSubmitPairing.value) return
  const params = { ...form, server: inShell.value ? pairingServer.value : form.server }
  form.pairing_code = ''
  pairFeedback.value = ''
  let completed = false
  if (controller.supportsRegistration) {
    const result = await controller.reconfigureConnection({ mode: 'register_new', confirmed: true, ...params })
    completed = result?.status === 'complete' && result.diagnosis.service_verified
  } else {
    await controller.mutate('pair', params)
    completed = view.operation?.operation === 'pair' && view.operation.status === 'succeeded'
  }
  if (completed) {
    pairExpanded.value = false
    if (inShell.value) form.server = ''
  } else if (inShell.value) pairFeedback.value = recovery.error || recovery.diagnosis?.summary || view.operation?.error || view.error || '配对尚未完成，请检查配对码和服务器地址。'
}
async function uninstall(installationId: string) {
  closePluginManagement()
  await controller.mutate('plugins.uninstall', { installation_id: installationId })
}
async function recoverConnection() {
  if (!recoveryMode.value || !recoveryConfirmed.value || recovery.busy || view.busy) return
  const mode = recoveryMode.value
  const input: ConnectionRecoveryInput = mode === 'new_device' ? { mode: controller.supportsRegistration ? 'register_new' : 'new_device', confirmed: true, ...recoveryForm } : { mode, confirmed: true }
  recoveryForm.pairing_code = ''; recoveryMode.value = ''; recoveryConfirmed.value = false
  await controller.reconfigureConnection(input)
}
async function showRecovery() {
  recoveryExpanded.value = true
  await nextTick()
  recoveryPanel.value?.scrollIntoView?.({ block: 'start' })
  recoveryPanel.value?.focus({ preventScroll: true })
}
onMounted(() => {
  void controller.connect()
  if (props.port.getServerPreference) {
    void props.port.getServerPreference().then(server => { preferredServer.value = server })
      .catch(() => {}).finally(() => { preferenceLoading.value = false })
  }
})
onUnmounted(() => { form.pairing_code = ''; recoveryForm.pairing_code = ''; controller.dispose() })
</script>

<style scoped>
.runtime-page { max-width: none; width: 100%; padding: 28px 32px; }
.runtime-page .home-heading h1 { font-size: 32px; }
.runtime-page-section { width: 100%; max-width: 1260px; margin: 0 auto; padding: 36px clamp(22px, 4.2vw, 62px) 48px; }
.runtime-page-section > .inline-notice { margin: 0 0 16px; }
.console-stack { display: grid; gap: 16px; }
.console-connection { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(215px, 1fr); overflow: hidden; }
.console-connection-copy { display: grid; align-content: start; justify-items: start; gap: 12px; min-width: 0; padding: 24px; }
.console-connection-copy h2 { font-size: 29px; letter-spacing: -.035em; overflow-wrap: anywhere; }
.console-connection-copy p { margin: 0; }
.console-server { display: grid; gap: 4px; min-width: 0; max-width: 100%; margin: 0; }
.console-server dt { color: var(--d-text-muted); font-size: 12px; }
.console-server dd { margin: 0; font-weight: 620; overflow-wrap: anywhere; }
.console-connection-marker { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 6px; width: 100%; }
.runtime-page-section .console-connection-toggle { min-height: 24px; padding: 0 3px; font-size: 12px; }
.console-connection-more { min-width: 0; width: 100%; color: var(--d-text-muted); font-size: 12px; }
.console-connection-more dl { margin: 10px 0 0; }
.console-connection-visual { display: flex; align-items: center; justify-content: center; margin: 16px 16px 16px 0; min-height: 160px; padding: 16px 12px; border: 1px solid var(--d-line); border-radius: 9px; background-color: var(--d-sidebar); background-image: radial-gradient(var(--d-line) 1px, transparent 1px); background-size: 12px 12px; }
.console-visual-node { display: grid; align-content: center; justify-items: center; gap: 7px; flex: 0 1 92px; min-width: 62px; min-height: 76px; padding: 6px; border: 1px solid var(--d-line); border-radius: 8px; background: var(--d-surface); text-align: center; font-size: 12px; font-weight: 650; }
.console-visual-node .console-icon { color: var(--d-accent); }
.console-visual-link { position: relative; display: grid; place-items: center; flex: 1 1 48px; max-width: 109px; min-width: 20px; color: var(--d-ready); }
.console-visual-link::before { position: absolute; width: 100%; border-top: 1px solid currentColor; content: ""; }
.console-visual-link .console-dot { z-index: 1; outline: 4px solid var(--d-sidebar); }
.console-visual-link.broken { color: var(--d-warning); }
.console-visual-link.broken::before { border-top-style: dashed; }
.console-task-grid, .console-home-lower { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.console-home-lower { gap: 16px; }
.console-task-detail { display: grid; align-content: start; gap: 8px; min-width: 0; min-height: 95px; padding: 13px; border: 1px solid var(--d-line); border-radius: 8px; background: var(--d-bg); overflow-wrap: anywhere; }
.console-task-head { display: flex; justify-content: space-between; flex-wrap: wrap; align-items: center; gap: 6px; }
.console-task-head h3 { margin: 0; color: var(--d-text-muted); font-size: 13px; }
.console-task-detail p, .console-home-lower p { margin: 0; }
.console-task-detail strong { font-size: 16px; }
.console-task-list, .console-summary-list { margin: 0; padding: 0; list-style: none; }
.console-task-list { display: grid; gap: 8px; }
.console-task-list li + li { padding-top: 8px; border-top: 1px solid var(--d-line); }
.console-summary-list time { font-size: 12px; }
.console-screen-outlet:empty { display: none; }
.console-screen { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px 16px; }
.console-screen-active { border-inline-start: 4px solid var(--d-warning); }
.console-screen-info { min-width: 0; display: grid; gap: 5px; }
.console-screen-info p { margin: 0; overflow-wrap: anywhere; }
.console-switcher { display: flex; flex-wrap: wrap; gap: 4px; width: fit-content; max-width: 100%; padding: 4px; border: 1px solid var(--d-line); border-radius: 9px; background: var(--d-surface-raised); }
.console-switcher button { min-height: 34px; padding: 6px 13px; border: 1px solid transparent; border-radius: 6px; color: var(--d-text-muted); background: transparent; font: inherit; font-weight: 650; cursor: pointer; }
.console-switcher button[aria-selected="true"] { border-color: var(--d-line); color: var(--d-text); background: var(--d-surface); }
.console-form { display: grid; gap: 12px; }
.console-form p { margin: 0; }
.console-form .console-dialog-actions { margin-top: 2px; }
.runtime-connection-badge { flex-shrink: 0; padding: 5px 10px; border: 1px solid var(--d-line); color: var(--d-text-muted); border-radius: var(--d-radius); }
.runtime-connection-badge.ready { border-color: var(--d-ready); color: var(--d-ready); }
.runtime-connection-header { display: flex; align-items: center; justify-content: space-between; gap: 16px 24px; }
.runtime-connection-heading { min-width: 0; }
.runtime-connection-title { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 12px; }
.runtime-connection-title h2 { margin: 0; font: 500 18px var(--d-font-display); }
.runtime-device-name { min-width: 0; padding: 2px 8px; border: 1px solid var(--d-line); border-radius: var(--d-radius); color: var(--d-text-muted); font-size: 12px; overflow-wrap: anywhere; }
.runtime-connection-heading > .runtime-muted { margin: 6px 0 0; font-size: 13px; }
.runtime-actions.runtime-connection-actions { align-items: center; flex-shrink: 0; margin: 0; }
.runtime-details { margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--d-line); color: var(--d-text-muted); }
.runtime-details summary { width: fit-content; cursor: pointer; }
.runtime-details summary:focus-visible { outline: 2px solid var(--d-focus); outline-offset: 3px; }
.runtime-connection-facts { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: 12px 32px; margin: 16px 0; font-size: 13px; }
.runtime-connection-facts > div { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: 12px; align-items: baseline; }
.runtime-connection-facts dt { color: var(--d-text-muted); }
.runtime-connection-facts dd { min-width: 0; margin: 0; color: var(--d-text); overflow-wrap: anywhere; }
.runtime-device-id { font-family: var(--d-font-mono); font-size: 12px; }
.runtime-connection-footer { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px 24px; }
.runtime-connection-footer > .runtime-muted { margin: 0; font-size: 12px; }
.runtime-pair-panel { padding-top: 24px; }
.runtime-panel { margin-top: 24px; padding: 24px; border: 1px solid var(--d-line); background: var(--d-surface); }
.runtime-section-heading, .runtime-plugin-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.runtime-section-heading h2 { font: 500 20px var(--d-font-display); margin: 0; }
.runtime-section-heading h3, .runtime-plugin-heading h3 { margin: 0; font: 500 16px var(--d-font-display); }
.runtime-muted { color: var(--d-text-muted); overflow-wrap: anywhere; }
.runtime-section-heading + .runtime-muted { margin-top: 12px; }
.runtime-facts { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; margin: 20px 0; }
.runtime-facts dt { color: var(--d-text-muted); font-size: 12px; }.runtime-facts dd { margin: 4px 0 0; overflow-wrap: anywhere; }
.runtime-actions { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 12px; }
.runtime-primary { padding: 8px 18px; min-height: 38px; width: fit-content; }
.runtime-secondary { padding: 8px 14px; min-height: 38px; border: 1px solid var(--d-line-strong); border-radius: var(--d-radius); background: var(--d-surface-raised); color: var(--d-text); cursor: pointer; }
.runtime-secondary:disabled { color: var(--d-text-muted); opacity: .6; cursor: not-allowed; }
.runtime-danger { color: var(--d-danger); }
.runtime-pair-form { display: grid; gap: 16px; margin-top: 24px; padding-top: 24px; border-top: 1px solid var(--d-line); }.runtime-pair-form .runtime-muted { margin: 0; }
.runtime-plugin-list { padding: 0; margin: 12px 0 0; list-style: none; }
.runtime-plugin-list > li { display: grid; grid-template-columns: minmax(160px, 1fr) auto auto; align-items: center; gap: 10px 24px; padding: 14px 0; border-top: 1px solid var(--d-line); }
.runtime-plugin-list > li:last-child { padding-bottom: 0; }
.runtime-plugin-info { min-width: 0; }.runtime-plugin-info > .runtime-muted { margin: 4px 0 0; }
.runtime-plugin-heading { justify-content: flex-start; flex-wrap: wrap; gap: 8px 12px; }
.runtime-plugin-state { display: flex; flex-wrap: wrap; gap: 8px 16px; margin: 0; }
.runtime-plugin-actions { margin: 0; }
.runtime-plugin-list .inline-notice { grid-column: 1 / -1; }
.runtime-empty { padding: 16px 0 0; color: var(--d-text-muted); }
@media (max-width: 760px) { .runtime-plugin-list > li { grid-template-columns: minmax(0, 1fr) auto; gap: 8px 14px; }.runtime-plugin-state { grid-column: 1; }.runtime-plugin-actions { grid-column: 2; grid-row: 1 / span 2; } }
@media (max-width: 480px) { .runtime-plugin-list > li { grid-template-columns: minmax(0, 1fr); }.runtime-plugin-actions { grid-column: 1; grid-row: auto; } }
.runtime-page > .inline-notice { margin-top: 20px; }.runtime-plugin-list .inline-notice { margin-top: 14px; }
.runtime-screen-status { margin-top: 14px; }
.runtime-screen-status p { margin-bottom: 6px; }
.runtime-screen-actions { margin: 8px 0 0; }
.runtime-screen-ended { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
.runtime-operation-id { color: var(--d-text-muted); font: 11px var(--d-font-mono); overflow-wrap: anywhere; }
.runtime-recovery-steps { padding-left: 24px; line-height: 1.8; overflow-wrap: anywhere; }.runtime-confirm { display: flex; align-items: center; gap: 8px; }
@media (max-width: 620px) { .runtime-panel { padding: 16px; }.runtime-section-heading { align-items: flex-start; flex-direction: column; }.runtime-facts { grid-template-columns: 1fr; }.runtime-page { padding: 20px; } }
@media (max-width: 760px) { .runtime-connection-header { flex-wrap: wrap; }.runtime-connection-facts { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 840px) { .console-connection-copy { padding: 18px; } }
@media (max-width: 620px) {
  .runtime-page-section { padding: 17px 10px 27px; }
  .console-connection, .console-task-grid, .console-home-lower { grid-template-columns: minmax(0, 1fr); }
  .console-connection-copy h2 { font-size: 23px; }
  .console-connection-visual { min-height: 80px; margin: 0 9px 9px; padding: 8px; }
  .console-visual-node { min-height: 64px; }
}
</style>
