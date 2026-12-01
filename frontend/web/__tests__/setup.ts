/**
 * Vitest 全局 setup
 *
 * 配置 jsdom 环境、Mock Service Worker、全局 polyfills
 */
import { beforeAll, afterAll, afterEach } from 'vitest'
import { config } from '@vue/test-utils'
import i18n from '@/i18n'
import { server } from './mocks/server'

// P0.5/P1 i18n 抽取后组件模板依赖全局 $t；测试环境统一安装真实 i18n 插件（默认 zh-CN），
// mount 类测试断言中文原文仍然成立，无需逐文件 mock
config.global.plugins = [...(config.global.plugins || []), i18n]

// Mock localStorage
const localStorageMock = (() => {
  let store: Record<string, string> = {}
  return {
    getItem: (key: string) => store[key] || null,
    setItem: (key: string, value: string) => { store[key] = value },
    removeItem: (key: string) => { delete store[key] },
    clear: () => { store = {} },
    get length() { return Object.keys(store).length },
    key: (index: number) => Object.keys(store)[index] || null,
  }
})()
Object.defineProperty(globalThis, 'localStorage', { value: localStorageMock })

// Mock ResizeObserver
globalThis.ResizeObserver = class ResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

// Mock IntersectionObserver
globalThis.IntersectionObserver = class IntersectionObserver {
  readonly root: Element | null = null
  readonly rootMargin: string = ''
  readonly thresholds: ReadonlyArray<number> = []
  constructor() {}
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords(): IntersectionObserverEntry[] { return [] }
}

// Mock matchMedia
Object.defineProperty(globalThis, 'matchMedia', {
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }),
})

// Start msw server
beforeAll(() => server.listen({ onUnhandledRequest: 'warn' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())
