import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { basename, dirname, join } from 'node:path'
import { createInterface } from 'node:readline'
import { CancelledError, CodedOperationError } from '../operations/types.js'
import { DEFAULT_DRIVER_TIMEOUT_MS, DRIVER_JSON_PREFIX, parseDriverOutcome, type RunPowerShellDriverFn } from './powershell.js'

function start(script: string) {
  const child = spawn('powershell.exe', ['-STA', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
    '-File', join(dirname(script), 'message-send-loop.ps1')], { windowsHide: true })
  const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })
  const stopped = new AbortController()
  const exited = new Promise<void>(resolve => child.once('close', () => { stopped.abort(); resolve() }))
  const stop = () => {
    if (!stopped.signal.aborted) {
      stopped.abort()
      child.kill()
    }
    return exited
  }
  child.stderr.resume()
  child.on('error', stop)
  child.stdin.on('error', stop)
  lines.on('error', stop)
  lines.on('close', stop)
  return { script, child, lines, stopped: stopped.signal, stop, sequence: 0 }
}

/** One serial desktop sender per MCP Provider. Never replay an interrupted write. */
export function createMcpSendDriver() {
  let worker: ReturnType<typeof start> | undefined
  let busy = false
  let closed = false
  const runDriverFn: RunPowerShellDriverFn = async ({ script, args = [], signal, timeoutMs = DEFAULT_DRIVER_TIMEOUT_MS }) => {
    if (busy) throw new CodedOperationError('BUSY', '文本发送驱动正在执行', 'none')
    if (closed || signal?.aborted) throw new CodedOperationError('CANCELLED', '发送前已取消', 'none')
    if (basename(script) !== 'message-send.ps1') throw new CodedOperationError('INTERNAL_ERROR', '发送驱动入口不匹配', 'none')
    const params: Record<string, string | boolean> = {}
    for (let i = 0; i < args.length; i++) {
      const name = args[i]!.slice(1)
      params[name] = ['SelfConversation', 'AllowPlainWechatTitle', 'RequireSessionId', 'StableGroup'].includes(name) ? true : args[++i]!
    }
    busy = true
    const deadline = AbortSignal.timeout(timeoutMs)
    let stdout: string
    try {
      if (!worker || worker.stopped.aborted || worker.script !== script) {
        if (worker) await worker.stop()
        if (closed || signal?.aborted) throw new CancelledError()
        worker = start(script)
      }
      const id = ++worker.sequence
      const abort = AbortSignal.any([deadline, worker.stopped, ...(signal ? [signal] : [])])
      worker.child.stdin.write(JSON.stringify({ id, params }) + '\n')
      const [line] = await once(worker.lines, 'line', { signal: abort })
      const prefix = id + ' ' + DRIVER_JSON_PREFIX
      if (!line.startsWith(prefix)) throw new Error()
      const payload = JSON.parse(line.slice(prefix.length))
      const success = payload.ok === true && payload.data?.sent === true
      const failure = payload.ok === false && typeof payload.code === 'string'
      if (!success && !failure) throw new Error()
      stdout = line.slice(String(id).length + 1)
    } catch {
      await worker?.stop()
      worker = undefined
      if (signal?.aborted) throw new CancelledError()
      if (deadline.aborted) throw new CodedOperationError('RESULT_TIMEOUT', '文本发送驱动超时')
      throw new CodedOperationError('EXECUTION_UNKNOWN', '文本发送驱动未返回本次结果，请仅用原凭据对账', 'unknown')
    } finally { busy = false }
    return parseDriverOutcome({ stdout, stderr: '', exitCode: 0 })
  }
  return { runDriverFn, close: async () => { closed = true; await worker?.stop() } }
}
