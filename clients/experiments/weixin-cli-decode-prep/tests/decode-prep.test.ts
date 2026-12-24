import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { createWeixinDecodePrepOperation } from '../src/operations/decodePrep.js'
import { CodedOperationError } from '../src/operations/types.js'

const ctx = { signal: new AbortController().signal, progress() {} }

test('decode-prep operation returns the DPAPI blob and database count from the driver', async () => {
  const calls: Array<{ script: string; useVisionProxy?: boolean }> = []
  const stages: string[] = []
  const operation = createWeixinDecodePrepOperation({
    runDriverFn: async (options) => {
      calls.push(options)
      return { ready: true, encrypted_key: 'BLOB', database_count: 3, data_root: 'R:\\root' }
    },
  })
  const result = await operation.execute({}, {
    signal: new AbortController().signal,
    progress: (p) => stages.push(p.stage),
  })
  assert.equal(result.success, true)
  assert.equal(result.code, 'OK')
  assert.equal(result.effect, 'none')
  assert.equal(result.data.encrypted_key, 'BLOB')
  assert.equal(result.data.database_count, 3)
  assert.equal(result.data.data_root, 'R:\\root')
  assert.ok(result.message.includes('3 个数据库'))
  assert.equal(calls.length, 1)
  assert.equal(calls[0]!.useVisionProxy, false)
  assert.ok(calls[0]!.script.endsWith('decode-prep.ps1'))
  assert.ok(stages.includes('execute'))
})

for (const code of ['CONTENT_UNAVAILABLE', 'WEIXIN_NOT_FOUND'] as const) {
  test(`decode-prep operation maps driver ${code} to 不能解码 with no side effect`, async () => {
    const operation = createWeixinDecodePrepOperation({
      runDriverFn: async () => {
        throw new CodedOperationError(code, '不能解码')
      },
    })
    const result = await operation.execute({}, ctx)
    assert.equal(result.success, false)
    assert.equal(result.code, code)
    assert.equal(result.message, '不能解码')
    assert.equal(result.effect, 'none')
  })
}

