import { PagePostconditionError } from '../src/main/operations/pageOperation.js'
import assert from 'node:assert/strict'
import test from 'node:test'
import { PageNavigator, NavError } from '../src/main/boss/PageNavigator.js'
import { WinClickError } from '../src/main/input/WinMouseClicker.js'
import { mapExecutorError } from '../src/main/operations/errorMapping.js'
import type { DomSnapshot, ClickPoint } from '../src/main/boss/domSnapshot.js'

/**
 * 构造单文档 snapshot：node 0 根（视口 1917x1905），items 为各文本节点 bounds。
 * 真机参考（2026-08-05 沟通页实测）：侧栏「推荐牛人」cx=114、「沟通」cx=93；
 * 顶部诱饵「沟通」cx=303、「推荐牛人」cx=324（必须被 x<200 侧栏区过滤）。
 */
function navSnap(items: Array<{ text: string; bounds: [number, number, number, number] }>): DomSnapshot {
  const idx = [0, ...items.map((_, i) => i + 1)]
  // 相同文案共享一个 string table 下标（与真实 DOMSnapshot interning 一致）
  const stringIds = items.map((it) => 1 + items.findIndex((o) => o.text === it.text))
  return {
    strings: ['', ...items.map((it) => it.text).filter((t, i, arr) => arr.indexOf(t) === i)],
    documents: [
      {
        nodes: {
          nodeValue: { index: idx, value: [0, ...stringIds] },
          contentDocumentIndex: { index: [], value: [] },
        },
        layout: {
          nodeIndex: idx,
          bounds: [[0, 0, 1917, 1905], ...items.map((it) => it.bounds)],
        },
      },
    ],
  }
}

function deps(
  snaps: DomSnapshot[],
  urls: string[],
  opts: { navigateUrls?: string[]; noPageNavigate?: boolean; clickThrows?: Error } = {},
) {
  let snapCall = 0
  let urlCall = 0
  const clicks: ClickPoint[] = []
  const navigatedTo: string[] = []
  const baseDeps = {
    snapshot: async () => snaps[Math.min(snapCall++, snaps.length - 1)]!,
    click: async (p: ClickPoint) => {
      if (opts.clickThrows) throw opts.clickThrows
      clicks.push(p)
    },
    getUrl: async () => urls[Math.min(urlCall++, urls.length - 1)]!,
    sleep: async () => {},
  }
  // 页内导航兜底（可选能力）：记录导航目标，可选地把后续 URL 切到导航后的地址；
  // noPageNavigate 模拟旧测试替身/精简会话（无导航能力）
  const d = opts.noPageNavigate
    ? baseDeps
    : {
        ...baseDeps,
        pageNavigate: async (url: string) => {
          navigatedTo.push(url)
          if (opts.navigateUrls) urls.push(...opts.navigateUrls)
        },
      }
  return { clicks, navigatedTo, deps: d }
}

const CHAT_URL = 'https://www.zhipin.com/web/chat/index'
const RECOMMEND_URL = 'https://www.zhipin.com/web/chat/recommend'
const TOOLBAR = navSnap([{ text: '筛选·2', bounds: [1450, 72, 70, 32] }])
const LOGIN = navSnap([{ text: 'BOSS直聘APP扫码登录', bounds: [860, 240, 250, 35] }])
const MENU_RECOMMEND = { text: '推荐牛人', bounds: [64, 212, 100, 32] as [number, number, number, number] } // 中心 (114,228)
const DECOY_RECOMMEND = { text: '推荐牛人', bounds: [284, 14, 80, 32] as [number, number, number, number] } // 顶部诱饵 (324,30)

test('从沟通页跳推荐牛人：点侧栏菜单（顶部同文案诱饵被排除），URL 校验通过', async () => {
  const { clicks, deps: d } = deps(
    [navSnap([MENU_RECOMMEND, DECOY_RECOMMEND]), TOOLBAR],
    [CHAT_URL, RECOMMEND_URL],
  )
  const nav = new PageNavigator(d)
  const result = await nav.navigate('recommend')
  assert.equal(result.clicked, true)
  assert.equal(result.via, 'menu')
  // 点的必须是侧栏那个 (114,228)，不是顶部诱饵 (324,30)
  assert.deepEqual(clicks, [{ x: 114, y: 228 }])
})

