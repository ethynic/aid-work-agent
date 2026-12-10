export interface RuntimeReleasePreferences { runtime: boolean; plugins: boolean }
export interface RuntimeCatalogEntry {
  id: string
  version: string
  installedVersion?: string
  action: 'install' | 'upgrade' | 'installed'
}
export interface RuntimeReleaseView {
  channel: 'production' | 'acceptance'
  currentVersion: string
  preferences: RuntimeReleasePreferences
  available: boolean
  busy: boolean
  catalog: RuntimeCatalogEntry[]
  runtime?: { version: string; status: 'available' | 'downloading' | 'downloaded'; percent?: number }
  plugin?: { id: string; version: string; status: 'downloading' | 'waiting' | 'installing' | 'installed'; percent?: number }
  install?: { version: string; status: 'awaiting' | 'completed' }
  message?: string
}
export interface RuntimeReleasePort {
  getState(): Promise<RuntimeReleaseView>
  onState(callback: (view: RuntimeReleaseView) => void): () => void
  check(): Promise<void>
  savePreferences(value: RuntimeReleasePreferences): Promise<void>
  downloadRuntime(): Promise<void>
  openInstaller(version: string): Promise<void>
  installPlugin(value: { id: string; version: string }): Promise<void>
}
