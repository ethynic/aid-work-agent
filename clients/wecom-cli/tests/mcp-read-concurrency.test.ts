import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import test from 'node:test'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js'
import { createMcpServer } from '../src/mcp/server.js'
import { getOperationEntry } from '../src/operations/registry.js'
import { okResult } from '../src/operations/types.js'
import { NamedMutex } from '../src/platform/namedMutex.js'

test('MCP 的两个并行声明读可重叠，发送仍独占窗口', { timeout: 10_000 }, async t => {
  let release!: () => void
  const hold = new Promise<void>(resolve => { release = resolve })
  let writeEntered!: () => void
  const writing = new Promise<void>(resolve => { writeEntered = resolve })
  let bothEntered!: () => void
  const reading = new Promise<void>(resolve => { bothEntered = resolve })
  let activeReads = 0
  let activeWrites = 0
  for (const name of ['wecom_read_session', 'wecom_read_sessions']) {
    t.mock.method(getOperationEntry(name).operation, 'execute', async () => {
      assert.equal(activeWrites, 1)
      if (++activeReads === 2) bothEntered()
      await hold
      return okResult(randomUUID(), 'synthetic read', 'none')
    })
  }
  t.mock.method(getOperationEntry('wecom_message_send').operation, 'execute', async () => {
    activeWrites++
    writeEntered()
    await hold
    return okResult(randomUUID(), 'synthetic send', 'applied')
  })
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
    const otherSend = await send()
    assert.equal((otherSend.structuredContent as { code?: string })?.code, 'BUSY')
    assert.equal(activeWrites, 1)
    release()
    for (const result of [...await reads, await firstSend]) assert.equal((result.structuredContent as { code?: string })?.code, 'OK')
  } finally {
    release()
    await client.close()
    await server.close()
  }
})
