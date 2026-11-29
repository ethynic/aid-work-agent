import { createHash, createPublicKey, verify, type KeyObject } from 'node:crypto'
import { parseTree, type Node as JsonNode, type ParseError } from 'jsonc-parser'

export const MAX_RELEASE_BYTES = 512 * 1024 * 1024
const MAX_PAYLOAD_BYTES = 384 * 1024
export const MAX_ENVELOPE_BYTES = 530 * 1024
const digestPattern = /^[a-f0-9]{64}$/
const idPattern = /^[a-z0-9][a-z0-9_.-]{0,63}$/
const namePattern = /^[A-Za-z0-9][A-Za-z0-9._-]{0,179}$/
const tenantPattern = /^[^\x00-\x1f\x7f]{1,128}$/u
const devicePattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/
const versionPattern = /^(?:0|[1-9][0-9]{0,15})\.(?:0|[1-9][0-9]{0,15})\.(?:0|[1-9][0-9]{0,15})$/

export type ReleaseChannel = 'production' | 'acceptance'
export interface RuntimeReleaseEntry {
  kind: 'runtime' | 'plugin'
  id: string
  version: string
  artifact_id: string
  filename: string
  platform: 'win-x64'
  bytes: number
  sha256: string
  install_mode: 'manual' | 'plugin'
  min_runtime_version?: string
  max_runtime_version?: string
  min_host_version?: string
}

export interface RuntimeReleaseIndex {
  tenantId: string
  sequence: number
  expiresAt: number
  digest: string
  entries: RuntimeReleaseEntry[]
}

export class RuntimeReleaseError extends Error {}

const object = (input: unknown): input is Record<string, unknown> => !!input && typeof input === 'object' && !Array.isArray(input)
const fields = (input: Record<string, unknown>, required: readonly string[], optional: readonly string[] = []) =>
  required.every(key => Object.hasOwn(input, key)) && Object.keys(input).every(key => required.includes(key) || optional.includes(key))

function base64(input: unknown, maximum: number): Buffer {
  if (typeof input !== 'string' || !input || input.length > Math.ceil(maximum / 3) * 4) throw new RuntimeReleaseError('发行签名格式无效。')
  const bytes = Buffer.from(input, 'base64')
  if (!bytes.length || bytes.length > maximum || bytes.toString('base64') !== input) throw new RuntimeReleaseError('发行签名格式无效。')
  return bytes
}

export function releasePublicKey(value: string): KeyObject {
  const raw = base64(value, 32)
  if (raw.length !== 32) throw new RuntimeReleaseError('发行公钥格式无效。')
  const der = Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), raw])
  return createPublicKey({ key: der, format: 'der', type: 'spki' })
}

export function validReleaseVersion(value: unknown): value is string {
  return typeof value === 'string' && versionPattern.test(value) && value.split('.').every(part => Number.isSafeInteger(Number(part)))
}

export function compareReleaseVersions(left: string, right: string): number {
  const a = left.split('.').map(Number)
  const b = right.split('.').map(Number)
  return a[0]! - b[0]! || a[1]! - b[1]! || a[2]! - b[2]!
}

const requiredEntryFields = ['kind', 'id', 'version', 'artifact_id', 'filename', 'platform', 'bytes', 'sha256', 'install_mode']
const optionalEntryFields = ['min_runtime_version', 'max_runtime_version', 'min_host_version']

function releaseEntry(input: unknown): RuntimeReleaseEntry {
  if (!object(input) || !fields(input, requiredEntryFields, optionalEntryFields)
      || (input.kind !== 'runtime' && input.kind !== 'plugin') || input.platform !== 'win-x64'
      || !validReleaseVersion(input.version) || typeof input.artifact_id !== 'string' || !digestPattern.test(input.artifact_id)
      || input.sha256 !== input.artifact_id || typeof input.bytes !== 'number' || !Number.isSafeInteger(input.bytes)
      || input.bytes < 1 || input.bytes > MAX_RELEASE_BYTES || typeof input.id !== 'string'
      || typeof input.filename !== 'string' || !namePattern.test(input.filename)
      || optionalEntryFields.some(key => Object.hasOwn(input, key) && !validReleaseVersion(input[key]))) {
    throw new RuntimeReleaseError('发行条目格式无效。')
  }
  if (input.kind === 'runtime'
      ? input.id !== 'runtime' || input.install_mode !== 'manual' || !input.filename.endsWith('.exe')
      : !idPattern.test(input.id) || input.install_mode !== 'plugin' || !input.filename.endsWith('.aidplugin.zip')) {
    throw new RuntimeReleaseError('发行制品类型无效。')
  }
  const entry = input as unknown as RuntimeReleaseEntry
  if (entry.min_runtime_version && entry.max_runtime_version && compareReleaseVersions(entry.min_runtime_version, entry.max_runtime_version) > 0) {
    throw new RuntimeReleaseError('发行兼容版本范围无效。')
  }
  return entry
}

