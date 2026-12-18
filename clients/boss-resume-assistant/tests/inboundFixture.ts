/**
 * 沟通页「牛人发起」链路 DOMSnapshot 测试夹具（boss_inbound_scan / boss_inbound_read 共用）。
 *
 * 按真机探查报告（docs/research/boss-inbound-greeting-probe-20261218.md 附录「页面结构摘录」）
 * 的真实形状建模，坐标按 1249x1277 视口等比缩放（探查机 2826x2536，仅形状参考）：
 * - 右上角账号区 top-profile-logout（avatar-content 内 IMG）供 membershipAccountKey 求值；
 * - 左上职位下拉 chat-top-job：收起时 ui-dropmenu-label 内 dropmenu-label.chat-select-job 文本，
 *   展开时根节点加 ui-dropmenu-visible、ui-dropmenu-list 下 LI 项（label 文本消失，同真机）；
 * - 发起方标签下拉：外层 chat-label-more，收起时 ui-dropmenu-label 文本，展开为 UL.more-label 下 LI；
 * - 会话列表 user-list 下 geek-item：IMG.image-square 头像 + badge-count 未读 + geek-name /
 *   source-job（title 属性）/ time 字段；
 * - 会话头部 base-info-single-container：name-box / position-name / A.btn.resume-btn-online；
 * - 消息区 conversation-message：item-system 系统行（牛人X向您发起了沟通、沟通的职位-X）+
 *   item-friend 对方消息 + item-myself 我方消息；
 * - 简历浮层：dialog-wrap.active > new-chat-resume-dialog-main-ui > new-resume-online-main-ui
 *   （内含 close-btn 与 IFRAME，iframe 文档里是大画布，供 locateResumeCanvas 定位）。
 */
import type { DomSnapshot } from '../src/main/boss/domSnapshot.js'
import { indexedValues } from '../src/main/boss/domSnapshot.js'
import { buildChatSnapshot, type FixtureNode } from './chatReadFixture.js'

export const CHAT_URL = 'https://www.zhipin.com/web/chat/index'
/** 测试默认候选人姓名/职位/头像（脱敏假数据） */
export const INBOUND_NAME = '测试牛人'
export const INBOUND_JOB = '嵌入式软件工程师'
export const INBOUND_AVATAR_SRC = 'https://img.example.com/geek/inbound.jpg'
/** 扫描目标职位（下拉项「 _ 」前文本） */
export const INBOUND_TARGET_JOB_LABEL = '嵌入式软件工程师 _ 苏州 5-6K'

/** 账号区（右上角，任何操作都不得点击）：x≥视口 60%、y<191 区域内的 avatar-content；bounds 可按视口定制 */
export function accountRegion(src = 'https://img.example.com/user/login.jpg', bounds: [number, number, number, number] = [1080, 10, 160, 90]): FixtureNode {
  return {
    tag: 'DIV',
    cls: 'top-profile-logout',
    bounds,
    children: [
      { tag: 'DIV', cls: 'avatar-content', bounds: [bounds[0] + 30, bounds[1] + 10, 90, 70], children: [
        { tag: 'IMG', cls: 'header-avatar', attrs: { src }, bounds: [bounds[0] + 32, bounds[1] + 12, 86, 66] },
      ] },
    ],
  }
}

