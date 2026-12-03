import { ref } from 'vue'

const STORAGE_KEY = 'chat_wide_mode'

// 模块级单例：MessageList 与 ChatInput 共享同一状态
const wideMode = ref(
  typeof localStorage !== 'undefined' && localStorage.getItem(STORAGE_KEY) === '1'
)

/**
 * 聊天页宽屏模式偏好（用户级，localStorage 持久化）。
 * 关闭：消息列 max-w-4xl（≥1920px 屏为 max-w-6xl）；
 * 开启：填满内容区（max-w-none），移动端本就填满无感知差异。
 */
export function useChatWideMode() {
  function toggleWideMode() {
    wideMode.value = !wideMode.value
    if (wideMode.value) {
      localStorage.setItem(STORAGE_KEY, '1')
    } else {
      localStorage.removeItem(STORAGE_KEY)
    }
  }
  return { wideMode, toggleWideMode }
}
