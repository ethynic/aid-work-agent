/**
 * zh-CN 通用文案（事实源，en 从它翻译）
 *
 * key 规范：模块.区域.语义名（如 common.button.confirm）；禁止把中文原文当 key。
 * 插值统一 {name} 占位符；英文需要复数变化用 vue-i18n pluralization 写法。
 */

export default {
  button: {
    confirm: '确认',
    cancel: '取消',
    close: '关闭',
    save: '保存',
    saveAndClose: '保存并关闭',
    delete: '删除',
    edit: '编辑',
    detail: '详情',
    refresh: '刷新',
    search: '搜索',
    add: '新增',
    batchDelete: '批量删除',
    download: '下载',
    upload: '上传',
    logout: '退出登录',
    retry: '重试',
  },
  state: {
    loading: '加载中...',
    loadingMore: '加载中...',
    noMore: '没有更多了',
    empty: '暂无数据',
    success: '操作成功',
    failed: '操作失败，请稍后重试',
    saving: '保存中...',
    deleting: '删除中...',
  },
  table: {
    seq: '序号',
    actions: '操作',
    total: '共 {total} 条',
    pageInfo: '显示 {from}-{to} 条，共 {total} 条',
  },
  confirm: {
    deleteTitle: '确定删除{name}？',
    unsavedTitle: '有未保存的修改',
    unsavedBody: '是否保存修改后关闭？',
    saveAndClose: '保存',
    discard: '不保存',
    cancel: '取消',
  },
  language: {
    label: '语言',
    followTenant: '跟随租户默认',
  },
}
