import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js'
import { createMcpServer } from '../src/mcp/server.js'
import { getOperationEntry } from '../src/operations/registry.js'
import { okResult } from '../src/operations/types.js'
import { NamedMutex } from '../src/platform/namedMutex.js'

test('MCP send driver must not replace the synthetic monitor provider operation', async () => {
  const entry = getOperationEntry('wecom_message_send')
  const previous = entry.operation
  entry.operation = { name: previous.name, execute: async () => okResult(randomUUID(), 'synthetic send', 'applied') }
  const server = createMcpServer(new NamedMutex('test-send-injection-' + randomUUID()), {
    runDriverFn: async () => { throw new Error('unexpected driver') }, close: async () => {},
  })
  const client = new Client({ name: 'synthetic-monitor', version: '1' })
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair()
  try {
    await server.connect(serverTransport)
    await client.connect(clientTransport)
    // Whitespace is valid at the MCP boundary but the default operation rejects it before any I/O.
    const result = await client.callTool({ name: previous.name, arguments: { session: 'fixture', text: ' ' } })
    assert.equal((result.structuredContent as { code: string }).code, 'OK')
  } finally {
    entry.operation = previous
    await client.close()
    await server.close()
  }
})

test('MCP 并行读与发送重叠，后续发送等窗口释放，配置检查立即 BUSY', { timeout: 10_000 }, async t => {
  let release!: () => void
  const hold = new Promise<void>(resolve => { release = resolve })
  let writeEntered!: () => void
  const writing = new Promise<void>(resolve => { writeEntered = resolve })
  let bothEntered!: () => void
  const reading = new Promise<void>(resolve => { bothEntered = resolve })
  let activeReads = 0
  let activeWrites = 0
  let writes = 0
  for (const name of ['wecom_read_session', 'wecom_read_sessions']) {
    t.mock.method(getOperationEntry(name).operation, 'execute', async () => {
      assert.equal(activeWrites, 1)
      if (++activeReads === 2) bothEntered()
      await hold
      return okResult(randomUUID(), 'synthetic read', 'none')
    })
  }
  t.mock.method(getOperationEntry('wecom_message_send').operation, 'execute', async () => {
    assert.equal(activeWrites++, 0, '同一窗口的操作不得重叠')
    try {
      if (++writes === 1) {
        writeEntered()
        await hold
      }
      return okResult(randomUUID(), 'synthetic send', 'applied')
    } finally {
      activeWrites--
    }
  })
  const doctor = t.mock.method(getOperationEntry('wecom_config_doctor').operation, 'execute', async () =>
    okResult(randomUUID(), 'synthetic doctor', 'none'),
  )
  const server = createMcpServer(new NamedMutex(`test-mcp-read-${randomUUID()}`))
  const client = new Client({ name: 'test-mcp', version: '1' })
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair()
  try {
    await server.connect(serverTransport)
    await client.connect(clientTransport)
    const send = () => client.callTool({ name: 'wecom_message_send', arguments: { session: 'fixture', text: 'fixture' } })
    const firstSend = send()
    assert.equal(await Promise.race([writing.then(() => true), firstSend.then(() => false)]), true)
    const reads = Promise.all([
      client.callTool({ name: 'wecom_read_session', arguments: { session: 'fixture' } }),
      client.callTool({ name: 'wecom_read_sessions', arguments: { sessions: ['fixture'] } }),
    ])
    assert.equal(await Promise.race([reading.then(() => true), reads.then(() => false)]), true)
    const otherSend = send()
    const started = performance.now()
    const doctorResult = await client.callTool({ name: 'wecom_config_doctor', arguments: {} })
    assert.equal((doctorResult.structuredContent as { code?: string })?.code, 'BUSY')
    assert.equal((doctorResult.structuredContent as { effect?: string })?.effect, 'none')
    assert.ok(performance.now() - started < 1_000, '配置检查保持零等待')
    assert.equal(doctor.mock.callCount(), 0)
    assert.equal(activeWrites, 1)
    assert.equal(writes, 1)
    release()
    for (const result of [...await reads, await firstSend, await otherSend]) {
      assert.equal((result.structuredContent as { code?: string })?.code, 'OK')
    }
    assert.equal(writes, 2)
  } finally {
    release()
    await client.close()
    await server.close()
  }
})

test('MCP 客户端取消抢锁中的发送，发送处理器不执行且下一请求可取锁', { timeout: 10_000 }, async t => {
  const mutex = new NamedMutex(`test-mcp-cancel-${randomUUID()}`)
  let markAcquired!: () => void
  const acquired = new Promise<void>(resolve => { markAcquired = resolve })
  let resumeAcquire!: () => void
  const resume = new Promise<void>(resolve => { resumeAcquire = resolve })
  const originalAcquire = mutex.acquire.bind(mutex)
  t.mock.method(mutex, 'acquire', async () => {
    const result = await originalAcquire()
    markAcquired()
    await resume
    return result
  })
  const server = createMcpServer(mutex)
  const client = new Client({ name: 'test-mcp', version: '1' })
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair()
  const execute = t.mock.method(getOperationEntry('wecom_message_send').operation, 'execute', async () =>
    okResult(randomUUID(), 'synthetic send', 'applied'),
  )
  const ac = new AbortController()
  try {
    await server.connect(serverTransport)
    await client.connect(clientTransport)
    const send = (text: string, signal?: AbortSignal) =>
      client.callTool({ name: 'wecom_message_send', arguments: { session: 'fixture', text } }, undefined, { signal })
    const cancelled = send('cancelled', ac.signal)
    await acquired
    assert.equal(mutex.held, true)
    ac.abort(new Error('host cancelled'))
    await assert.rejects(cancelled, /host cancelled/)
    resumeAcquire()
    const next = await send('next')
    assert.equal((next.structuredContent as { code?: string })?.code, 'OK')
    assert.equal(execute.mock.callCount(), 1)
    assert.equal(mutex.held, false)
  } finally {
    ac.abort()
    resumeAcquire()
    await client.close()
    await server.close()
  }
})