test('the embedded decode-prep engine recovers synthetic keys across alignment, references and failure stages',
  { skip: process.platform !== 'win32' }, () => {
    const dir = mkdtempSync(join(tmpdir(), 'weixin-decode-prep-'))
    const script = join(dir, 'test.ps1')
    const driver = fileURLToPath(new URL('../../drivers/ps1/decode-prep.ps1', import.meta.url)).replaceAll("'", "''")
    const root = dir.replaceAll("'", "''")
    try {
      writeFileSync(script, `\ufeff
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$driverPath = '${driver}'
$root = '${root}'
$text = [IO.File]::ReadAllText($driverPath)
$m = [regex]::Match($text, "(?s)Add-Type -TypeDefinition @'\\r?\\n(.*?)\\r?\\n'@")
if (-not $m.Success) { throw 'C# block not found in driver' }
Add-Type -TypeDefinition $m.Groups[1].Value

$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
function RandomBytes([int]$n) { $b = [byte[]]::new($n); $rng.GetBytes($b); return $b }
function HexOf([byte[]]$b) { return -join ($b | ForEach-Object { $_.ToString('x2') }) }
function Put([byte[]]$buf, [int]$off, [byte[]]$data) { [System.Buffer]::BlockCopy($data, 0, $buf, $off, $data.Length) }
function PutInt([byte[]]$buf, [int]$off, [int]$v) { Put $buf $off ([BitConverter]::GetBytes([int]$v)) }
function PutU64([byte[]]$buf, [int]$off, [UInt64]$v) { Put $buf $off ([BitConverter]::GetBytes([UInt64]$v)) }
function Xor32([byte[]]$key, [byte[]]$mask) {
  $out = [byte[]]::new(32)
  for ($i = 0; $i -lt 32; $i++) { $out[$i] = $key[$i] -bxor $mask[$i] }
  return $out
}
function New-Mask {
  while ($true) {
    $mask = RandomBytes 32
    $set = New-Object 'System.Collections.Generic.HashSet[byte]'
    foreach ($b in $mask) { [void]$set.Add($b) }
    if ($set.Count -ge 24) { return $mask }
  }
}
function New-Ct([byte[]]$key, [byte[]]$iv, [byte[]]$plain) {
  $aes = [Security.Cryptography.Aes]::Create()
  $aes.Key = $key; $aes.IV = $iv
  $aes.Mode = [Security.Cryptography.CipherMode]::CBC
  $aes.Padding = [Security.Cryptography.PaddingMode]::None
  $enc = $aes.CreateEncryptor()
  try { return $enc.TransformFinalBlock($plain, 0, 16) } finally { $enc.Dispose(); $aes.Dispose() }
}
function Header-Block([int]$b2, [int]$b3, [int]$b0) {
  $block = RandomBytes 16
  $block[0] = [byte]$b0; $block[1] = 0; $block[2] = [byte]$b2; $block[3] = [byte]$b3
  $block[4] = 0x50; $block[5] = 0x40; $block[6] = 0x20; $block[7] = 0x20
  return $block
}
function New-DbPage([byte[]]$key, [byte[]]$salt, [int]$size) {
  $iv = RandomBytes 16
  $block = Header-Block 2 2 0x10
  $ct = New-Ct $key $iv $block
  while ($ct[0] -eq 0 -or $iv[0] -eq 0) { $iv = RandomBytes 16; $ct = New-Ct $key $iv $block }
  $page = [byte[]]::new($size)
  $rng.GetBytes($page)
  Put $page 0 $salt
  Put $page 16 $ct
  Put $page 4016 $iv
  $page[4032] = 0xA5
  return $page
}
function New-Segment([UInt64]$base, [int]$size) {
  $seg = [WeixinDecodePrep.Segment]::new()
  $seg.Base = $base
  $seg.Data = [byte[]]::new($size)
  return $seg
}
function Random-Fill([WeixinDecodePrep.Segment]$seg) { $rng.GetBytes($seg.Data); return $seg }
function Big-Segment {
  $seg = New-Segment 268435456 10485760
  Put $seg.Data 5242880 (RandomBytes 5242880)
  return $seg
}
function New-CodecCtx([WeixinDecodePrep.Segment]$seg, [int]$off, [UInt64]$saltAddr, [UInt64]$ctxA, [UInt64]$ctxB) {
  $d = $seg.Data
  Put $d ($off + 4) ([byte[]]@(0x00, 0xE8, 0x03, 0x00, 0x02, 0x00, 0x00, 0x00))
  PutInt $d ($off + 0x10) 32
  PutInt $d ($off + 0x1C) 4096
  PutInt $d ($off + 0x24) 80
  PutU64 $d ($off + 0x48) $saltAddr
  PutU64 $d ($off + 0x68) $ctxA
  PutU64 $d ($off + 0x70) $ctxB
}
function New-CipherCtx([WeixinDecodePrep.Segment]$seg, [int]$ctxOff, [int]$keyOff, [byte[]]$maskedKey) {
  $d = $seg.Data
  PutInt $d $ctxOff 0
  PutInt $d ($ctxOff + 4) 0
  PutU64 $d ($ctxOff + 8) ($seg.Base + [UInt64]$keyOff)
  Put $d $keyOff $maskedKey
}
function New-Snapshot([WeixinDecodePrep.Segment[]]$segments) {
  $snap = [WeixinDecodePrep.Snapshot]::new()
  $snap.Segments = $segments
  return $snap
}
function Write-Db([string]$name, [byte[]]$page, [string]$relative) {
  $dbRoot = Join-Path $root $name
  $dbPath = Join-Path $dbRoot $relative
  [void](New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dbPath))
  [IO.File]::WriteAllBytes($dbPath, $page)
  return $dbRoot
}
function Out-Row([WeixinDecodePrep.Outcome]$outcome, [string]$expectPath, [byte[]]$expectSalt, [byte[]]$expectKey) {
  $dbs = @($outcome.Databases)
  $row = @{ ready = $outcome.Ready; stage = $outcome.Stage; count = $dbs.Count; groups = $outcome.Groups }
  if ($dbs.Count -gt 0) {
    $row.path = $dbs[0].Path
    $row.saltOk = ($dbs[0].Salt -eq (HexOf $expectSalt))
    $row.keyOk = ($dbs[0].Key -eq (HexOf $expectKey))
  }
  return $row
}
function Single-Db([int]$maskDelta) {
  $key = RandomBytes 32
  $salt = RandomBytes 16
  $dbRoot = Write-Db ('delta' + $maskDelta) (New-DbPage $key $salt 4096) 'acct\\db_storage\\x\\y.db'
  $mask = New-Mask
  $seg1 = New-Segment 1048576 65536
  Put $seg1.Data 0x200 $salt
  New-CodecCtx $seg1 0x100 ($seg1.Base + [UInt64]0x200) ($seg1.Base + [UInt64]0x300) ([UInt64]0)
  New-CipherCtx $seg1 0x300 0x340 (Xor32 $key $mask)
  $maskSeg = Random-Fill (New-Segment 2097152 1048576)
  Put $maskSeg.Data (0x8000 + $maskDelta) $mask
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  return Out-Row $outcome 'acct\\db_storage\\x\\y.db' $salt $key
}
function Two-Db {
  $key1 = RandomBytes 32; $salt1 = RandomBytes 16
  $key2 = RandomBytes 32; $salt2 = RandomBytes 16
  $staleKey = RandomBytes 32
  $dbRoot = Write-Db 'twodb' (New-DbPage $key1 $salt1 4096) 'acct\\db_storage\\a\\one.db'
  [void](Write-Db 'twodb' (New-DbPage $key2 $salt2 12288) 'acct\\db_storage\\sub\\two.db')
  $mask = New-Mask
  $seg1 = New-Segment 1048576 65536
  Put $seg1.Data 0x200 $salt1
  Put $seg1.Data 0x500 $salt2
  New-CodecCtx $seg1 0x100 ($seg1.Base + [UInt64]0x200) ($seg1.Base + [UInt64]0x300) ([UInt64]0)
  New-CipherCtx $seg1 0x300 0x340 (Xor32 $key1 $mask)
  New-CodecCtx $seg1 0x400 ($seg1.Base + [UInt64]0x500) ($seg1.Base + [UInt64]0x600) ($seg1.Base + [UInt64]0x700)
  New-CipherCtx $seg1 0x600 0x640 (Xor32 $staleKey $mask)
  New-CipherCtx $seg1 0x700 0x740 (Xor32 $key2 $mask)
  $maskSeg = Random-Fill (New-Segment 2097152 1048576)
  Put $maskSeg.Data 0x8000 $mask
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  $dbs = @($outcome.Databases)
  $one = @($dbs | Where-Object { $_.Path -eq 'acct\\db_storage\\a\\one.db' })
  $two = @($dbs | Where-Object { $_.Path -eq 'acct\\db_storage\\sub\\two.db' })
  return @{
    ready = $outcome.Ready; stage = $outcome.Stage; count = $dbs.Count
    oneOk = ($one.Count -eq 1 -and $one[0].Salt -eq (HexOf $salt1) -and $one[0].Key -eq (HexOf $key1))
    twoOk = ($two.Count -eq 1 -and $two[0].Salt -eq (HexOf $salt2) -and $two[0].Key -eq (HexOf $key2))
  }
}
function Mask-Missing {
  $key = RandomBytes 32
  $salt = RandomBytes 16
  $dbRoot = Write-Db 'nomask' (New-DbPage $key $salt 4096) 'acct\\db_storage\\x\\y.db'
  $seg1 = New-Segment 1048576 65536
  Put $seg1.Data 0x200 $salt
  New-CodecCtx $seg1 0x100 ($seg1.Base + [UInt64]0x200) ($seg1.Base + [UInt64]0x300) ([UInt64]0)
  New-CipherCtx $seg1 0x300 0x340 (Xor32 $key (RandomBytes 32))
  $maskSeg = Random-Fill (New-Segment 2097152 1048576)
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  return @{ ready = $outcome.Ready; stage = $outcome.Stage; count = @($outcome.Databases).Count }
}
function No-Reference {
  $dbRoot = Join-Path $root 'noref'
  [void](New-Item -ItemType Directory -Force -Path $dbRoot)
  $seg1 = Random-Fill (New-Segment 1048576 65536)
  $maskSeg = Random-Fill (New-Segment 2097152 1048576)
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  return @{ ready = $outcome.Ready; stage = $outcome.Stage; count = @($outcome.Databases).Count; groups = $outcome.Groups }
}
function Wrong-Key-Page {
  $key = RandomBytes 32
  $salt = RandomBytes 16
  $wrongKey = RandomBytes 32
  $dbRoot = Write-Db 'wrongkey' (New-DbPage $wrongKey $salt 4096) 'acct\\db_storage\\x\\y.db'
  $mask = New-Mask
  $seg1 = New-Segment 1048576 65536
  Put $seg1.Data 0x200 $salt
  New-CodecCtx $seg1 0x100 ($seg1.Base + [UInt64]0x200) ($seg1.Base + [UInt64]0x300) ([UInt64]0)
  New-CipherCtx $seg1 0x300 0x340 (Xor32 $key $mask)
  $maskSeg = Random-Fill (New-Segment 2097152 1048576)
  Put $maskSeg.Data 0x8000 $mask
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  return @{ ready = $outcome.Ready; stage = $outcome.Stage; count = @($outcome.Databases).Count }
}
function Cross-Chunk([int]$maskOffset) {
  $key = RandomBytes 32
  $salt = RandomBytes 16
  $dbRoot = Write-Db ('cross' + $maskOffset) (New-DbPage $key $salt 4096) 'acct\\db_storage\\x\\y.db'
  $mask = New-Mask
  $seg1 = New-Segment 1048576 65536
  Put $seg1.Data 0x200 $salt
  New-CodecCtx $seg1 0x100 ($seg1.Base + [UInt64]0x200) ($seg1.Base + [UInt64]0x300) ([UInt64]0)
  New-CipherCtx $seg1 0x300 0x340 (Xor32 $key $mask)
  $maskSeg = Random-Fill (New-Segment 2097152 4259840)
  Put $maskSeg.Data $maskOffset $mask
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  return Out-Row $outcome 'acct\\db_storage\\x\\y.db' $salt $key
}
function Zero-Byte-Page {
  $key = RandomBytes 32
  $salt = RandomBytes 16
  $iv = RandomBytes 16
  $iv[0] = 0
  $block = Header-Block 2 2 0x10
  $ct = New-Ct $key $iv $block
  $tries = 0
  while ($ct[0] -ne 0 -and $tries -lt 65536) {
    $fresh = RandomBytes 15
    for ($i = 1; $i -lt 16; $i++) { $iv[$i] = $fresh[$i - 1] }
    $ct = New-Ct $key $iv $block
    $tries++
  }
  if ($ct[0] -ne 0) { throw 'zero-byte page fixture failed to hit a zero first cipher byte' }
  $page = [byte[]]::new(4096)
  $rng.GetBytes($page)
  Put $page 0 $salt
  Put $page 16 $ct
  Put $page 4016 $iv
  $dbRoot = Write-Db 'zerobyte' $page 'acct\\db_storage\\x\\y.db'
  $mask = New-Mask
  $seg1 = New-Segment 1048576 65536
  Put $seg1.Data 0x200 $salt
  New-CodecCtx $seg1 0x100 ($seg1.Base + [UInt64]0x200) ($seg1.Base + [UInt64]0x300) ([UInt64]0)
  New-CipherCtx $seg1 0x300 0x340 (Xor32 $key $mask)
  $maskSeg = Random-Fill (New-Segment 2097152 1048576)
  Put $maskSeg.Data 0x8000 $mask
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  return Out-Row $outcome 'acct\\db_storage\\x\\y.db' $salt $key
}
function Blank-Page {
  $key = RandomBytes 32
  $salt = RandomBytes 16
  $page = [byte[]]::new(4096)
  Put $page 0 $salt
  $dbRoot = Write-Db 'blank' $page 'acct\\db_storage\\x\\y.db'
  $mask = New-Mask
  $seg1 = New-Segment 1048576 65536
  Put $seg1.Data 0x200 $salt
  New-CodecCtx $seg1 0x100 ($seg1.Base + [UInt64]0x200) ($seg1.Base + [UInt64]0x300) ([UInt64]0)
  New-CipherCtx $seg1 0x300 0x340 (Xor32 $key $mask)
  $maskSeg = Random-Fill (New-Segment 2097152 1048576)
  Put $maskSeg.Data 0x8000 $mask
  $outcome = [WeixinDecodePrep.Engine]::Solve((New-Snapshot @($seg1, $maskSeg, (Big-Segment))), $dbRoot)
  return @{ ready = $outcome.Ready; stage = $outcome.Stage; count = @($outcome.Databases).Count; groups = $outcome.Groups }
}
function Aes-Judgement {
  $key = RandomBytes 32
  $iv = RandomBytes 16
  $aes = [WeixinDecodePrep.Aes256]::new()
  $res = @{}
  foreach ($v in @(@(1, 1), @(1, 2), @(2, 1), @(2, 2))) {
    $res["ok_$($v[0])_$($v[1])"] = $aes.Open($key, $iv, (New-Ct $key $iv (Header-Block $v[0] $v[1] 0x10)))
  }
  foreach ($v in @(@(3, 2), @(2, 3), @(3, 3), @(0, 2), @(2, 0))) {
    $res["bad_$($v[0])_$($v[1])"] = $aes.Open($key, $iv, (New-Ct $key $iv (Header-Block $v[0] $v[1] 0x10)))
  }
  $res.badFirst = $aes.Open($key, $iv, (New-Ct $key $iv (Header-Block 2 2 0x11)))
  $tail = Header-Block 2 2 0x10
  $tail[4] = 0x51; $tail[5] = 0x41; $tail[6] = 0x21; $tail[7] = 0x21
  $res.badTail = $aes.Open($key, $iv, (New-Ct $key $iv $tail))
  $res.randomCt = $aes.Open($key, $iv, (RandomBytes 16))
  return $res
}
$rows = @{}
$rows.aligned = Single-Db 0
$rows.unaligned = Single-Db 1
$rows.twoDb = Two-Db
$rows.maskMissing = Mask-Missing
$rows.noReference = No-Reference
$rows.wrongKey = Wrong-Key-Page
$rows.crossAligned = Cross-Chunk 4194288
$rows.crossUnaligned = Cross-Chunk 4194303
$rows.zeroByte = Zero-Byte-Page
$rows.blankPage = Blank-Page
$rows.aes = Aes-Judgement
ConvertTo-Json -Compress -Depth 6 -InputObject $rows
`, 'utf8')
      const result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', script],
        { encoding: 'utf8', timeout: 300_000, windowsHide: true })
      assert.equal(result.status, 0, result.stderr)
      const rows = JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)!) as Record<string, {
        ready?: boolean; stage?: string; count?: number; groups?: number; path?: string
        saltOk?: boolean; keyOk?: boolean; oneOk?: boolean; twoOk?: boolean
      } & Record<string, unknown>>

      assert.deepEqual(
        rows.aligned,
        { ready: true, stage: 'ready', count: 1, groups: 1, path: 'acct\\db_storage\\x\\y.db', saltOk: true, keyOk: true },
      )
      assert.deepEqual(
        rows.unaligned,
        { ready: true, stage: 'ready', count: 1, groups: 1, path: 'acct\\db_storage\\x\\y.db', saltOk: true, keyOk: true },
      )
      assert.equal(rows.twoDb!.ready, true)
      assert.equal(rows.twoDb!.stage, 'ready')
      assert.equal(rows.twoDb!.count, 2)
      assert.equal(rows.twoDb!.oneOk, true)
      assert.equal(rows.twoDb!.twoOk, true)
      assert.equal(rows.maskMissing!.ready, false)
      assert.equal(rows.maskMissing!.stage, 'mask-missing')
      assert.equal(rows.maskMissing!.count, 0)
      assert.equal(rows.noReference!.ready, false)
      assert.equal(rows.noReference!.stage, 'no-reference')
      assert.equal(rows.noReference!.count, 0)
      assert.equal(rows.noReference!.groups, 0)
      assert.equal(rows.wrongKey!.ready, false)
      assert.equal(rows.wrongKey!.stage, 'mask-missing')
      assert.equal(rows.wrongKey!.count, 0)
      assert.deepEqual(
        rows.crossAligned,
        { ready: true, stage: 'ready', count: 1, groups: 1, path: 'acct\\db_storage\\x\\y.db', saltOk: true, keyOk: true },
      )
      assert.deepEqual(
        rows.crossUnaligned,
        { ready: true, stage: 'ready', count: 1, groups: 1, path: 'acct\\db_storage\\x\\y.db', saltOk: true, keyOk: true },
      )
      assert.deepEqual(
        rows.zeroByte,
        { ready: true, stage: 'ready', count: 1, groups: 1, path: 'acct\\db_storage\\x\\y.db', saltOk: true, keyOk: true },
      )
      assert.deepEqual(
        rows.blankPage,
        { ready: false, stage: 'mask-missing', count: 0, groups: 1 },
      )
      const aes = rows.aes! as Record<string, boolean>
      for (const good of ['ok_1_1', 'ok_1_2', 'ok_2_1', 'ok_2_2']) assert.equal(aes[good], true, good)
      for (const bad of ['bad_3_2', 'bad_2_3', 'bad_3_3', 'bad_0_2', 'bad_2_0', 'badFirst', 'badTail', 'randomCt']) assert.equal(aes[bad], false, bad)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })
