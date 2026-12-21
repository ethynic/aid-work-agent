import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { parseArgs } from '../src/cli/args.js'
import { labCommand } from '../src/cli/commands/lab.js'
import type { ChatExportArgs } from '../src/operations/chatExport.js'
import type { OperationResult, WeixinOperation } from '../src/operations/types.js'

const DIST_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const CLI = path.join(DIST_ROOT, 'src', 'cli', 'index.js')

function runCli(args: string[]): { status: number | null; stdout: string; stderr: string } {
  const r = spawnSync(process.execPath, [CLI, ...args], {
    encoding: 'utf8',
    timeout: 30000,
    env: { ...process.env, AID_WEIXIN_MUTEX_SCOPE: 'chat-export-test-' + process.pid },
  })
  return { status: r.status, stdout: r.stdout ?? '', stderr: r.stderr ?? '' }
}

test('lab chat-export rejects every invalid argument form with exit code 2 and one usage line', () => {
  for (const args of [
    ['lab', '--domain', 'chat-export'],
    ['lab', '--domain', 'chat-export', '--name'],
    ['lab', '--domain', 'chat-export', '--name', ''],
    ['lab', '--domain', 'chat-export', '--name', '群', '--limit'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--limit', '0'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--limit', '-1'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--limit', 'abc'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--limit', '1.5'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--limit', 'true'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--extra'],
    ['lab', '--domain', 'chat-export', '--name', '群', 'positional'],
    ['lab', '--domain', 'chat-export', '--name', '群', '--limit', '3', '--limit', '4'],
    ['lab', '--domain', 'chat-export', 'x'],
    ['lab', '--domain', 'chat-export', '--limit', '5'],
  ]) {
    const { status, stderr } = runCli(args)
    assert.equal(status, 2, args.join(' '))
    assert.ok(stderr.includes('用法：lab --domain chat-export --name <会话名> [--limit N]'), args.join(' '))
    assert.equal(stderr.trim().split(/\r?\n/).length, 1, args.join(' '))
  }
})

test('lab chat-export never dispatches with an invalid limit', () => {
  const { status } = runCli(['lab', '--domain', 'chat-export', '--name', '群', '--limit', 'x'])
  assert.equal(status, 2)
})

test('usage and help output never mention chat-export or weixin_chat_export', async () => {
  for (const args of [[], ['help']]) {
    const { status, stdout } = runCli(args)
    assert.ok(!stdout.includes('chat-export'), args.join(' ') + ' must not mention chat-export')
    assert.ok(!stdout.includes('chat_export'), args.join(' ') + ' must not mention chat_export')
    assert.equal(status, args.length === 0 ? 2 : 0)
  }
  const { CLI_DOMAINS } = await import('../src/cli/args.js')
  const { OPERATION_NAMES } = await import('../src/operations/registry.js')
  const { TOOL_NAMES } = await import('../src/mcp/toolDefs.js')
  assert.ok(!(CLI_DOMAINS as readonly string[]).includes('chat-export'))
  assert.ok(!OPERATION_NAMES.includes('weixin_chat_export'))
  assert.ok(!OPERATION_NAMES.some((n) => n.toLowerCase().includes('chat_export')))
  assert.ok(!TOOL_NAMES.includes('weixin_chat_export'))
})

test('lab chat-export parses valid flags and dispatches with default limit 100', async () => {
  const captured: ChatExportArgs[] = []
  const factory = (args: ChatExportArgs): WeixinOperation<ChatExportArgs> => {
    captured.push(args)
    const result: OperationResult = {
      success: true,
      code: 'OK',
      message: '已导出',
      effect: 'none',
      data: { count: 0, messages: [] },
      retryable: false,
      run_id: 'test-run',
    }
    return { name: 'fake_chat_export', execute: async () => result }
  }
  const logs: string[] = []
  const errors: string[] = []
  const origLog = console.log
  const origError = console.error
  console.log = (line: string) => logs.push(line)
  console.error = (line: string) => errors.push(line)
  try {
    const withLimit = await labCommand(
      parseArgs(['lab', '--domain', 'chat-export', '--name', '项目群', '--limit', '3']),
      { createChatExportOperation: factory },
    )
    assert.equal(withLimit, 0)
    const withoutLimit = await labCommand(
      parseArgs(['lab', '--domain', 'chat-export', '--name', '项目群']),
      { createChatExportOperation: factory },
    )
    assert.equal(withoutLimit, 0)
  } finally {
    console.log = origLog
    console.error = origError
  }
  assert.deepEqual(captured, [
    { name: '项目群', limit: 3 },
    { name: '项目群', limit: 100 },
  ])
  assert.equal(errors.length, 0)
  assert.equal(logs.length, 2)
  for (const line of logs) {
    const parsed = JSON.parse(line) as { success: boolean }
    assert.equal(parsed.success, true)
  }
})