test('已在目标页：跳过点击（幂等，不打扰列表滚动位置）', async () => {
  const { clicks, deps: d } = deps([TOOLBAR], [RECOMMEND_URL])
  const nav = new PageNavigator(d)
  const result = await nav.navigate('recommend')
  assert.equal(result.clicked, false)
  assert.equal(result.via, 'already')
  assert.equal(clicks.length, 0)
})

test('冷启动推荐地址先显示加载页和隐藏筛选，直至工具栏可见才成功', async () => {
  const loading = navSnap([{ text: '加载中', bounds: [400, 80, 100, 20] }])
  loading.strings.push('筛选')
  const hidden = navSnap([{ text: '筛选', bounds: [2000, 90, 70, 30] }])
  const ready = structuredClone(TOOLBAR)
  ready.strings.push('BOSS直聘APP扫码登录')
  const { clicks, deps: d } = deps([loading, hidden, ready], [RECOMMEND_URL])
  let waits = 0
  const result = await new PageNavigator({ ...d, sleep: async () => { waits++ } }).navigate('recommend')
  assert.equal(result.via, 'already')
  assert.equal(waits, 2)
  assert.deepEqual(clicks, [])
})

test('启动后、菜单点击或直跳后出现扫码登录均不可报成功或重发导航', async () => {
  for (const via of ['already', 'menu', 'url-jump']) {
    const snaps = [navSnap([]), LOGIN]
    if (via !== 'already') snaps.unshift(navSnap([MENU_RECOMMEND]))
    const urls = via === 'already' ? [RECOMMEND_URL] : [CHAT_URL, via === 'menu' ? RECOMMEND_URL : CHAT_URL]
    const { clicks, navigatedTo, deps: d } = deps(snaps, urls, { navigateUrls: [RECOMMEND_URL] })
    await assert.rejects(new PageNavigator(d).navigate('recommend'), { code: 'NOT_LOGGED_IN' })
    assert.equal(clicks.length, via === 'already' ? 0 : 1)
    assert.equal(navigatedTo.length, via === 'url-jump' ? 1 : 0)
  }
})

test('同一行连续的 BOSS直聘APP 和扫码登录标题即使被 span 拆开也应停止', async () => {
  const title = navSnap([
    { text: 'BOSS直聘 APP', bounds: [710, 205, 145, 32] },
    { text: '扫码登录', bounds: [856, 206, 96, 31] },
  ])
  const { clicks, deps: d } = deps([title], [RECOMMEND_URL])
  await assert.rejects(new PageNavigator(d).navigate('recommend'), { code: 'NOT_LOGGED_IN' })
  assert.deepEqual(clicks, [])
})

test('同文案位于聊天区、隐藏、跨文档、不同行或相距很远均不能证明登录依赖', async () => {
  for (const mode of ['chat', 'hidden', 'frame', 'row', 'gap']) {
    const snap = navSnap([
      { text: 'BOSS直聘APP', bounds: [710, 205, 145, 32] },
      { text: '扫码登录', bounds: [mode === 'gap' ? 1200 : 855, mode === 'row' ? 325 : 205, 96, 32] },
      MENU_RECOMMEND,
    ])
    const doc = snap.documents[0]!
    if (mode === 'chat') {
      snap.strings.push('class', 'conversation-message')
      doc.nodes.attributes = [[4, 5]]
      doc.nodes.parentIndex = [-1, 0, 0, 0]
    } else if (mode === 'hidden') {
      snap.strings.push('hidden')
      doc.layout.styles = [[], [], [0, 0, 0, 0, 0, 4]]
    } else if (mode === 'frame') {
      doc.nodes.nodeValue = [0, 1, 0, 3]
      doc.nodes.contentDocumentIndex = { index: [2], value: [1] }
      snap.documents.push({ nodes: { nodeValue: [0, 2], contentDocumentIndex: [] },
        layout: { nodeIndex: [0, 1], bounds: [[0, 0, 96, 32], [0, 0, 96, 32]] } })
    }
    const { clicks, deps: d } = deps([snap, TOOLBAR], [CHAT_URL, RECOMMEND_URL])
    assert.equal((await new PageNavigator(d).navigate('recommend')).via, 'menu')
    assert.equal(clicks.length, 1)
  }
})

