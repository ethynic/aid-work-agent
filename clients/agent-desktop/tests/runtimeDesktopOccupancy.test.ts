import assert from 'node:assert/strict'
import test from 'node:test'
import type { Rectangle } from 'electron'
import { RuntimeDesktopOccupancy } from '../electron/runtimeDesktopOccupancy.js'

const settle = () => new Promise<void>(resolve => setImmediate(resolve))

function fixture() {
  const primary = { id: 1, bounds: { x: 0, y: 0, width: 1920, height: 1080 } }
  const secondary = { id: 2, bounds: { x: -1680, y: 50, width: 1680, height: 1050 } }
  let displays = { all: [primary, secondary], primaryId: primary.id }
  const windows: { bounds: Rectangle; shown: number; destroyed: boolean; url?: string; finish(): void }[] = []
  const occupancy = new RuntimeDesktopOccupancy({
    displays: () => displays,
    reportFailure: () => assert.fail('fixture overlay should not fail'),
    createWindow: bounds => {
      let finish!: () => void
      const ready = new Promise<void>(resolve => { finish = resolve })
      const window: typeof windows[number] = { bounds, shown: 0, destroyed: false, finish }
      windows.push(window)
      return {
        destroy() { window.destroyed = true },
        isDestroyed: () => window.destroyed,
        loadURL(url) { window.url = decodeURIComponent(url); return ready },
        setBounds(value) { window.bounds = value },
        showInactive() { window.shown++ },
      }
    },
  })
  return { occupancy, windows, primary, secondary,
    update(next: typeof displays) { displays = next; occupancy.syncDisplays() } }
}

test('the overlay uses full display bounds and the notice follows the current primary display', async () => {
  const { occupancy, windows, primary, secondary, update } = fixture()
  occupancy.setOccupied(false)
  assert.equal(windows.length, 0)
  occupancy.setOccupied(true)
  assert.deepEqual(windows.map(window => window.bounds), [primary.bounds, secondary.bounds])
  assert.match(windows[0]!.url!, /AID Runtime正在使用此电脑，请勿触碰键盘鼠标！/)
  assert.doesNotMatch(windows[1]!.url!, /AID Runtime正在使用此电脑/)
  assert.match(windows[0]!.url!, /prefers-reduced-motion:reduce/)
  windows.forEach(window => window.finish())
  await settle()
  assert.deepEqual(windows.map(window => window.shown), [1, 1])
  const rotated = { ...secondary, bounds: { x: 0, y: 0, width: 1050, height: 1680 } }
  update({ all: [rotated], primaryId: secondary.id })
  assert.ok(windows[0]!.destroyed && windows[1]!.destroyed)
  assert.deepEqual(windows[2]!.bounds, rotated.bounds)
  assert.match(windows[2]!.url!, /AID Runtime正在使用此电脑/)
})

test('late overlay loading after release, lock or suspend cannot display a stale window', async () => {
  const { occupancy, windows } = fixture()
  occupancy.setOccupied(true)
  occupancy.setLocked(true)
  occupancy.setSuspended(true)
  occupancy.setLocked(false)
  assert.equal(windows.length, 2, 'unlocking during suspend does not restore the overlay')
  occupancy.setSuspended(false)
  assert.equal(windows.length, 4, 'restore only while the real hold continues')
  occupancy.setOccupied(false)
  windows.forEach(window => window.finish())
  await settle()
  assert.ok(windows.every(window => window.destroyed && window.shown === 0))
})
