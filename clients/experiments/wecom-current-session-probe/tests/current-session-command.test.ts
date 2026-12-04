import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import {
  createCurrentSessionOperation,
  DRIVER_PATH,
  type RunCurrentSessionDriverFn,
} from '../src/cli/commands/currentSession.js'
import type { OpContext } from '../src/operations/types.js'

const DIST_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const CLI = path.join(DIST_ROOT, 'src', 'cli', 'index.js')

function makeCtx(signal?: AbortSignal): OpContext {
  return {
    signal: signal ?? new AbortController().signal,
    progress: () => {},
  }
}

function runCli(args: string[]): { status: number | null; stdout: string; stderr: string } {
  const r = spawnSync(process.execPath, [CLI, ...args], {
    encoding: 'utf8',
    timeout: 30_000,
    env: { ...process.env },
  })
  return { status: r.status, stdout: r.stdout ?? '', stderr: r.stderr ?? '' }
}

// 全部为虚构值
const SAMPLE_EVIDENCE = {
  vdbe_candidates: 27,
  vdbes: 12,
  draft_statements: 1,
  conversation_objects: 150,
  user_objects: 36,
  bytes_scanned: 1024000,
  elapsed_ms: 420,
}

test('current-session 成功（found）：透传参数、driverPath 与全部 data 字段', async () => {
  let capturedArgs: string[] | undefined
  let capturedDriverPath: string | undefined
  const runDriverFn: RunCurrentSessionDriverFn = async (args, _opts, deps) => {
    capturedArgs = args
    capturedDriverPath = deps?.driverPath
    return {
      ok: true,
      raw_last_line: 'LOCALDB_JSON: {}',
      data: {
        ok: true,
        status: 'found',
        conversation_id: 'R:700000000000001',
        kind: 'group',
        name: '示例群A',
        name_source: 'conversation',
        name_reason: null,
        name_candidates: null,
        peer_vid: null,
        self_vid: null,
        evidence: SAMPLE_EVIDENCE,
      },
    }
  }

  const op = createCurrentSessionOperation({ platform: 'win32', runDriverFn })
  const res = await op.execute({ pid: '4321', selfVid: '10000000000001' }, makeCtx())
  assert.equal(res.success, true)
  assert.equal(res.code, 'OK')
  assert.equal(res.effect, 'none')
  assert.equal(res.message, '当前会话：示例群A（R:700000000000001）')
  assert.deepEqual(capturedArgs, ['--pid', '4321', '--self-vid', '10000000000001'])
  assert.equal(capturedDriverPath, DRIVER_PATH)
  assert.ok(DRIVER_PATH.endsWith(path.join('drivers', 'py', 'wecom_current_session.py')))
  assert.equal(res.data.status, 'found')
  assert.equal(res.data.conversation_id, 'R:700000000000001')
  assert.equal(res.data.name, '示例群A')
  assert.equal('model_conversation_id' in res.data, false)
  assert.deepEqual(res.data.evidence, SAMPLE_EVIDENCE)
  assert.equal('ok' in res.data, false)
})

test('current-session 成功（id_only）：四种 name_reason 均产出正确中文消息', async () => {
  const cases: Array<{ reason: string; expectSubstr: string }> = [
    { reason: 'model_not_loaded', expectSubstr: '未加载' },
    { reason: 'name_conflict', expectSubstr: '冲突' },
    { reason: 'self_vid_unknown', expectSubstr: '--self-vid' },
    { reason: 'no_user_name', expectSubstr: '未携带名称' },
  ]
  for (const c of cases) {
    const runDriverFn: RunCurrentSessionDriverFn = async () => ({
      ok: true,
      raw_last_line: 'LOCALDB_JSON: {}',
      data: {
        ok: true,
        status: 'id_only',
        conversation_id: 'S:10000000000001_20000000000002',
        kind: 'single',
        name: null,
        name_source: null,
        name_reason: c.reason,
        name_candidates: null,
        peer_vid: null,
        self_vid: null,
        evidence: SAMPLE_EVIDENCE,
      },
    })
    const op = createCurrentSessionOperation({ platform: 'win32', runDriverFn })
    const res = await op.execute({ pid: '1234' }, makeCtx())
    assert.equal(res.success, true)
    assert.equal(res.code, 'OK')
    assert.equal(res.effect, 'none')
    assert.equal(res.data.status, 'id_only')
    assert.equal(res.data.name_reason, c.reason)
    assert.ok(res.message.includes('S:10000000000001_20000000000002'))
    assert.ok(res.message.includes('名称未解析'))
    assert.ok(res.message.includes(c.expectSubstr), `reason=${c.reason} message=${res.message}`)
  }
})

test('current-session name_candidates 透传并追加到 name_conflict 消息', async () => {
  const runDriverFn: RunCurrentSessionDriverFn = async () => ({
    ok: true,
    raw_last_line: 'LOCALDB_JSON: {}',
    data: {
      ok: true,
      status: 'id_only',
      conversation_id: 'R:700000000000003',
      kind: 'group',
      name: null,
      name_source: null,
      name_reason: 'name_conflict',
      name_candidates: ['示例群A', '示例群B'],
      peer_vid: null,
      self_vid: null,
      evidence: SAMPLE_EVIDENCE,
    },
  })
  const op = createCurrentSessionOperation({ platform: 'win32', runDriverFn })
  const res = await op.execute({ pid: '1234' }, makeCtx())
  assert.equal(res.success, true)
  assert.equal(res.data.name_reason, 'name_conflict')
  assert.deepEqual(res.data.name_candidates, ['示例群A', '示例群B'])
  assert.ok(res.message.includes('匹配到多个不同名称，存在冲突'))
  assert.ok(res.message.includes('（候选：示例群A、示例群B）'))
})

