import { createMemoryHistory, createRouter, type RouteRecordRaw } from 'vue-router'
import { describe, expect, it } from 'vitest'

import { agentRoutes } from '@/router/agentRoutes'
import { desktopRoutes, isDesktopRouteRejected } from '@/router/desktopRoutes'
import { portalRoutes } from '@/router/portalRoutes'
import { configureRuntime, getRuntime } from '@/platform/runtime'

function childPaths(routes: RouteRecordRaw[], parentPath: string): string[] {
  return routes.find((route) => route.path === parentPath)?.children?.map((route) => route.path) ?? []
}

describe('entry route responsibilities', () => {
  it('keeps the Web top-level route contract while removing the ineffective duplicate matcher', () => {
    const webRoutes = [...agentRoutes, ...portalRoutes]

    // demo 顶层路由已随 demo 模式移除删除，agentRoutes 只剩 / 与 /t/:tenant_id，
    // /subagents（数字员工管理）收进 portalRoutes
    expect(webRoutes.map((route) => route.path)).toMatchInlineSnapshot(`
      [
        "/",
        "/t/:tenant_id",
        "/subagents",
        "/portal/login",
        "/portal/reset-password",
        "/portal",
      ]
    `)

    const router = createRouter({ history: createMemoryHistory(), routes: webRoutes })
    const portalSubagents = router.resolve('/portal/subagents')
    expect(portalSubagents.name).toBe('portal-subagents')
    expect(portalSubagents.matched.map((record) => record.path)).toEqual(['/portal', '/portal/subagents'])
    expect(router.getRoutes().filter((route) => route.name === 'portal-subagents')).toHaveLength(1)
    expect(router.resolve('/subagents').name).toBe('subagents')
  })

  it('keeps the Web Portal and tenant nested path contracts', () => {
    expect(childPaths(portalRoutes, '/portal')).toMatchInlineSnapshot(`
      [
        "",
        "system-health",
        "tenants",
        "recharge",
        "subagents",
        "agent-definitions",
        "token-usage",
        "client-logs",
        "error-logs",
        "behavior-logs",
        "reply-styles",
        "monitoring",
        "runner-alerts",
        "monitoring/:session_id",
        "monitoring/trace/:trace_id",
        "context-compression",
        "wechat-mp",
        "redis-cache",
        "guides/:doc_path(.*)?",
      ]
    `)
    expect(childPaths(agentRoutes, '/t/:tenant_id')).toMatchInlineSnapshot(`
      [
        "",
        "login",
        "reset-password",
        "change-password",
        "users",
        "knowledge",
        "knowledge/tdoc-imports",
        "knowledge/lxkb-imports",
        "connections",
        "connections/external-systems",
        "connections/email",
        "channels",
        "wechat-mp",
        "hongtao-shop",
        "lyjy-employment",
        "sccy-policy",
        "settings",
        "notification-rules",
        "local-tools",
        "daily-report",
        "wecom-agent/:tab(conversations|daily|proxy|scheduled)?",
        "weixin-agent",
        "wecom-conversations",
        "wecom-conversations/daily",
        "wecom-conversations/proxy",
        "work-outcomes",
        "my-agents",
        "agent/:subagent_name/prompt",
        "chat",
        "chat/:subagent",
        "all-sessions",
        "behavior-logs",
        "tasks/:task_id",
        "token-usage",
        "recharge-records",
        "reply-styles",
        "external-customers",
        "abuse-center",
        "office-sessions",
        "web-sessions",
        "web-c-customers",
        "data-sources",
        "social-media",
        "assets",
        "videos",
        "prompts",
        "travel-consultant",
        "recruiting-operator",
        "customer-followup",
        "complaint",
        "after-sales",
        "weixin-agent/push",
        "weixin-marketing/automations",
        "weixin-marketing/runs/:runId",
        "weixin-marketing/event-sources",
        "weixin-marketing/session-tasks",
        "weixin-marketing/session-tasks/:taskId",
        "weixin-marketing",
        "ai-lead-gen",
        "ai-lead-scout",
      ]
    `)
  })

  it('resolves the scheduled task view route for tenant (Runner 化 Phase 5，设计 §6)', () => {
    // 任务计划分组的任务项 / 通知跳转 / 旧聊天链接重定向统一进入任务视图
    const router = createRouter({ history: createMemoryHistory(), routes: agentRoutes })
    const resolved = router.resolve('/t/acme/tasks/sched_abc123')
    expect(resolved.name).toBe('tenant-scheduled-task-view')
    expect(resolved.params).toEqual({ tenant_id: 'acme', task_id: 'sched_abc123' })
  })

  it('resolves the WeCom scheduled send and existing monitor tabs', () => {
    const router = createRouter({ history: createMemoryHistory(), routes: agentRoutes })
    for (const tab of ['scheduled', 'proxy']) {
      const result = router.resolve(`/t/acme/wecom-agent/${tab}`)
      expect(result.name).toBe('tenant-wecom-agent')
      expect(result.params).toEqual({ tenant_id: 'acme', tab })
    }
  })

  it('opens migrated WeChat pages in the workspace and redirects old tenant bookmarks', async () => {
    const tenantChildren = agentRoutes.find((route) => route.path === '/t/:tenant_id')?.children ?? []
    const oldRoutes = tenantChildren.filter((route) => route.path.startsWith('weixin-marketing'))
    expect(oldRoutes).toHaveLength(6)
    expect(oldRoutes.every((route) => route.redirect && !route.component && !route.children)).toBe(true)

    // Stop navigation before lazy components load. The guard sees the canonical
    // route after Vue Router applies the redirect at the real navigation entry.
    const router = createRouter({ history: createMemoryHistory(), routes: agentRoutes })
    const destinations: Array<{ name: string; path: string }> = []
    router.beforeEach((to) => {
      destinations.push({ name: String(to.name), path: to.fullPath })
      return false
    })
    const cases = [
      ['automations', '', 'tenant-weixin-agent-push'],
      ['runs/run-1', '/runs/run-1', 'tenant-weixin-agent-push-run'],
      ['event-sources', '/event-sources', 'tenant-weixin-agent-push-events'],
      ['session-tasks/task-1', '/session-tasks/task-1', 'tenant-weixin-session-task-detail'],
    ]
    for (const [oldPath, newPath, name] of cases) {
      const canonical = '/t/acme/weixin-agent/push' + newPath
      expect(router.resolve(canonical).name).toBe(name)
      await router.push('/t/acme/weixin-marketing/' + oldPath + '?view=details')
      expect(destinations[destinations.length - 1]).toEqual({ name, path: canonical + '?view=details' })
    }
  })

  it('keeps ai-lead-gen read-only business pages for tenant', () => {
    // AI获客业务数据页面：5 个只读列表页，子路由 name 用中文供 BaseBusinessLayout 页头显示
    const tenantChildren = agentRoutes.find((route) => route.path === '/t/:tenant_id')?.children ?? []
    const leadGen = tenantChildren.find((route) => route.path === 'ai-lead-gen')
    expect(leadGen?.children?.map((route) => route.path)).toEqual([
      'campaigns',
      'leads',
      'contacts',
      'emails',
      'replies',
    ])
    expect(leadGen?.children?.map((route) => route.name)).toEqual([
      '获客活动',
      '线索公司',
      '联系人',
      '邮件记录',
      '回复记录',
    ])

    const router = createRouter({ history: createMemoryHistory(), routes: agentRoutes })
    expect(router.resolve('/t/acme/ai-lead-gen/campaigns').name).toBe('获客活动')
    expect(router.resolve('/t/acme/ai-lead-gen/replies').name).toBe('回复记录')
  })

  it('keeps recruiting operator list pages and routed detail pages for tenant', () => {
    // 职位/简历均为「纯列表页 + 路由化详情页」结构：详情子路由跟在列表子路由后
    // （demo 顶层路由已随 demo 模式移除删除，仅保留租户前台路由）
    const tenantChildren = agentRoutes.find((route) => route.path === '/t/:tenant_id')?.children ?? []
    const recruiting = tenantChildren.find((route) => route.path === 'recruiting-operator')
    expect(recruiting?.children?.map((route) => route.path)).toEqual([
      'resumes',
      'resumes/:resumeId',
      'jobs',
      'jobs/:jobId',
    ])
    expect(recruiting?.children?.map((route) => route.name)).toEqual([
      'tenant-recruiting-operator-resumes',
      'tenant-recruiting-operator-resume-detail',
      'tenant-recruiting-operator-jobs',
      'tenant-recruiting-operator-job-detail',
    ])

    // 详情路径可被路由正确解析（页面跳转用 path 拼接）
    const router = createRouter({ history: createMemoryHistory(), routes: agentRoutes })
    expect(router.resolve('/t/acme/recruiting-operator/jobs/job-1').name).toBe('tenant-recruiting-operator-job-detail')
    expect(router.resolve('/t/acme/recruiting-operator/resumes/12').name).toBe('tenant-recruiting-operator-resume-detail')
  })

  // 该用例含动态 import TenantLayout 与完整 router 构建，全量并发下会超过默认 5s，显式放宽
  it('keeps Agent and tenant routes in Desktop without importing a Portal route', { timeout: 20_000 }, async () => {
    // demo 顶层路由（/chat/:subagent、/knowledge-base 等）已随 demo 模式移除删除，
    // desktopRoutes = agentRoutes（/ 与 /t/:tenant_id）+ not-found 兜底
    const desktopTopLevelPaths = desktopRoutes.map((route) => route.path)
    expect(desktopTopLevelPaths).toContain('/')
    expect(desktopTopLevelPaths).toContain('/t/:tenant_id')
    expect(desktopTopLevelPaths).toContain('/:pathMatch(.*)*')
    expect(desktopTopLevelPaths.some((path) => path === '/portal' || path.startsWith('/portal/'))).toBe(false)
    expect(desktopTopLevelPaths).not.toContain('/subagents')
    expect(childPaths(desktopRoutes, '/t/:tenant_id')).toEqual(childPaths(agentRoutes, '/t/:tenant_id'))
    expect(isDesktopRouteRejected('/portal')).toBe(true)
    expect(isDesktopRouteRejected('/portal/tenants')).toBe(true)
    expect(isDesktopRouteRejected('/t/portal')).toBe(false)

    const router = createRouter({ history: createMemoryHistory(), routes: desktopRoutes })
    expect(router.resolve('/portal').matched.map((record) => record.name)).toEqual(['desktop-not-found'])
    expect(router.resolve('/portal/tenants').matched.map((record) => record.name)).toEqual(['desktop-not-found'])
    expect(router.resolve('/subagents').matched.map((record) => record.name)).toEqual(['desktop-not-found'])
    expect(router.resolve('/t/acme/chat').name).toBe('tenant-chat-explicit')

    const tenantLayoutLoader = agentRoutes.find((route) => route.path === '/t/:tenant_id')?.component
    expect(typeof tenantLayoutLoader).toBe('function')
    const tenantLayout = await (tenantLayoutLoader as () => Promise<{ default: { __name?: string } }>)()
    expect(tenantLayout.default.__name).toBe('TenantLayout')

    await router.push('/unknown-desktop-path')
    expect(router.currentRoute.value.path).toBe('/')
  })

  it('keeps the runtime contract explicit without migrating existing API modules', () => {
    configureRuntime({ target: 'desktop', apiBaseUrl: 'https://agent.example.test/api' })
    expect(getRuntime()).toEqual({ target: 'desktop', apiBaseUrl: 'https://agent.example.test/api' })

    configureRuntime({ target: 'web', apiBaseUrl: '/api' })
    expect(getRuntime()).toEqual({ target: 'web', apiBaseUrl: '/api' })
  })
})