/** 收起状态的职位下拉（chat-top-job）；label 即 dropmenu-label.chat-select-job 文本 */
export function jobDropdown(label: string, expanded = false, options: string[] = [
  '全部职位',
  INBOUND_TARGET_JOB_LABEL,
  'Java开发工程师（关闭） _ 上海 9-10K',
]): FixtureNode {
  const root: FixtureNode = {
    tag: 'DIV',
    cls: `ui-dropmenu ui-dropmenu-label-arrow ui-dropmenu-drop-arrow chat-top-job${expanded ? ' ui-dropmenu-visible' : ''}`,
    bounds: [100, 120, 420, 60],
    children: [
      // 真机展开态：ui-dropmenu-label 内只剩箭头图标，标签文本消失
      { tag: 'DIV', cls: 'ui-dropmenu-label', bounds: [100, 120, 420, 60], children: expanded
        ? [{ tag: 'I', cls: 'ui-icon-arrow-down', bounds: [480, 138, 24, 24] }]
        : [
            { tag: 'SPAN', cls: 'dropmenu-label chat-select-job', bounds: [120, 132, 220, 36], children: [
              { tag: '#text', text: label, bounds: [120, 136, 220, 28] },
            ] },
            { tag: 'I', cls: 'ui-icon-arrow-down', bounds: [480, 138, 24, 24] },
          ] },
    ],
  }
  if (expanded) {
    root.children!.push({
      tag: 'DIV',
      cls: 'ui-dropmenu-list',
      bounds: [100, 190, 420, 250],
      children: [
        { tag: 'DIV', bounds: [100, 190, 420, 250], children: [
          { tag: 'UL', bounds: [100, 190, 420, 250], children: options.map((text, i) => ({
            tag: 'LI',
            cls: i === 0 ? 'active' : '',
            bounds: [110, 190 + i * 70, 400, 70],
            children: [
              { tag: 'SPAN', bounds: [130, 190 + i * 70 + 15, 360, 30], children: [
                { tag: '#text', text, bounds: [130, 190 + i * 70 + 19, 360, 24] },
              ] },
            ],
          })) },
        ] },
      ],
    })
  }
  return root
}

/** 发起方标签下拉：外层 chat-label-more；expanded 时展开 UL.more-label 面板 */
export function labelDropdown(value: string, expanded = false, options: string[] = ['不合适', '牛人发起', '我发起']): FixtureNode {
  const root: FixtureNode = {
    tag: 'DIV',
    cls: 'chat-label-more',
    bounds: [860, 126, 190, 56],
    children: [
      { tag: 'DIV', cls: 'ui-dropmenu ui-dropmenu-label-arrow ui-dropmenu-drop-arrow', bounds: [860, 126, 180, 52], children: [
        { tag: 'DIV', cls: 'ui-dropmenu-label', bounds: [860, 122, 180, 56], children: [
          { tag: 'SPAN', bounds: [860, 134, 112, 31], children: [
            { tag: '#text', text: value, bounds: [860, 138, 100, 24] },
          ] },
          { tag: 'I', cls: 'ui-icon-arrow-down', bounds: [940, 138, 28, 28] },
        ] },
      ] },
    ],
  }
  if (expanded) {
    root.children!.push({
      tag: 'UL',
      cls: 'more-label',
      bounds: [700, 196, 340, 150],
      children: options.map((text, i) => ({
        tag: 'LI',
        cls: text === value ? 'active' : '',
        bounds: [710 + i * 110, 200, 100, 60],
        children: [{ tag: '#text', text, bounds: [730 + i * 110, 220, 60, 24] }],
      })),
    })
  }
  return root
}

export interface InboundItemOpts {
  y: number
  name: string
  job: string
  /** 头像 src（缺省无 IMG 节点，用于头像缺失报错场景） */
  avatar?: string
  time?: string
  unread?: number
  selected?: boolean
}

