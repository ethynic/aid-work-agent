import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MessageItem from '@/components/MessageItem.vue'
import MessageList from '@/components/MessageList.vue'
import { nextTick } from 'vue'
import { useDebugMode } from '@/composables/useDebugMode'
import { runnerMessages } from '@/utils/runnerMessages'
import type { RunnerView } from '@/api/runner'
import { runnerView } from '../mocks/runnerView'

vi.mock('@/composables/useAgent', () => ({ useAgent: () => ({ liveVerbose: { value: null } }) }))
vi.mock('@/composables/useTenantAuth', () => ({ useTenantAuth: () => ({ getAuthHeader: () => ({}) }) }))

const calls = ['A','B'].flatMap(id => [
  { type:'tool_start', toolName:'read', displayName:'读取文件「'+id+'」', toolCallId:id },
  { type:'tool_result', toolName:'read', displayName:'读取文件「'+id+'」', toolCallId:id, success:true },
])
function message(status: RunnerView['status'], draft?:string) {
  return runnerMessages(runnerView({ runner_id:'r', status, accepted_at:'2026-12-12T03:00:00Z',
    snapshot:{ progressMessages:[...calls,{type:'tool_start',toolCallId:'C',toolName:'write',displayName:'写入表格'}],
      draft_output:draft, output:status==='completed'?'正式回答':'' },
  })).slice(-1)[0]!
}

afterEach(()=>{useDebugMode().isDebugEnabled.value = false})

describe('企业会话最近活动',()=>{
  it('滚动到底部时跟随正文，向上阅读时保持位置', async () => {
    const wrapper = mount(MessageList, { props: {
      messages: [message('running', '一')], isProcessing: true, inputHintState: 'responding',
    } })
    const el = wrapper.element
    Object.defineProperties(el, { scrollHeight: { value: 700 }, clientHeight: { value: 300 } })
    el.scrollTop = 400
    await wrapper.setProps({ messages: [message('running', '一二')] })
    await nextTick()
    expect(el.scrollTop).toBe(700)
    el.scrollTop = 100
    await wrapper.setProps({ messages: [message('running', '一二三')] })
    await nextTick()
    expect(el.scrollTop).toBe(100)
    wrapper.unmount()
  })

  it('断线保留最后已见的 Markdown，重连以新快照覆盖并在停止时撤下预览', async () => {
    const draft = message('running', '**首段**')
    const wrapper = mount(MessageItem, { props: { message: { ...draft, runnerDisconnected: true } } })
    expect(wrapper.text()).toContain('正在重新连接')
    expect(wrapper.get('strong').text()).toBe('首段')
    await wrapper.setProps({ message: message('running', '**首段** 和第二段') })
    expect(wrapper.text()).not.toContain('正在重新连接')
    expect(wrapper.findAll('strong')).toHaveLength(1)
    expect(wrapper.text()).toContain('第二段')
    const stopping = runnerMessages(runnerView({ status: 'running', cancel_requested: true,
      snapshot: { draft_output: '首段' } })).slice(-1)[0]!
    await wrapper.setProps({ message: stopping })
    expect(wrapper.text()).not.toContain('首段')
    expect(wrapper.text()).toContain('正在停止')
    wrapper.unmount()
  })

  it('等待卡片独立展示，空活动不额外制造空白回复框', () => {
    const waiting = runnerMessages(runnerView({ status: 'waiting', snapshot: {} })).slice(-1)[0]!
    const wrapper = mount(MessageItem, { props: { message: waiting } })
    expect(wrapper.find('.message-ai-wrapper').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each([false,true])('执行与历史共用一个可展开入口，重复快照不重复计数 (debug %s)', async debug=>{
    useDebugMode().isDebugEnabled.value = debug
    const wrapper = mount(MessageItem,{props:{message:message('running'),isProcessing:true,inputHintState:'thinking'}})
    expect(wrapper.text()).toContain('正在写入表格')
    expect(wrapper.text()).not.toContain('对方正在输入')
    const toggle = wrapper.get('[data-test="activity-toggle"]')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    await toggle.trigger('click')
    await wrapper.setProps({message:message('running','第一段')})
    expect(wrapper.text()).toContain('第一段')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('[data-test="activity-group"]').text()).toContain('2 次')
    await wrapper.get('[data-test="activity-group"]').trigger('click')
    expect(wrapper.text()).toContain('读取文件「B」')
    await wrapper.setProps({message:message('completed','旧草稿'),isProcessing:false})
    expect(wrapper.text()).not.toContain('旧草稿')
    expect(wrapper.text()).toContain('正式回答')
    expect(wrapper.text()).not.toContain('正在写入')
    await toggle.trigger('click')
    expect(wrapper.text()).toContain('正式回答')
    wrapper.unmount()
  })

  it.each(['paused','interrupted','waiting','cancelled'] as const)('旧活动在 %s 时不能暗示仍在执行', status=>{
    const wrapper = mount(MessageItem,{props:{message:message(status,'待丢弃')}})
    expect(wrapper.text()).not.toContain('待丢弃')
    expect(wrapper.text()).not.toContain('正在写入')
    expect(wrapper.find('[data-test="activity-toggle"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
