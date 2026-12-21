import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { basename } from 'node:path'
import test from 'node:test'
import { readProcessFileVersion } from '../dist/index.js'

test('version belongs to the specified process image and matches PowerShell FileVersion', {
  skip: process.platform !== 'win32',
}, () => {
  // Read only this test's Node executable, never the user's application.
  const expected = execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    '(Get-Item -LiteralPath $env:TEST_NODE_IMAGE).VersionInfo.FileVersion'], {
    encoding: 'utf8', windowsHide: true, env: { ...process.env, TEST_NODE_IMAGE: process.execPath },
  }).trim()
  assert.ok(expected)
  assert.equal(readProcessFileVersion(process.pid, 'wrong.exe'), undefined)
  assert.equal(readProcessFileVersion(process.pid, basename(process.execPath).toUpperCase()), expected)
})
