/**
 * en 通用文案（与 zh-CN/common.ts key 一一对应，key 差集由 CI 校验）
 *
 * 空间敏感位置（菜单/按钮/表头）用短译法，术语表见 docs/system/i18n-terminology.md；
 * 英文文案宽度约为中文 1.5~2 倍，布局靠弹性 + truncate 消化，禁止按字数预留宽度。
 */

export default {
  button: {
    confirm: 'Confirm',
    cancel: 'Cancel',
    close: 'Close',
    save: 'Save',
    saveAndClose: 'Save & Close',
    delete: 'Delete',
    edit: 'Edit',
    detail: 'Details',
    refresh: 'Refresh',
    search: 'Search',
    add: 'Add',
    batchDelete: 'Delete Selected',
    download: 'Download',
    upload: 'Upload',
    logout: 'Sign Out',
    retry: 'Retry',
  },
  state: {
    loading: 'Loading...',
    loadingMore: 'Loading...',
    noMore: 'No more data',
    empty: 'No data',
    success: 'Success',
    failed: 'Operation failed, please try again later',
    saving: 'Saving...',
    deleting: 'Deleting...',
  },
  table: {
    seq: 'No.',
    actions: 'Actions',
    total: '{total} items in total',
    pageInfo: 'Showing {from}-{to} of {total} items',
  },
  confirm: {
    deleteTitle: 'Delete {name}?',
    unsavedTitle: 'Unsaved changes',
    unsavedBody: 'Save changes before closing?',
    saveAndClose: 'Save',
    discard: 'Discard',
    cancel: 'Cancel',
  },
  language: {
    label: 'Language',
    followTenant: 'Follow tenant default',
  },
}