test('菜单定位前识别实际扫码登录页，零输入', async () => {
  const { clicks, deps: d } = deps([LOGIN], ['https://www.zhipin.com/web/user/'])
  await assert.rejects(new PageNavigator(d).navigate('recommend'), { code: 'NOT_LOGGED_IN' })
  assert.deepEqual(clicks, [])
})

test('等待工具栏期间取消、跳登录或长期无可见筛选均不会点击', async () => {
  for (const mode of ['abort', 'login', 'timeout']) {
    const signal = new AbortController()
    const urls = mode === 'login' ? [RECOMMEND_URL, 'https://www.zhipin.com/web/user/login'] : [RECOMMEND_URL]
    const hidden = navSnap([])
    hidden.strings.push('筛选')
    hidden.documents.push(TOOLBAR.documents[0]!)
    const { clicks, deps: d } = deps([hidden], urls)
    let waits = 0
    const navigator = new PageNavigator({ ...d, signal: signal.signal, sleep: async () => {
      if (mode === 'abort') signal.abort()
      assert.ok(++waits < 50)
    } })
    await assert.rejects(navigator.navigate('recommend'), error =>
      mapExecutorError(error).code === (mode === 'abort' ? 'CANCELLED' : mode === 'login' ? 'NOT_LOGGED_IN' : 'UI_CHANGED'))
    assert.deepEqual(clicks, [])
  }
})

test('页面没有菜单文案 → 直接报错交共用恢复，零普通重试', async () => {
  const { clicks, navigatedTo, deps: d } = deps([navSnap([])], [CHAT_URL], { navigateUrls: [RECOMMEND_URL] })
  await assert.rejects(new PageNavigator(d).navigate('recommend'), NavError)
  assert.deepEqual(clicks, [])
  assert.deepEqual(navigatedTo, [])
})

test('agent2：已登录推荐页的真实侧栏入口是「消息」，应进入沟通页', async () => {
  const { clicks, navigatedTo, deps: d } = deps([navSnap([
    { text: '消息', bounds: [42, 280, 42, 32] },
    { text: '继续沟通', bounds: [1400, 240, 90, 32] },
  ])], [RECOMMEND_URL, CHAT_URL])
  assert.deepEqual(await new PageNavigator(d).navigate('chat'), { clicked: true, via: 'menu' })
  assert.deepEqual(clicks, [{ x: 63, y: 296 }])
  assert.deepEqual(navigatedTo, [])
})

test('已登录但侧栏菜单缺失 → UI_CHANGED，保留共用恢复入口', async () => {
  const { clicks, navigatedTo, deps: d } = deps([navSnap([])], [RECOMMEND_URL])
  await assert.rejects(new PageNavigator(d).navigate('chat'), error => {
    const mapped = mapExecutorError(error)
    return mapped.code === 'UI_CHANGED' && mapped.message.includes('消息') && !mapped.message.includes('登录')
  })
  assert.deepEqual(clicks, [])
  assert.deepEqual(navigatedTo, [])
})

test('进入明确的 BOSS 登录页 → NOT_LOGGED_IN，无菜单操作', async () => {
  for (const url of ['https://www.zhipin.com/web/user/login', 'https://www.zhipin.com/web/user/?ka=header-login',
    'https://passport.zhipin.com/login']) {
    const { clicks, navigatedTo, deps: d } = deps([navSnap([])], [url])
    await assert.rejects(new PageNavigator(d).navigate('chat'), error => mapExecutorError(error).code === 'NOT_LOGGED_IN')
    assert.deepEqual(clicks, [])
    assert.deepEqual(navigatedTo, [])
  }
})

test('点击后实际跳到登录页 → NOT_LOGGED_IN，不重复导航', async () => {
  const { clicks, navigatedTo, deps: d } = deps([navSnap([MENU_RECOMMEND])],
    [CHAT_URL, 'https://www.zhipin.com/web/user/login'])
  await assert.rejects(new PageNavigator(d).navigate('recommend'), error => mapExecutorError(error).code === 'NOT_LOGGED_IN')
  assert.equal(clicks.length, 1)
  assert.deepEqual(navigatedTo, [])
})

