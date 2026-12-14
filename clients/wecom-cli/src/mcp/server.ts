/**
 * aid-wecom MCP server（stdio）。
 *
 * - stdout 只承载 MCP 协议：本进程在 mcp 模式下禁止任何 console.log，日志只写 stderr
 *   且脱敏（不输出参数值/正文，只记 tool/run_id/code/effect/时长）。
 * - 清单中的并行本地库读取直接执行，其余工具单飞并取跨进程互斥，命名管道
 *   \\.\pipe\AidWorkAgent.AidWecom.<scope> 防止两个 aid-wecom 进程并行控制企业微信。
 *   窗口操作可取消地短等，其余串行操作占用中立即返回 BUSY 结构化结果。
 * - 取消释放锁：Host 取消（AbortSignal）或 operation 结束时，finally 释放命名管道。
 * - 只有锁获取可重试，写动作最多执行一次。
 * - Host 关闭 stdin 时进程退出（不留孤儿）。
 */
import { randomUUID } from 'node:crypto'
import { setTimeout as sleep } from 'node:timers/promises'
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js'
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js'
import { TOOL_DEFS } from './toolDefs.js'
import { providerVersion } from './manifest.js'
import { getOperationEntry } from '../operations/registry.js'
import { createMcpSendDriver } from '../platform/sendDriver.js'
import { failResult, type OperationResult } from '../operations/types.js'
import { NamedMutex, resolveMutexScope } from '../platform/namedMutex.js'
import { redactSensitive } from '../security/redaction.js'

const WINDOW_LOCK_WAIT_MS = 2_500
const LOCK_RETRY_MS = 50

/**
 * server instructions（前 512 字符内含关键前提、副作用和写动作上限——标准 §5.4；
 * 关键前提块置顶，推荐业务入口随后，Host 截断前 512 字符也不丢前提）
 */
const INSTRUCTIONS =
  '企业微信操作 Provider，仅 Windows。UI操作需企业微信已登录、交互桌面已解锁；本地库按自身条件检查。' +
  '写动作每次单目标，effect=unknown禁止重发。发送对账只读，查询成功不等于发送confirmed，不自动继续原任务。' +
  '发送会真实触达；多行文本、图片和文件发送会覆盖剪贴板且不恢复。' +
  '推荐业务入口仅三项：wecom_read_session(session,cursor?,limit?)读一个单聊或群；' +
  'wecom_read_sessions(sessions?,cursor?,limit?)从DB批量读并返回待回复候选；wecom_message_send(session,text)发送。' +
  'session原样使用读取返回的稳定标识，首次可用完整名称；发送先核对当前会话，非目标才内部搜索选择。' +
  '消息sender_platform区分wechat/wecom/unknown，unknown不猜；原游标增量与baseline历史分开，失败目标单列。' +
  '图片/文件时间线只给信息；需要内容时用原session与attachment.message_id读取，文本按next_offset续读，不展开无关历史附件。' +
  '发送unknown保留原凭据仅只读对账，禁止再次发送。以下入口保留供旧调用兼容与内部恢复：' +
  '工具：wecom_probe（只读环境/登录态探测）、' +
  'wecom_group_poll（只读：独立游标增量群读，首次历史仅作上下文，发送带原group_cursor）、' +
  'wecom_send_status（只读：用原发送receipt_id对账；查询成功不等于发送confirmed，unknown禁止重发）、' +
  'wecom_group_list（本地库群关键词搜索/列群，limit控制数量）、' +
  'wecom_group_read（本地库读群消息，支持时间范围，最近N条按时间升序；两工具不切会话、不清未读）、' +
  'wecom_chat_search（只读查询本地联系人/群聊名称，唯一匹配返回 target_ref）、' +
  'wecom_message_send（写：向 target_ref/target_name 目标发送 1 条文本消息；target_name 直达模式内部自动 search 定位）、' +
  'wecom_send_image（写：向 target_ref 目标发送 1 张本地图片，image_path 须为本机绝对路径且 ≤20MB，调用方负责落盘）、' +
  'wecom_unread_list（只读：本地库待回复会话快照，可发现已读未回复）,' +
  'wecom_read_session（读：按 session 或旧 target_ref/target_name 读取会话消息；不切会话、不清角标）、' +
  'wecom_watch_poll（读：本地库新消息跟踪单轮，返回增量消息事件；不切会话、不清角标）。' +
  '这三个读取入口仅支持已验证企业微信版本；本地库不可用时明确报错，不回退 UI/OCR。' +
  '前提：仅 Windows（win32-x64），企业微信已运行登录；UI自动化需要交互桌面且未锁屏。本地库按身份/版本/密钥等自身条件检查，锁屏真实可用性仍待验收。' +
  '副作用预告：自动化全链路纯 PostMessage 后台注入，不移动真实光标、不使用 SendInput 键鼠注入（企微 5.0.9 会丢弃）；' +
  'target_ref 有效期 5 分钟，过期请重新搜索；' +
  '写动作单次单目标，结果 effect=unknown 时系统不会自动重试，请人工确认。' +
  '结果约定：structuredContent 含 success/code/message/effect/data/retryable/run_id，' +
  'effect ∈ none|applied|partial|unknown。'