function parseJson(bytes: Uint8Array): unknown {
  try {
    const source = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes)
    const errors: ParseError[] = []
    const root = parseTree(source, errors, { disallowComments: true, allowTrailingComma: false })
    if (!root || errors.length) throw new Error('Invalid release JSON')
    const visit = (node: JsonNode, depth: number): void => {
      if (depth > 8) throw new Error('Invalid release JSON depth')
      if (node.type === 'object') {
        const names = node.children?.map(property => property.children?.[0]?.value) ?? []
        if (new Set(names).size !== names.length) throw new Error('Duplicate release JSON field')
      }
      if (node.type === 'number' && !/^(0|[1-9][0-9]*)$/.test(source.slice(node.offset, node.offset + node.length))) {
        throw new Error('Invalid release integer')
      }
      for (const child of node.children ?? []) visit(child, depth + 1)
    }
    visit(root, 0)
    return JSON.parse(source)
  }
  catch { throw new RuntimeReleaseError('发行索引格式无效。') }
}

export function verifyReleaseIndex(
  raw: Uint8Array, key: KeyObject, expected: { channel: ReleaseChannel; deviceId: string; now: number },
): RuntimeReleaseIndex {
  if (raw.length > MAX_ENVELOPE_BYTES) throw new RuntimeReleaseError('发行索引大小超出限制。')
  const envelope = parseJson(raw)
  if (!object(envelope) || !fields(envelope, ['payload', 'signature'])) throw new RuntimeReleaseError('发行签名格式无效。')
  const payload = base64(envelope.payload, MAX_PAYLOAD_BYTES)
  const signature = base64(envelope.signature, 64)
  if (signature.length !== 64 || key.asymmetricKeyType !== 'ed25519' || !verify(null, payload, key, signature)) {
    throw new RuntimeReleaseError('发行索引验签失败。')
  }
  const index = parseJson(payload)
  if (!object(index) || !fields(index, ['schema_version', 'product', 'channel', 'tenant_id', 'sequence', 'expires_at', 'entries'], ['device_ids'])
      || index.schema_version !== 1 || index.product !== 'aid-runtime' || index.channel !== expected.channel
      || typeof index.tenant_id !== 'string' || !tenantPattern.test(index.tenant_id)
      || typeof index.sequence !== 'number' || !Number.isSafeInteger(index.sequence) || index.sequence < 1
      || typeof index.expires_at !== 'number' || !Number.isSafeInteger(index.expires_at) || index.expires_at <= expected.now
      || !Array.isArray(index.entries) || index.entries.length > 256) {
    throw new RuntimeReleaseError('发行索引无效、已过期或不适用于此发行通道。')
  }
  if (Object.hasOwn(index, 'device_ids')) {
    const ids = index.device_ids
    if (!Array.isArray(ids) || ids.some(id => typeof id !== 'string' || !devicePattern.test(id))
        || new Set(ids).size !== ids.length || ids.length > 4096 || (ids.length > 0 && !ids.includes(expected.deviceId))) {
      throw new RuntimeReleaseError('发行索引不适用于此设备。')
    }
  }
  const entries = index.entries.map(releaseEntry)
  if (new Set(entries.map(entry => entry.artifact_id)).size !== entries.length
      || new Set(entries.map(entry => [entry.kind, entry.id, entry.version].join('/'))).size !== entries.length) {
    throw new RuntimeReleaseError('发行索引包含重复的制品。')
  }
  return {
    tenantId: index.tenant_id, sequence: index.sequence, expiresAt: index.expires_at,
    digest: createHash('sha256').update(payload).digest('hex'), entries,
  }
}

export function compatibleRelease(entry: RuntimeReleaseEntry, runtimeVersion: string, hostVersion: string | undefined): boolean {
  return validReleaseVersion(runtimeVersion)
    && (!entry.min_runtime_version || compareReleaseVersions(runtimeVersion, entry.min_runtime_version) >= 0)
    && (!entry.max_runtime_version || compareReleaseVersions(runtimeVersion, entry.max_runtime_version) <= 0)
    && (!entry.min_host_version || (validReleaseVersion(hostVersion) && compareReleaseVersions(hostVersion, entry.min_host_version) >= 0))
}
