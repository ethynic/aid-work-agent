import { readFileSync } from 'node:fs'
import { OPERATIONS } from '../../main/operations/index.js'
import { runCliOperation } from '../render.js'

export async function followupBatchCommand(file: string, channel: string, cdpPort?: number) {
  let args
  try {
    args = JSON.parse(readFileSync(file,'utf8').replace(/^\uFEFF/,''))
  } catch {
    console.error('无法读取批量跟进 JSON 文件')
    return 2
  }
  if (!args || args.channel !== channel) {
    console.error('命令授权渠道与批次不符，未操作')
    return 2
  }
  console.log('⚠️ 仅执行本批次授权的交换申请，请勿移动鼠标')
  return runCliOperation(OPERATIONS.boss_followup_batch!.operation,args,{
    cdpPort,onSuccess: result=>console.log(JSON.stringify(result.data.items)),
  })
}
