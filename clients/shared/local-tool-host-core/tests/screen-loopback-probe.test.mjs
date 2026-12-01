import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { test } from 'node:test'
import { openScreenLoopbackProbe } from '../dist/screen/loopbackProbe.js'

const ORIGIN = 'https://pairedbrowser.example.test'
const urlFor = ({ port, token }) => `http://127.0.0.1:${port}/aid-runtime-screen-probe/${token}`
const request = (url, origin = ORIGIN, method = 'GET') => fetch(url, {
  method, headers: { Origin: origin }, signal: AbortSignal.timeout(2_000),
})

test('同机响应仅限当前探测、配对站点来源和约定方法，不会被本机另一 Runtime 冒充', async t => {
  const first = await openScreenLoopbackProbe(`${ORIGIN}/entry`)
  const second = await openScreenLoopbackProbe(ORIGIN)
  assert.ok(first && second)
  t.after(() => { first.close(); second.close() })
  const firstUrl = urlFor(first.descriptor)
  const secondUrl = urlFor(second.descriptor)
  assert.notEqual(first.descriptor.token, second.descriptor.token)
  for (const response of [
    await request(firstUrl, 'https://different.example.test'),
    await request(firstUrl, ORIGIN, 'POST'),
    await request(firstUrl.replace(first.descriptor.token, second.descriptor.token)),
  ]) {
    assert.equal(response.status, 404)
    assert.equal(response.headers.get('access-control-allow-origin'), null)
  }
  const response = await request(firstUrl)
  const proof = await response.text()
  assert.equal(response.status, 200)
  assert.equal(response.headers.get('access-control-allow-origin'), ORIGIN)
  assert.equal(response.headers.get('cache-control'), 'no-store')
  assert.equal(createHash('sha256').update(proof).digest('hex'), first.descriptor.proof_sha256)
  assert.equal(first.acceptProof(proof), true)
  assert.equal(second.acceptProof(proof), false)
  const secondProof = await (await request(secondUrl)).text()
  assert.equal(second.acceptProof(secondProof), true)
  assert.equal(first.acceptProof(secondProof), false)
  first.close()
  assert.equal(first.acceptProof(proof), false)
  await assert.rejects(request(firstUrl))
})