/** 会话列表项（真机 3.1/3.2 形状：figure>badge>image-content>IMG + text.uid>title） */
export function inboundConversationItem(opts: InboundItemOpts): FixtureNode {
  const figureChildren: FixtureNode[] = [
    { tag: 'DIV', cls: 'image-content', bounds: [456, opts.y + 20, 80, 80], children: [
      ...(opts.avatar ? [{ tag: 'IMG', cls: 'image-square', attrs: { src: opts.avatar }, bounds: [456, opts.y + 20, 80, 80] } as FixtureNode] : []),
    ] },
  ]
  if (opts.unread !== undefined) {
    figureChildren.push({
      tag: 'SPAN', cls: 'badge-count badge-count-common-less', bounds: [510, opts.y + 16, 26, 26], children: [
        { tag: 'SPAN', bounds: [516, opts.y + 20, 14, 20], children: [
          { tag: '#text', text: String(opts.unread), bounds: [516, opts.y + 22, 10, 16] },
        ] },
      ],
    })
  }
  return {
    tag: 'DIV',
    cls: `geek-item${opts.selected ? ' selected' : ''}`,
    attrs: { id: 'friend-000000', 'data-id': '000000' },
    bounds: [436, opts.y, 560, 110],
    children: [
      { tag: 'DIV', cls: 'figure', bounds: [456, opts.y + 20, 80, 80], children: [
        { tag: 'SPAN', cls: 'badge', bounds: [456, opts.y + 20, 80, 80], children: figureChildren },
      ] },
      { tag: 'DIV', cls: 'text uid', bounds: [556, opts.y + 16, 420, 80], children: [
        { tag: 'DIV', cls: 'title', bounds: [556, opts.y + 16, 420, 80], children: [
          { tag: 'SPAN', cls: 'geek-item-top', bounds: [556, opts.y + 16, 360, 36], children: [
            { tag: 'SPAN', cls: 'geek-name', attrs: { title: opts.name }, bounds: [556, opts.y + 16, 80, 36], children: [
              { tag: '#text', text: opts.name, bounds: [556, opts.y + 20, 80, 28] },
            ] },
            { tag: 'SPAN', cls: 'source-job', attrs: { title: opts.job }, bounds: [644, opts.y + 16, 160, 36], children: [
              { tag: '#text', text: opts.job, bounds: [644, opts.y + 20, 160, 28] },
            ] },
          ] },
          ...(opts.time ? [{ tag: 'SPAN', cls: 'time time-shadow', bounds: [880, opts.y + 16, 50, 36], children: [
            { tag: '#text', text: opts.time, bounds: [884, opts.y + 22, 42, 24] },
          ] } as FixtureNode] : []),
        ] },
      ] },
    ],
  }
}

/** 消息构造器（真机 4.4 形状：message-item > item-system/item-friend/item-myself > text > text-content） */
function messageItem(cls: string, text: string, y: number, right = false): FixtureNode {
  return {
    tag: 'DIV',
    cls: 'message-item',
    bounds: [660, y, 560, 40],
    children: [
      { tag: 'DIV', cls: `${cls} clearfix`, bounds: [660, y, 560, 40], children: [
        { tag: 'DIV', cls: 'text', bounds: right ? [880, y, 320, 40] : [680, y, 320, 40], children: [
          { tag: 'SPAN', cls: 'text-content', bounds: right ? [890, y + 6, 300, 28] : [690, y + 6, 300, 28], children: [
            { tag: '#text', text, bounds: right ? [890, y + 8, 300, 24] : [690, y + 8, 300, 24] },
          ] },
        ] },
      ] },
    ],
  }
}

export const systemMessage = (text: string, y: number) => messageItem('item-system', text, y)
export const friendMessage = (text: string, y: number) => messageItem('item-friend', text, y)
export const myselfMessage = (text: string, y: number) => messageItem('item-myself', text, y, true)

export interface HeaderOpts {
  name: string
  job: string
  resumeBtn?: boolean
}

/** 会话头部（真机 4.1/4.3 形状：name-box / position-name / A.btn.resume-btn-online） */
export function chatHeader(opts: HeaderOpts): FixtureNode {
  return {
    tag: 'DIV',
    cls: 'base-info-single-container',
    bounds: [640, 180, 600, 110],
    children: [
      { tag: 'SPAN', cls: 'name-box', bounds: [660, 196, 120, 30], children: [
        { tag: '#text', text: opts.name, bounds: [660, 200, 120, 24] },
      ] },
      { tag: 'SPAN', cls: 'position-name', bounds: [660, 232, 220, 30], children: [
        { tag: '#text', text: opts.job, bounds: [660, 236, 220, 24] },
      ] },
      ...(opts.resumeBtn ? [{ tag: 'A', cls: 'btn resume-btn-online', bounds: [900, 196, 130, 40], children: [
        { tag: 'SPAN', bounds: [910, 204, 110, 24], children: [
          { tag: '#text', text: '在线简历', bounds: [910, 206, 100, 20] },
        ] },
      ] } as FixtureNode] : []),
    ],
  }
}

