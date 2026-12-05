/**
 * CLI 子命令 filter：自动设置推荐牛人页筛选面板（薄 renderer，业务能力在 boss_filter operation）。
 *
 * 用法：
 *   node dist/src/cli/index.js filter --experience 5-10年 --education 本科,硕士,博士 --salary 10-20K
 *   node dist/src/cli/index.js filter --clear
 *
 * 筛选类控件被 BOSS 风控拦截 CDP 合成点击，全部走 Win32 真实鼠标通道。
 * 执行期间借用真实光标，用户手必须离开鼠标、BOSS 窗口不要被遮挡。
 */
import { OPERATIONS } from '../../main/operations/index.js'
import { runCliOperation } from '../render.js'
import { sanitizeBossFilterInput } from '../../main/operations/bossFilterSanitize.js'
import type { FilterSpec } from '../../main/boss/FilterSetter.js'

export interface FilterCommandOptions {
  experience?: string
  educations?: string[]
  salary?: string
  filters?: FilterSpec['filters']
  age?: FilterSpec['age']
  membership_hint?: FilterSpec['membership_hint']
  membership_account_ref?: string
  first_degree_only?: boolean
  cdpPort?: number
  /** 清除模式：开面板 → 清除 → 确定，清空全部筛选条件 */
  clear?: boolean
}

export async function filterCommand(opts: FilterCommandOptions): Promise<number> {
  if (opts.clear) {
    console.log('清除筛选：打开面板 → 清除 → 确定。')
    console.log('⚠️ 即将通过 Win32 真实鼠标操作筛选面板：请勿移动鼠标，勿遮挡 BOSS 窗口。')
    return runCliOperation(OPERATIONS.boss_clear_filter!.operation, {}, { cdpPort: opts.cdpPort })
  }
  // 与 MCP z.preprocess、operation 入口同一份清洗规则：预览清洗后的实际条件；
  // 原始参数仍交给 operation（清洗告知与零输入回执由 operation 统一产生）
  const sanitized = sanitizeBossFilterInput(opts)
  console.log('筛选条件:', JSON.stringify(sanitized.input))
  // 合法 age 会在 operation 触达页面前被整体拒绝（无任何鼠标动作），不打印鼠标警示
  if (sanitized.hasAnyCondition && sanitized.input.age === undefined) {
    console.log('⚠️ 即将通过 Win32 真实鼠标操作筛选面板：请勿移动鼠标，勿遮挡 BOSS 窗口。')
  }
  return runCliOperation(
    OPERATIONS.boss_filter!.operation,
    { experience: opts.experience, educations: opts.educations, salary: opts.salary, filters: opts.filters, age: opts.age, membership_hint: opts.membership_hint, membership_account_ref: opts.membership_account_ref, first_degree_only: opts.first_degree_only },
    { cdpPort: opts.cdpPort },
  )
}
