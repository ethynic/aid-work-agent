/**
 * 用例 4：取消——fake cloud 在 progress 响应返回 cancel=true → runner 协作式中止并回 CANCELLED 终态。
 */
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import net from 'node:net'
import { test } from 'node:test'
import { deriveResourceKey, desktopLockName } from '../src/desktopLock.js'
import { startTestStack } from './helpers/runtimeStack.js'

test('取消：progress 响应 cancel=true → 协作式中止 → result(CANCELLED)', async () => {
  const stack = await startTestStack()
  try {
    const id = stack.cloud.enqueueInvocation('boss_greet', { durationMs: 5_000, stepMs: 150 })

    // 等第一条 progress 到云端后发起取消
    await stack.cloud.waitFor(
      () => stack.cloud.callsFor(id).some((c) => c.type === 'progress'),
      10_000,
      'first progress',
    )
    stack.cloud.cancelInvocation(id)

    // 下一条 progress ack 带 cancel=true → 中止 → 终态
    await stack.cloud.waitFor(
      () => stack.cloud.callsFor(id).some((c) => c.type === 'result'),
      10_000,
      'cancelled result',
    )
    const inv = stack.cloud.getInvocation(id)!
    assert.equal(inv.state, 'failed', '云端映射：非 EXECUTION_UNKNOWN 失败 → failed')
    const result = stack.cloud.callsFor(id).find((c) => c.type === 'result')!
    assert.equal(result.payload['success'], false)
    assert.equal(result.payload['code'], 'CANCELLED')
    // SDK 客户端 abort 会立即 reject callTool（server 的 structured 结果被丢弃），effect 无法带回 → none
    assert.equal(result.payload['effect'], 'none')
  } finally {
    await stack.stop()
  }
})

test('等待桌面锁期间取消：等待直接转为上报，桌面从未被这个任务占用', async () => {
  const phases: string[] = []
  const occupancy: boolean[] = []
  const key = deriveResourceKey(randomUUID())
  const stack = await startTestStack({ desktopResourceKey: key, progressIntervalMs: 50,
    onDesktopPhase: (_id, phase) => phases.push(phase), onDesktopOccupancy: occupied => occupancy.push(occupied) })
  const holder = net.createServer(socket => socket.destroy())
  try {
    await new Promise<void>((resolve, reject) => holder.once('error', reject).listen(desktopLockName(key), resolve))
    const id = stack.cloud.enqueueInvocation('boss_goto', {})
    await stack.cloud.waitFor(() => phases.includes('waiting'), 10_000, '串行任务已进入锁等待')
    stack.cloud.cancelInvocation(id)
    await stack.cloud.waitFor(() => stack.cloud.callsFor(id).some(call => call.type === 'result'), 10_000, '等待被取消的回执')
    assert.equal(stack.cloud.callsFor(id).find(call => call.type === 'result')?.payload.code, 'CANCELLED')
    assert.deepEqual(phases, ['waiting', 'reporting'])
    assert.deepEqual(occupancy, [])
  } finally {
    try { await stack.stop() } finally { await new Promise<void>(resolve => holder.close(() => resolve())) }
  }
})