/** 消息区（conversation-message > chat-message-list > 消息组） */
export function conversationArea(messages: FixtureNode[]): FixtureNode {
  return {
    tag: 'DIV',
    cls: 'conversation-message',
    bounds: [640, 300, 600, 600],
    children: [
      { tag: 'DIV', cls: 'chat-message-list is-to-top', bounds: [640, 300, 600, 600], children: messages },
    ],
  }
}

/** 牛人主动会话的默认消息组：系统行（发起 + 职位卡）+ 对方第一条消息；replied 追加我方消息 */
export function inboundMessages(opts: { name?: string; job?: string; replied?: boolean; initiated?: boolean } = {}): FixtureNode[] {
  const name = opts.name ?? INBOUND_NAME
  const job = opts.job ?? INBOUND_JOB
  const messages: FixtureNode[] = []
  if (opts.initiated !== false) {
    messages.push(systemMessage(`牛人${name}向您发起了沟通`, 320))
    messages.push(systemMessage(`12月18日 沟通的职位-${job}`, 370))
  }
  messages.push(friendMessage('您好，我对这个职位很感兴趣，方便聊聊吗', 420))
  if (opts.replied) messages.push(myselfMessage('好的，我们聊聊', 470))
  return messages
}

export interface OverlayOpts {
  closeBtn?: boolean
  /** close-btn bounds（缺省 1249 视口形状 [940,30,50,40]；真机 2826 视口为 [2521,24,60,60]） */
  closeBtnBounds?: [number, number, number, number]
  /** 画布在 iframe 文档里的 bounds [x,y,w,h]（缺省无 iframe 文档 → 画布不存在） */
  canvas?: [number, number, number, number]
  canvasId?: number
}

/** 简历浮层（真机 5.1 形状）：dialog-wrap.active > ... > new-resume-online-main-ui（close-btn + IFRAME） */
export function resumeOverlay(opts: OverlayOpts = {}): FixtureNode {
  return {
    tag: 'DIV',
    cls: 'dialog-wrap active',
    bounds: [0, 0, 1249, 1277],
    children: [
      { tag: 'DIV', cls: 'boss-popup__wrapper boss-dialog resume-container new-chat-resume-dialog-main-ui', bounds: [80, 0, 1080, 1277], children: [
        { tag: 'DIV', cls: 'boss-dialog__body', bounds: [80, 0, 1080, 1277], children: [
          { tag: 'DIV', cls: 'new-resume-online-main-ui', bounds: [80, 0, 1080, 1277], children: [
            { tag: 'DIV', cls: 'resume-detail-wrap', bounds: [80, 0, 1080, 1277], children: [
              { tag: 'DIV', cls: 'resume-detail resume-content-wrap iframe-resume-detail', bounds: [80, 0, 1000, 1277], children: [
                { tag: 'IFRAME', cls: 'resume-iframe', bounds: [90, 0, 980, 1277] },
              ] },
            ] },
            ...(opts.closeBtn ? [{ tag: 'DIV', cls: 'close-btn', bounds: opts.closeBtnBounds ?? [940, 30, 50, 40] } as FixtureNode] : []),
          ] },
        ] },
      ] },
    ],
  }
}

export interface InboundPageOpts {
  /** 覆盖根文档视口尺寸（device px；缺省 1249x1277，与 buildChatSnapshot 同口径） */
  viewport?: [number, number]
  /** 收起状态职位标签文本（默认「全部职位」） */
  jobLabel?: string
  /** 展开职位下拉（根节点 ui-dropmenu-visible + 下拉项） */
  jobDropdown?: boolean
  /** 展开职位下拉里的可选项（默认 全部职位/目标职位/一个已关闭职位） */
  jobOptions?: string[]
  /** 收起状态发起方标签文本（默认「牛人发起」） */
  labelValue?: string
  /** 展开发起方标签面板 */
  labelPanel?: boolean
  /** 会话列表条目 */
  items?: FixtureNode[]
  /** 会话头部（缺省不渲染头部） */
  header?: HeaderOpts | null
  /** 消息区内容（提供即渲染 conversation-message） */
  messages?: FixtureNode[]
  /** 简历浮层（缺省不渲染） */
  overlay?: OverlayOpts
  /** 是否保留右上角账号区（缺省保留；账号缺失报错场景置 false） */
  account?: boolean
}

