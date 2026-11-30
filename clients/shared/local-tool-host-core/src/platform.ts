/** Private trusted Main/Host platform bridge; never part of renderer H1. */
export interface SelectedPackageInput {
  selection_ref: string
  request_key: string
  instance_id: string
}
export interface SelectedOnlineRelease { plugin_id: string; version: string; require_installed: boolean }

export function validSelectedOnlineRelease(value: unknown): value is SelectedOnlineRelease {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const release = value as Record<string, unknown>
  return Object.keys(release).sort().join(',') === 'plugin_id,require_installed,version'
    && typeof release.plugin_id === 'string' && /^[a-z0-9][a-z0-9_.-]{0,63}$/.test(release.plugin_id)
    && typeof release.version === 'string' && /^(0|[1-9]\d{0,15})(\.(0|[1-9]\d{0,15})){2}$/.test(release.version)
    && release.version.split('.').every(component => Number.isSafeInteger(Number(component)))
    && typeof release.require_installed === 'boolean'
}

export interface SelectedPackageSnapshot {
  /** Main-owned immutable staging file. This is never supplied by renderer. */
  staged_path: string
  size: number
  /** SHA-256 hex of the entire outer .aidplugin.zip, not envelope.package_digest. */
  sha256: string
  /** Signed index entry preselected by Main. Absent for native offline imports. */
  online_release?: SelectedOnlineRelease
}
export interface RuntimePlatform {
  takeSelectedPackage(request: SelectedPackageInput): Promise<SelectedPackageSnapshot>
}
export interface RuntimePlatformRequest {
  kind: 'runtime_platform_request'
  id: string
  method: 'takeSelectedPackage'
  params: SelectedPackageInput
}
export interface RuntimePlatformResponse {
  kind: 'runtime_platform_response'
  id: string
  code: number
  error: string
  result: SelectedPackageSnapshot | null
}
