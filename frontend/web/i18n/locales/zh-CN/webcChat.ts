/**
 * zh-CN web_c 访客对话页文案（事实源，en 从它翻译）
 *
 * web_c 语言链（设计 §3.2 作用域 B）：?lang= > 接待 agent 默认 > 租户默认 > zh-CN，
 * 不读 localStorage；组件在 bootstrap 后按服务端回显 locale 调 applyLocale。
 */

export default {
  newChat: '新会话',
  history: '历史会话',
  localHistory: '本浏览器历史会话',
  noHistory: '暂无历史会话',
  attachmentFallback: '附件',
  continueWithText: '请直接回复文字继续',
  roundFailed: '本轮对话未完成，请重试',
  thinking: '正在思考…',
  typing: '正在输入…',
  sendFileTitle: '发送文件',
  fullscreenTitle: '全屏输入',
  collapse: '收起',
  inputPlaceholder: '输入消息…',
  send: '发送',
  stop: '停止',
  serviceTitle: '官网客服',
  assistantSubtitle: '智能助手',
  channelUnavailable: '渠道不可用',
  enterFromSite: '请从官网聊天入口进入',
  sessionLabel: '会话 {time}',
  attachLimit: '单次最多 10 个附件',
  uploadFailed: '上传失败',
  sendFailed: '发送失败',
  replacedNotice:
    '您在其他设备发送了新消息，此处的问题已被新消息取代，未生成回答',
  diagFailed: '诊断加载失败',
  diagMoreTaps: '再点 {n} 次启用诊断',
  queuedWait: '当前会话正在处理上一条消息，您的消息已排队等待…',
}