test('侧栏区命中多个同文案但 x 分散 → 取最左命中（2026-09-01 相对化：诱饵/真菜单共存是宽窗口常态，最左恒为真菜单）', async () => {
  const decoy = { text: '沟通', bounds: [60, 400, 80, 32] as [number, number, number, number] } // cx=100
  const { clicks, deps: d } = deps([navSnap([{ text: '沟通', bounds: [53, 356, 80, 32] }, decoy])], [RECOMMEND_URL, CHAT_URL])
  const nav = new PageNavigator(d)
  const r = await nav.navigate('chat')
  assert.equal(r.clicked, true)
  // 点的是最左命中（menu cx=93），诱饵（cx=100）被排除
  assert.deepEqual(clicks, [{ x: 93, y: 372 }])
})

test('侧栏区最左命中并列 → 直接报错交共用恢复，零普通重试', async () => {
  const dup = { text: '沟通', bounds: [55, 400, 80, 32] as [number, number, number, number] }
  const { clicks, navigatedTo, deps: d } = deps([navSnap([{ text: '沟通', bounds: [53, 356, 80, 32] }, dup])], [RECOMMEND_URL])
  await assert.rejects(new PageNavigator(d).navigate('chat'), /最左命中不唯一/)
  assert.deepEqual(clicks, [])
  assert.deepEqual(navigatedTo, [])
})

test('无 pageNavigate（旧测试替身）且菜单定位失败 → 保持原 fail-loud 报错', async () => {
  const { clicks, navigatedTo, deps: d } = deps([navSnap([])], [CHAT_URL], { noPageNavigate: true })
  const nav = new PageNavigator(d)
  await assert.rejects(nav.navigate('recommend'), (e: unknown) => {
    assert.ok(e instanceof NavError)
    assert.match(e.message, /找不到菜单文案/)
    return true
  })
  assert.equal(clicks.length, 0)
  assert.equal(navigatedTo.length, 0)
})

test('点击执行失败（WinClickError → 直接报错交共用恢复，零普通重试', async () => {
  const failure = new WinClickError('渲染子窗口不可见')
  const { navigatedTo, deps: d } = deps([navSnap([MENU_RECOMMEND])], [CHAT_URL], { clickThrows: failure })
  await assert.rejects(new PageNavigator(d).navigate('recommend'), (error: unknown) => error === failure)
  assert.deepEqual(navigatedTo, [])
})

test('点击执行失败且直跳后仍未到达 → 直接报错交共用恢复，零普通重试', async () => {
  const failure = new WinClickError('[BOSS_INPUT_UNKNOWN] 输入结果未知')
  const { navigatedTo, deps: d } = deps([navSnap([MENU_RECOMMEND])], [CHAT_URL], { clickThrows: failure })
  await assert.rejects(new PageNavigator(d).navigate('recommend'), (error: unknown) => error === failure)
  assert.deepEqual(navigatedTo, [])
})

test('snapshot 抛基础设施异常（非 NavError/WinClickError）→ 原样上抛不吞，不盲跳', async () => {
  const boom = new Error('CDP WebSocket closed')
  const { navigatedTo, deps: d } = deps([navSnap([])], [CHAT_URL])
  // 覆写 snapshot 抛基础设施异常
  ;(d as unknown as { snapshot: () => Promise<never> }).snapshot = async () => {
    throw boom
  }
  const nav = new PageNavigator(d)
  await assert.rejects(nav.navigate('recommend'), (e: unknown) => {
    assert.equal(e, boom) // 原异常原样上抛
    return true
  })
  assert.equal(navigatedTo.length, 0) // 不走兜底
})

test('点击后 URL 未跳转（点击被拦截）→ 先直跳兜底，兜底也失败才 fail-loud', async () => {
  const { clicks, navigatedTo, deps: d } = deps([navSnap([MENU_RECOMMEND])], [CHAT_URL, CHAT_URL])
  const nav = new PageNavigator(d)
  await assert.rejects(nav.navigate('recommend'), (e: unknown) => {
    assert.ok(e instanceof PagePostconditionError)
    assert.match(e.message, /直跳/)
    return true
  })
  assert.equal(clicks.length, 1)
  assert.equal(navigatedTo.length, 1) // 点击未生效后确实尝试了直跳
})

