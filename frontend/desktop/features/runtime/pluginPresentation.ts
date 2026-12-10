const known = new Map([
  ['ai.aidwork.boss-recruiting', { name: 'BOSS 招聘', icon: 'B', description: '在本机浏览器执行受权招聘任务。' }],
  ['ai.aidwork.wecom', { name: '企业微信', icon: '企', description: '通过本机企业微信读取会话和处理受权消息。' }],
  ['ai.aidwork.weixin', { name: '微信', icon: '微', description: '通过本机微信处理受权会话任务。' }],
  ['ai.aidwork.browser', { name: '浏览器', icon: '浏', description: '通过本机浏览器处理受权网页任务。' }],
])

export function resolvePluginPresentation(id: string, displayName?: string): { name: string; icon: string; description?: string } {
  const product = known.get(id)
  if (product) return product
  const name = displayName?.trim() || id
  return { name, icon: Array.from(name)[0] ?? 'P' }
}
