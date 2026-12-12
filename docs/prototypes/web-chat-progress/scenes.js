// 截取同一任务的不同时间点；持续任务、简单问答等单独举例。
const read = ['读取文件 · 2 次', '归一化计价单位', '核对 36 项物料']
const all = [...read,'生成报价差异表']
const live = {active:true, time:'38 秒', steps:read}
const stopped = {steps:read, kind:'stop', title:'任务已停止'}
const timer = {continuous:true,steps:['检查收件箱','已归档 2 份报价'],panel:'waiting'}
const panel = {steps:read,panel:'paused'}
const done = {steps:all,kind:'done',title:'已完成',time:'1 分 23 秒',reply:'result',file:true}
export const groups = [
 ['发起任务', [
  ['send','发送请求','提交尚未确认，只显示发送状态。',{active:true,title:'正在发送…',noStop:true}],
  ['queue','排队等待','排队时间单独标注，尚未发生工具调用。',{title:'任务排队中',kind:'wait',active:true,time:'已等待 8 秒'}],
  ['think','开始处理','还没有工具活动，直接给出简短状态。',{title:'正在处理',active:true,time:'3 秒'}],
  ['plain','简单问答','没有调用工具，直接展示回答，不留空的过程入口。',{plain:true,reply:'plain'}],
  ['policy','长任务提示','使用已有的业务提示，不另加“对方正在输入”。',{title:'正在生成报价单，可能需要一点时间',active:true,time:'9 秒'}],
 ]],
 ['执行过程', [
  ['one','单次工具调用','单个动作只占一行。工具返回后，原记录更新为完成。',{active:true,time:'6 秒',title:'正在读取「青禾报价.xlsx」'}],
  ['compact','执行中 · 收起','点击当前动作，查看最近活动。没有总量时不显示百分比。',{...live,title:'正在生成报价差异表'}],
  ['open','执行中 · 展开','点击“读取文件”查看两份明细，再点当前动作可收起过程。',{...live,title:'正在生成报价差异表',open:true}],
  ['between','工具间隙','上一项已结束，未知下一步时不继续显示旧的进行中动作。',{...live,title:'已读取两份报价，仍在处理',steps:read.slice(0,1),time:'21 秒'}],
  ['sub','委派数字员工','保留委派关系。未提供子任务身份时使用平铺记录。',{...live,title:'采购助手正在核对物料',steps:['已交给采购助手','读取文件 · 2 次'],open:true}],
  ['long','长文件名','长名称可换行，耗时和展开按钮仍可使用。',{...live,title:'正在读取「青禾实业华东区第四季度办公设备采购报价单（含税修订版）.xlsx」',steps:['读取「云杉报价.xlsx」'],open:true}],
  ['quiet','长时间无新活动','只陈述最后一次更新，不猜测超时或百分比。',{...live,title:'仍在处理',time:'2 分 16 秒',note:'最近一次更新在 1 分 05 秒前 · 已核对 36 项物料'}],
  ['retryStep','单步未完成后继续','工具未完成不等同于整轮失败。展开后保留尝试记录。',{...live,title:'正在读取备用工作表',steps:['读取「青禾报价.xlsx」','!读取「云杉报价.xlsx」'],open:true}],
  ['batch','有明确总量','扩展示例。仅当业务返回可靠的已处理数和总数时显示进度条。',{...live,title:'正在核对物料',count:true,steps:read.slice(0,2)}],
  ['stream','开始输出正文','正文出现时默认收起过程，主动展开时保持阅读位置。',{...live,title:'正在撰写回复',steps:all,reply:'stream'}],
  ['final','保存结果','文件和回复已经可见，等待终态再提示完成。',{...done,kind:'live',active:true,title:'正在保存任务结果',time:'1 分 21 秒'}],
 ]],
 ['提问与持续任务',[
  ['ask','等待回答 · ask_user','沿用现有问题卡。选择一个口径并提交，查看答案回显和接续效果。',{steps:read.slice(0,1),ask:true}],
  ['answered','回答后继续','现有已答卡保留在会话中，原任务继续。',{...live,answered:true,title:'正在按所选口径核对报价',steps:read.slice(0,2)}],
  ['watch','持续执行中','持续任务沿用输入区上方的任务面板，可暂停或停止。',{...timer,panel:'running',title:'正在检查新报价',active:true}],
  ['sleep','定时休眠','显示下次唤醒时间，停止执行动画。可立即继续。',{...timer}],
  ['guard','达到本段上限','持续任务需要用户决定继续或停止。',{...timer,guard:true}],
  ['blocked','自动继续受阻','明确任务已保留，展示现有恢复入口。',{...timer,blocked:true}],
  ['pausing','正在暂停','控制请求在途，避免重复操作。',{...timer,panel:'running',pausing:true}],
  ['pause','已暂停','只保留最近活动，暂停与恢复操作集中在原任务面板。',{...timer,panel:'paused'}],
  ['resume','正在恢复','收到执行确认后才恢复当前动作。',{...timer,panel:'paused',resuming:true}],
 ]],
 ['异常与恢复', [
  ['uncertain','提交结果未确认','连接异常时保留原请求，避免重复提交。',{userError:'正在确认发送结果，请勿重复发送',retrying:true}],
  ['rejected','发送失败','失败信息紧贴用户消息，可重试，不产生空回复框。',{userError:'消息发送失败，请重试'}],
  ['offline','连接中断','保留上次确认的进度。连接问题不代表任务失败。',{steps:read,title:'连接中断，正在重新连接',kind:'wait',note:'上次更新 · 已核对 36 项物料'}],
  ['interrupt','执行中断','普通中断允许继续原任务，保留已执行记录。',{...panel,panel:'interrupted',note:'任务已中断，以下活动仅表示之前的操作，不代表任务已完成。'}],
  ['verify','本机结果待核对','本机执行结果未知时，沿用专用核对入口，不直接重试。',{steps:['读取文件 · 2 次','打开本机工作簿'],verify:true}],
  ['auto','本机自动恢复','恢复由后台处理，不增加人工确认。',{...panel,panel:'running',automatic:true}],
  ['failed','失败 · 无产物','没有正文和文件时，只在用户消息旁保留失败及重试入口。',{userError:'任务执行失败，请重试重新发起任务'}],
  ['partial','失败 · 有部分产物','保留已经生成的文件，明确它只包含部分成果。',{steps:[...read,'!生成差异表'],title:'任务未完成',kind:'warn',userError:'任务执行失败，请重试重新发起任务',reply:'partial',file:true}],
  ['stopping','正在停止','尚未收到停止确认，暂不显示已停止。',{steps:read,title:'正在停止任务',noStop:true,active:true}],
  ['cancel','停止 · 无产物','用户主动停止，保留可回看的活动，不提示执行失败。',stopped],
  ['kept','停止 · 有部分产物','已交付文件留在原回复内，停止不等于撤销操作。',{...stopped,reply:'partial',file:true}],
 ]],
 ['结果与回看', [
  ['done','完成 · 文件交付','完成后默认折叠。点击完成行回看活动，点击文件查看示意内容。',done],
  ['text','完成 · 文字回复','有工具活动但无附件时，保留简短的过程入口。',{...done,file:false,reply:'text'}],
  ['history','展开完成记录','完成后仍可展开。回看活动时，正文与文件不会被折叠。',{...done,open:true}],
  ['window','仅有近期记录','持续任务压缩后只展示可用记录，不声称这是全部过程。',{steps:['归档已收报价','检查收件箱','汇总本周报价'],kind:'done',title:'最近活动',open:true,note:'仅显示最近保留的活动',reply:'archive',continuous:true}],
  ['legacy','旧会话 · 无过程','旧会话没有可靠过程时，只显示已有回复和文件。',{reply:'result',file:true}],
  ['debug','调试模式','调试时仍显示用户状态，可另查事件类型，不展示参数和原始返回。',{...live,title:'正在生成报价差异表',debug:true,open:true}],
 ]],
 ['切换会话与恢复记录',[
  ['away','切走后后台执行','在另一个会话中，原会话保留运行指示。点“采购报价对比”返回。',{plain:true,reply:'plain',background:'running'}],
  ['unread','后台已结束','原会话显示未读圆点。点击进入查看实际结果，圆点本身不表示成功。',{plain:true,reply:'plain',background:'unread'}],
  ['restore','刷新后加载','查询原任务状态期间不重复发起任务。点击加载提示旁的按钮模拟返回。',{loading:true}],
  ['restored','恢复原任务','重新进入后按最新快照展示，保留已有记录，每次调用只出现一次。',{...live,title:'正在生成报价差异表',time:'47 秒',open:true}],
  ['orphan','仅保留结果事件','已知读取结果，缺少开始记录。按结果显示，不虚构执行时长。',{steps:['读取「云杉报价.xlsx」'],title:'最近活动',open:true,kind:'steps',reply:'text'}],
  ['early','排队时停止','尚未产生工具活动，不展示空的过程详情。',{title:'任务已停止',kind:'stop'}],
 ]],
]
export const scenes = groups.flatMap(([group,list])=>list.map(([id,name,hint,data])=>({id,group,name,hint,...data})))
export const flow = ['send','queue','think','one','between','ask','answered','open','stream','final','done']