test('跳转沟通页同理：侧栏「沟通」命中，顶部「沟通」诱饵被排除', async () => {
  const menuChat = { text: '沟通', bounds: [53, 356, 80, 32] as [number, number, number, number] } // (93,372)
  const decoyChat = { text: '沟通', bounds: [263, 14, 80, 32] as [number, number, number, number] } // (303,30)
  const { clicks, deps: d } = deps([navSnap([menuChat, decoyChat])], [RECOMMEND_URL, CHAT_URL])
  const nav = new PageNavigator(d)
  const result = await nav.navigate('chat')
  assert.equal(result.clicked, true)
  assert.deepEqual(clicks, [{ x: 93, y: 372 }])
})

test('已在沟通页执行 goto chat：幂等跳过点击（URL 已是 /web/chat/index）', async () => {
  const menuChat = { text: '沟通', bounds: [53, 356, 80, 32] as [number, number, number, number] }
  const { clicks, navigatedTo, deps: d } = deps([navSnap([menuChat])], [CHAT_URL])
  const nav = new PageNavigator(d)
  const result = await nav.navigate('chat')
  assert.equal(result.clicked, false)
  assert.equal(result.via, 'already')
  assert.equal(clicks.length, 0)
  assert.equal(navigatedTo.length, 0) // 不点击也不导航
})

test('推荐页点「沟通」URL 未变（SPA 不触发路由）→ /web/chat 区内 CDP 页内导航兜底', async () => {
  const menuChat = { text: '沟通', bounds: [53, 356, 80, 32] as [number, number, number, number] }
  // URL 序列：点击前=推荐页 → 点击后仍=推荐页 → 兜底导航后=沟通页
  const { clicks, navigatedTo, deps: d } = deps(
    [navSnap([menuChat])],
    [RECOMMEND_URL, RECOMMEND_URL],
    { navigateUrls: [CHAT_URL] },
  )
  const nav = new PageNavigator(d)
  const result = await nav.navigate('chat')
  assert.equal(result.clicked, true)
  assert.equal(result.via, 'url-jump')
  assert.deepEqual(navigatedTo, ['https://www.zhipin.com/web/chat/index'])
  assert.equal(clicks.length, 1) // 先点了菜单，兜底在点击未生效之后
})

test('兜底导航后 URL 仍未变 → fail-loud 报当前 URL', async () => {
  const menuChat = { text: '沟通', bounds: [53, 356, 80, 32] as [number, number, number, number] }
  const { navigatedTo, deps: d } = deps(
    [navSnap([menuChat])],
    [RECOMMEND_URL, RECOMMEND_URL],
    { navigateUrls: [RECOMMEND_URL] }, // 导航后仍不在目标页
  )
  const nav = new PageNavigator(d)
  await assert.rejects(nav.navigate('chat'), (e: unknown) => {
    assert.ok(e instanceof PagePostconditionError)
    assert.match(e.message, /直跳/)
    assert.equal(mapExecutorError(e).code, 'UI_CHANGED')
    assert.doesNotMatch(e.message, /登录/)
    return true
  })
  assert.equal(navigatedTo.length, 1)
})

test('直跳后实际进入登录页 → NOT_LOGGED_IN', async () => {
  const { navigatedTo, deps: d } = deps([navSnap([MENU_RECOMMEND])], [CHAT_URL, CHAT_URL],
    { navigateUrls: ['https://www.zhipin.com/web/user/login'] })
  await assert.rejects(new PageNavigator(d).navigate('recommend'), error => mapExecutorError(error).code === 'NOT_LOGGED_IN')
  assert.deepEqual(navigatedTo, [RECOMMEND_URL])
})

test('不在 /web/chat 区（职位详情页）点击未生效 → 直跳兜底成功（2026-09-18 扩展，此前 fail-loud）', async () => {
  const menuChat = { text: '沟通', bounds: [53, 356, 80, 32] as [number, number, number, number] }
  const JOB_URL = 'https://www.zhipin.com/job_detail/abc.html'
  const { clicks, navigatedTo, deps: d } = deps(
    [navSnap([menuChat])],
    [JOB_URL, JOB_URL],
    { navigateUrls: [CHAT_URL] },
  )
  const nav = new PageNavigator(d)
  const r = await nav.navigate('chat')
  assert.equal(r.clicked, true)
  assert.equal(r.via, 'url-jump')
  assert.equal(clicks.length, 1)
  assert.equal(navigatedTo.length, 1)
})
