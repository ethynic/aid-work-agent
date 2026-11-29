const known = new Map([
  ['ai.aidwork.boss-recruiting', { name: 'BOSS 直聘', icon: 'B', description: '在本机浏览器执行受权招聘任务。' }],
  ['ai.aidwork.wecom', { name: '企业微信', icon: '企', description: '通过本机企业微信读取会话和处理受权消息。' }],
  ['ai.aidwork.weixin', { name: '微信', icon: '微', description: '通过本机微信处理受权会话任务。' }],
])

export function pluginName(id: string) { return known.get(id)?.name ?? id }
export function pluginIcon(id: string, name: string) { return known.get(id)?.icon ?? Array.from(name)[0] ?? 'P' }
export function pluginDescription(id: string) { return known.get(id)?.description }