/** stderr 日志（脱敏）：不含参数值/正文，只记操作与结果元数据 */
function logLine(msg: string): void {
  process.stderr.write(`[aid-wecom-mcp] ${redactSensitive(msg)}\n`)
}

/**
 * 单飞 + 跨进程互斥执行器（导出以便单测）。等待上限仅用于获取锁，操作开始后交给 operation 处理取消。
 */
export async function runExclusive<T extends OperationResult>(
  running: { current: string | null },
  mutex: NamedMutex,
  toolName: string,
  fn: () => Promise<T>,
  { waitMs = 0, signal }: { waitMs?: number; signal?: AbortSignal } = {},
): Promise<T | OperationResult> {
  const deadline = waitMs > 0 ? performance.now() + waitMs : null
  const cancelled = () => failResult(randomUUID(), 'CANCELLED', '操作已取消', 'none')
  const otherProcess = '另一个 aid-wecom 进程正在操作企业微信（跨进程互斥），请等其完成后重试'
  let busyMessage = otherProcess

  for (;;) {
    if (signal?.aborted) return cancelled()
    if (deadline !== null && performance.now() >= deadline) break
    if (running.current !== null) {
      busyMessage = `另一个操作「${running.current}」正在执行中（共享前台/窗口，单飞），请等其完成后重试`
    } else {
      // 在首个 await 前占位，同一个 NamedMutex 的 acquire 是幂等的。
      running.current = toolName
      busyMessage = otherProcess
      let acquired = false
      try {
        try {
          acquired = await mutex.acquire()
        } catch (err) {
          if (signal?.aborted) return cancelled()
          return failResult(
            randomUUID(),
            'INTERNAL_ERROR',
            `跨进程互斥占用失败：${err instanceof Error ? err.message : String(err)}`,
            'none',
          )
        }
        if (signal?.aborted) return cancelled()
        if (acquired && (deadline === null || performance.now() < deadline)) return await fn()
      } finally {
        try {
          if (acquired) await mutex.release()
        } finally {
          running.current = null
        }
      }
    }
    if (signal?.aborted) return cancelled()
    const remaining = deadline === null ? 0 : deadline - performance.now()
    if (remaining <= 0) break
    try {
      await sleep(Math.min(LOCK_RETRY_MS, remaining), undefined, { signal })
    } catch (err) {
      if (signal?.aborted) return cancelled()
      throw err
    }
  }
  return failResult(randomUUID(), 'BUSY', busyMessage, 'none')
}

export function createMcpServer(mutex: NamedMutex, sender?: ReturnType<typeof createMcpSendDriver>): McpServer {
  const server = new McpServer(
    { name: 'aid-wecom', version: providerVersion() },
    { instructions: INSTRUCTIONS },
  )
  const running: { current: string | null } = { current: null }

  for (const def of TOOL_DEFS) {
    // 启动期一致性校验：toolDef 未注册 operation 时此处直接 throw，进程启动失败（fail-loud）
    const { operation, cli } = getOperationEntry(def.name, sender?.runDriverFn)
    server.registerTool(
      def.name,
      {
        title: def.title,
        description: def.description,
        inputSchema: def.zodShape,
        annotations: def.annotations,
      },
      async (args, extra) => {
        const startedAt = Date.now()
        const progressToken = extra._meta?.progressToken
        const execute = () =>
          operation.execute(args ?? {}, {
            signal: extra.signal,
            progress: (p) => {
              // progress 是可选增强：Host 不传 progressToken 则跳过，最终结果不受影响
              if (progressToken === undefined || progressToken === null) return
              void extra
                .sendNotification({
                  method: 'notifications/progress',
                  params: {
                    progressToken,
                    progress: p.current ?? 0,
                    ...(p.total !== undefined ? { total: p.total } : {}),
                    message: `${p.stage} ${p.message}`.trim(),
                  },
                })
                .catch(() => {})
            },
          })
        const lockOptions = cli.write ? { waitMs: WINDOW_LOCK_WAIT_MS, signal: extra.signal } : undefined
        const result = await (def.runtime?.parallel
          ? execute()
          : runExclusive(running, mutex, def.name, execute, lockOptions))
        logLine(
          `tool=${def.name} run_id=${result.run_id} success=${result.success} code=${result.code} ` +
            `effect=${result.effect} elapsed_ms=${Date.now() - startedAt}`,
        )
        return {
          content: [{ type: 'text' as const, text: JSON.stringify(result) }],
          structuredContent: result as unknown as Record<string, unknown>,
        }
      },
    )
  }
  return server
}

export async function startMcpServer(sender = createMcpSendDriver()): Promise<void> {
  const mutex = new NamedMutex(resolveMutexScope())
  const server = createMcpServer(mutex, sender)
  const transport = new StdioServerTransport()
  // The stdio transport's close callback alone does not observe host EOF.
  const shutdown = () => {
    void sender.close().finally(() => process.exit(0))
  }
  process.stdin.once('end', shutdown)
  transport.onclose = shutdown
  await server.connect(transport)
  logLine(`aid-wecom MCP server started (tools=${TOOL_DEFS.length}, mutex_scope=${mutex.scope})`)
}