/**
 * 构建沟通页快照。overlay.canvas 时追加 iframe 文档（doc1）并在 IFRAME 节点登记
 * contentDocumentIndex，供 resumeCanvasOf / accumulateOwnerOffset 定位画布。
 */
export function inboundSnapshot(opts: InboundPageOpts = {}): DomSnapshot {
  const children: FixtureNode[] = []
  if (opts.account !== false) children.push(accountRegion())
  children.push(jobDropdown(opts.jobLabel ?? '全部职位', opts.jobDropdown, opts.jobOptions))
  children.push(labelDropdown(opts.labelValue ?? '牛人发起', opts.labelPanel))
  if (opts.items !== undefined) {
    children.push({ tag: 'DIV', cls: 'user-list b-scroll-stable', bounds: [416, 392, 600, 760], children: opts.items })
  }
  if (opts.header) children.push(chatHeader(opts.header))
  if (opts.messages) children.push(conversationArea(opts.messages))
  if (opts.overlay) children.push(resumeOverlay(opts.overlay))
  const snap = buildChatSnapshot(children)
  if (opts.viewport) snap.documents[0]!.layout.bounds[0] = [0, 0, opts.viewport[0], opts.viewport[1]]
  if (opts.overlay?.canvas) {
    const canvas: [number, number, number, number] = opts.overlay.canvas
    const id = opts.overlay.canvasId ?? 4242
    snap.documents.push({
      nodes: {
        nodeValue: [-1],
        nodeName: [snap.strings.push('CANVAS') - 1],
        backendNodeId: [id],
        contentDocumentIndex: { index: [], value: [] },
      },
      layout: { nodeIndex: [0], bounds: [canvas] },
      scrollOffsetY: 0,
    })
    // 在 doc0 的 IFRAME 节点登记子文档（按 class 标记定位节点下标）
    const doc0 = snap.documents[0]!
    const attrs = doc0.nodes.attributes!
    for (const [ni, pairs] of indexedValues(attrs, 'attributes')) {
      for (let i = 0; i + 1 < pairs.length; i += 2) {
        if (snap.strings[pairs[i]!] === 'class' && (snap.strings[pairs[i + 1]!] ?? '').split(/\s+/).includes('resume-iframe')) {
          doc0.nodes.contentDocumentIndex = { index: [ni], value: [snap.documents.length - 1] }
          return snap
        }
      }
    }
    throw new Error('夹具缺少 resume-iframe 节点')
  }
  return snap
}

/**
 * 脚本化 BossSession：snapshot 按真实鼠标点击次数推进（snapFor(clicks, wheels)），
 * click / physicalWheel 记录落点供断言；其余原语空实现，全程不连 Chrome。
 * opts.captureFullpage 覆盖整页截图字节（简历读取场景）；opts.onWheel 在每次滚轮后回调。
 */
import type { BossSession } from '../src/main/operations/bossContext.js'
import type { ClickPoint } from '../src/main/boss/domSnapshot.js'

export function scriptedInboundSession(
  snapFor: (clicks: number, wheels: number) => DomSnapshot,
  opts: { url?: string; captureFullpage?: Buffer; onWheel?: (deltaY: number) => void } = {},
) {
  const clicks: ClickPoint[] = []
  const wheels: Array<{ point: ClickPoint; deltaY: number; notches: number }> = []
  const factory = async () => ({
    snapshot: async () => snapFor(clicks.length, wheels.length),
    click: async (point: ClickPoint) => { clicks.push(point) },
    clickBrowse: async () => {},
    clickAndType: async () => {},
    mouseWheel: async () => {},
    physicalWheel: async (point: ClickPoint, _viewport: { width: number; height: number }, deltaY: number, notches: number) => {
      wheels.push({ point, deltaY, notches })
      opts.onWheel?.(deltaY)
    },
    pressEscape: async () => {},
    captureFullpage: async () => opts.captureFullpage ?? Buffer.alloc(10),
    getUrl: async () => opts.url ?? CHAT_URL,
    close: async () => {},
  } as unknown as BossSession)
  return { factory, clicks, wheels }
}