test('current-session 驱动业务错误码映射与 stage/evidence 透传', async () => {
  const cases = [
    { drvErr: 'BAD_ARGS', expectCode: 'INVALID_ARGUMENT', stage: 'args', msg: '参数错误' },
    { drvErr: 'WINDOWS_REQUIRED', expectCode: 'WINDOWS_REQUIRED', stage: 'open', msg: '仅支持 Windows' },
    { drvErr: 'WECOM_NOT_FOUND', expectCode: 'WECOM_NOT_FOUND', stage: 'open', msg: '进程不存在' },
    { drvErr: 'CONTENT_UNAVAILABLE', expectCode: 'CONTENT_UNAVAILABLE', stage: 'draft_binding', msg: '绑定值缺失' },
    { drvErr: 'VERSION_UNSUPPORTED', expectCode: 'VERSION_UNSUPPORTED', stage: 'vdbe', msg: '魔数不符' },
    { drvErr: 'INTERNAL_ERROR', expectCode: 'INTERNAL_ERROR', stage: 'internal', msg: '内部异常' },
  ] as const

  for (const c of cases) {
    const runDriverFn: RunCurrentSessionDriverFn = async () => ({
      ok: true,
      raw_last_line: 'LOCALDB_JSON: {}',
      data: {
        ok: false,
        error: c.drvErr,
        stage: c.stage,
        message: c.msg,
        evidence: SAMPLE_EVIDENCE,
      },
    })
    const op = createCurrentSessionOperation({ platform: 'win32', runDriverFn })
    const res = await op.execute({ pid: '1234' }, makeCtx())
    assert.equal(res.success, false)
    assert.equal(res.code, c.expectCode)
    assert.equal(res.effect, 'none')
    assert.equal(res.message, c.msg)
    assert.equal(res.data.stage, c.stage)
    assert.deepEqual(res.data.evidence, SAMPLE_EVIDENCE)
  }
})

test('current-session 驱动桥失败 → LOCALDB_UNAVAILABLE', async () => {
  const runDriverFn: RunCurrentSessionDriverFn = async () => ({
    ok: false,
    data: null,
    raw_last_line: null,
    error: '未找到本地库 Python 解释器',
  })
  const op = createCurrentSessionOperation({ platform: 'win32', runDriverFn })
  const res = await op.execute({ pid: '1234' }, makeCtx())
  assert.equal(res.success, false)
  assert.equal(res.code, 'LOCALDB_UNAVAILABLE')
  assert.equal(res.effect, 'none')
  assert.equal(res.message, '当前会话探测驱动未完成：未找到本地库 Python 解释器')
})

test('current-session 参数校验与非 Windows 门禁（不调用驱动）', async () => {
  let called = false
  const runDriverFn: RunCurrentSessionDriverFn = async () => {
    called = true
    return { ok: true, data: { ok: true }, raw_last_line: null }
  }

  const winOp = createCurrentSessionOperation({ platform: 'win32', runDriverFn })
  for (const bad of [{}, { pid: '' }, { pid: '0' }, { pid: '-1' }, { pid: 'abc' }, { pid: '123', selfVid: '0' }, { pid: '123', selfVid: '' }]) {
    const res = await winOp.execute(bad, makeCtx())
    assert.equal(res.success, false)
    assert.equal(res.code, 'INVALID_ARGUMENT')
    assert.equal(res.effect, 'none')
  }

  const linuxOp = createCurrentSessionOperation({ platform: 'linux', runDriverFn })
  const nonWin = await linuxOp.execute({ pid: '1234' }, makeCtx())
  assert.equal(nonWin.success, false)
  assert.equal(nonWin.code, 'WINDOWS_REQUIRED')
  assert.equal(nonWin.effect, 'none')
  assert.equal(called, false)
})

test('端到端不注册约束：help 与 version 不暴露 current-session；缺参数退出码 2', () => {
  const help = runCli(['help'])
  assert.equal(help.status, 0)
  assert.equal(help.stdout.includes('current-session'), false, 'help 不应包含 current-session')

  const ver = runCli(['version', '--json'])
  assert.equal(ver.status, 0)
  assert.equal(ver.stdout.includes('current-session'), false, 'version manifest 不应包含 current-session')

  const noArgs = runCli(['current-session'])
  assert.equal(noArgs.status, 2)

  const noArgsJson = runCli(['current-session', '--json'])
  assert.equal(noArgsJson.status, 2)
  const parsed = JSON.parse(noArgsJson.stdout.trim()) as { success: boolean; code: string; effect: string }
  assert.equal(parsed.success, false)
  assert.equal(parsed.code, 'INVALID_ARGUMENT')
  assert.equal(parsed.effect, 'none')
})
