import type { Display, Rectangle } from 'electron'

const notice = 'AID Runtime正在使用此电脑，请勿触碰键盘鼠标！'
function pageUrl(primary: boolean): string {
  const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>
html,body { width:100%;height:100%;margin:0;overflow:hidden;background:transparent;pointer-events:none }
.edge { position:absolute;inset:0;box-shadow:inset 0 0 0 2px #2285ff,inset 0 0 22px 5px #2479f0ad;
  animation:breathe 2.8s ease-in-out infinite alternate }
.notice { position:absolute;top:10px;left:50%;transform:translateX(-50%);margin:0;
  box-sizing:border-box;width:max-content;max-width:calc(100% - 32px);padding:8px 16px;border-radius:8px;
  background:#003a8cf2;color:white;text-align:center;font:600 15px/1.45 "Microsoft YaHei UI","Segoe UI",sans-serif }
@keyframes breathe { from { opacity:.55 } to { opacity:1 } }
@media (prefers-reduced-motion:reduce) { .edge { animation:none } }
</style></head><body><div class="edge" aria-hidden="true"></div>${primary ? `<p class="notice">${notice}</p>` : ''}</body></html>`
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`
}

type OccupancyWindow = {
  destroy(): void
  isDestroyed(): boolean
  loadURL(url: string): Promise<void>
  setBounds(bounds: Rectangle): void
  showInactive(): void
}
type OccupancyDisplay = Pick<Display, 'id' | 'bounds'>

/** The shell window is independent. Only the owner of the desktop mutex changes occupied. */
export class RuntimeDesktopOccupancy {
  private occupied = false
  private locked = false
  private suspended = false
  private readonly windows = new Map<number, { window: OccupancyWindow; primary: boolean }>()

  constructor(private readonly ports: {
    displays(): { all: OccupancyDisplay[]; primaryId: number }
    createWindow(bounds: Rectangle): OccupancyWindow
    reportFailure(): void
  }) {}

  setOccupied(value: boolean): void { this.occupied = value; this.syncDisplays() }
  setLocked(value: boolean): void { this.locked = value; this.syncDisplays() }
  setSuspended(value: boolean): void { this.suspended = value; this.syncDisplays() }

  private remove(id: number): void {
    const entry = this.windows.get(id)
    this.windows.delete(id)
    if (entry && !entry.window.isDestroyed()) entry.window.destroy()
  }

  syncDisplays(): void {
    if (!this.occupied || this.locked || this.suspended) {
      for (const id of this.windows.keys()) this.remove(id)
      return
    }

    const { all, primaryId } = this.ports.displays()
    const displayIds = new Set(all.map(display => display.id))
    for (const id of this.windows.keys()) if (!displayIds.has(id)) this.remove(id)
    for (const display of all) {
      const primary = display.id === primaryId
      const existing = this.windows.get(display.id)
      try {
        if (existing && !existing.window.isDestroyed() && existing.primary === primary) {
          existing.window.setBounds(display.bounds)
          continue
        }
        this.remove(display.id)
        const window = this.ports.createWindow(display.bounds)
        this.windows.set(display.id, { window, primary })
        void window.loadURL(pageUrl(primary)).then(() => {
          if (this.windows.get(display.id)?.window === window && !window.isDestroyed()) window.showInactive()
        }).catch(() => {
          if (this.windows.get(display.id)?.window !== window) return
          this.remove(display.id)
          this.ports.reportFailure()
        })
      } catch {
        this.remove(display.id)
        this.ports.reportFailure()
      }
    }
  }
}
