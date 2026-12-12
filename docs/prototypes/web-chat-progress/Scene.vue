<script setup>
import {computed,ref,watch,provide,nextTick} from 'vue'
import QuestionCard from '@/components/chat/QuestionCard.vue'
import DurableTaskStatus from '@/components/chat/DurableTaskStatus.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import FileTypeIcon from '@/components/FileTypeIcon.vue'
import Icon from './Icon.vue'
import {form} from './answers'
const props=defineProps({s:Object,override:Object,withAnswer:Boolean,mini:Boolean,narrow:Boolean,playing:Boolean,selected:Array})
const s=computed(()=>({...props.s,...props.override}))
const emit=defineEmits(['answer','change','hold'])
const expanded=ref(false), files=ref(false), dialog=ref(), modal=ref(''), thread=ref()
const manual=ref(false)
const names=['青禾报价.xlsx','云杉报价.xlsx']
const doc=computed(()=>props.s.reply==='partial'?'已核对物料清单.xlsx':'报价差异表.xlsx')
const row=computed(()=>{
  const s=props.s
  const waiting=s.guard?{kind:'continuous_guard'}:s.panel==='waiting'?{kind:'timer',wake_at:'2026-12-12T15:00:00+08:00',reason:'每小时检查一次供应商回信'}:null
  return {status:s.panel,execution_mode:s.continuous?'continuous':undefined,
    snapshot:{waiting:waiting&&{...waiting,wait_id:'demo',target_execution_id:'task'}},
    local_recovery_mode:s.automatic?'automatic':undefined,pause_requested:s.pausing,
    resume_requested:s.resuming,sleep_blocked:s.blocked,usage:s.continuous?{task_credits:18,session_credits:22}:undefined}
})
const previous=computed(()=>s.value.steps?.length>0)
const running=computed(()=>props.s.active&&!props.s.panel)
const canStop=computed(()=>(running.value||props.s.ask)&&!props.s.noStop)
const kind=computed(()=>props.s.kind || (props.s.active?'live':'steps'))
provide('apply',answers=>{if(props.s.ask)emit('answer',answers)})
watch(()=>props.s,s=>{
  if(!props.playing||s.ask||!previous.value)manual.value=false
  expanded.value=manual.value||!!s.open
  if(!expanded.value)files.value=false
  if(dialog.value?.open)dialog.value.close()
  nextTick(()=>{if(thread.value&&!manual.value)thread.value.scrollTop=s.ask||s.answered||props.withAnswer?thread.value.scrollHeight:0})
},{immediate:true})
function toggle(){
  manual.value=expanded.value=!expanded.value
}
function show(type){
  emit('hold')
  modal.value=type
  dialog.value.showModal()
}
function control(action){
  if(action==='cancel')return show('confirm')
  emit('change',action==='pause'?'pausing':props.s.continuous?'resume':'auto')
}
function confirmStop(){
  dialog.value.close()
  emit('change',props.s.id==='queue'?'early':props.s.ask||!previous.value?'cancel':'stopping')
}
</script>
<template>
<section class="device" :class="{phone:narrow,mini}">
  <div class="chatHead">
    <Icon name="chat"/>{{s.plain?'采购问答':s.continuous?'供应商回信跟进':'采购报价对比'}}
    <span>模拟会话</span>
  </div>
  <div v-if="s.background" class="sessions">
    <span>最近会话</span>
    <button @click="emit('change',s.background==='running'?'restored':'done')">
      采购报价对比 <span v-if="s.background==='running'" class="signal live" aria-label="执行中"></span>
      <span v-else class="rounded-full h-2 w-2 bg-primary-500" aria-label="未读"></span>
    </button>
    <span class="text-primary-600">采购问答</span>
  </div>
  <div v-if="s.loading" class="thread text-muted">
    正在加载原会话… <BaseButton intent="secondary" @click="emit('change','restored')">模拟加载完成</BaseButton>
  </div>
  <div v-else class="thread" ref="thread">
    <div class="column">
      <div class="user">
        <div class="bubble">
          {{s.plain?'采购报价里的 MOQ 是什么意思？':s.continuous?'每小时检查一次供应商回信，收到新报价就帮我归档。':'对比这两份采购报价，标出差异超过 10% 的物料，整理成 Excel。'}}
          <div v-if="!s.plain&&!s.continuous" class="attachments">
            <span v-for="name in names" :key="name"><FileTypeIcon kind="excel" class="w-4 h-4"/>{{name}}</span>
          </div>
        </div>
        <small>14:20</small>
        <div v-if="s.userError" class="errorLine">
          <Icon :name="s.retrying?'wait':'warn'"/>{{s.userError}}
          <BaseButton v-if="!s.retrying" intent="ghost" @click="emit('change','open')"><Icon name="retry"/>重试</BaseButton>
        </div>
      </div>
      <div v-if="s.answered||withAnswer" class="answered">
        <QuestionCard :answered="{form,answers:selected,controlId:'demo',acceptedAt:'2026-12-12T14:20:29'}"/>
      </div>
      <div v-if="s.title||s.reply||previous" class="assistant">
        <component :is="previous?'button':'div'" v-if="s.title||previous" class="summary" :class="kind"
          :aria-expanded="previous?expanded:undefined" @click="previous&&toggle()">
          <span class="signal" :class="kind"><Icon v-if="kind!=='live'" :name="kind==='done'?'check':kind"/></span>
          <span class="action">{{s.title||'最近活动'}}</span>
          <small v-if="s.time">{{s.time}}</small>
          <span v-if="previous" class="fold"><span v-if="s.title && s.id!=='window'">{{expanded?'收起':'查看'}}过程</span><Icon :name="expanded?'down':'next'"/></span>
        </component>
        <div v-if="s.count" class="meter"><progress :value="12" max="36"></progress>12 / 36 项</div>
        <p class="note" v-if="s.note">{{s.note}}</p>
        <ol v-if="expanded && previous" class="timeline">
          <li v-for="(step,i) in s.steps" :key="step" :class="{unfinished:step.startsWith('!')}">
            <span class="dot"><Icon :name="step.startsWith('!')?'warn':'check'"/></span>
            <div class="grow">
              <button v-if="step.includes('2 次')" class="inline-flex items-center gap-1" :aria-expanded="files" @click="files=!files">
                {{step}}<Icon :name="files?'down':'next'"/>
              </button>
              <span v-else>{{step.replace(/^!/,'')}}</span>
              <ul v-if="step.includes('2 次')&&files" class="details">
                <li v-for="name in names" :key="name"><FileTypeIcon kind="excel" class="h-4 w-4"/>{{name}}</li>
              </ul>
            </div>
            <small>{{step.startsWith('!')?'未完成':'已完成'}}</small>
          </li>
        </ol>
        <details v-if="s.debug" class="debug"><summary>调试详情 · 公开事件</summary>
          <code>tool_start　读取文件<br>tool_result　读取文件 · 成功<br>…<br>tool_start　生成报价差异表</code>
        </details>
        <div v-if="s.reply" class="reply" :class="{divided:previous}">
          <p v-if="s.reply==='plain'">MOQ 指最小起订量。例如 MOQ 为 100 件，表示供应商每次至少接受 100 件的订单。</p>
          <p v-else-if="s.reply==='archive'">本周收到的 6 份报价已归档。</p>
          <p v-else-if="s.reply==='partial'">已核对 36 项物料，差异表尚未生成。可以先查看已核对的清单。</p>
          <p v-else>已核对 <b>36 项</b>物料，其中 <b>3 项</b>差异超过 10%<span v-if="s.reply==='stream'" class="cursor"></span><span v-else>。差异最大的是显示器支架，云杉的报价比青禾低 18%。</span></p>
          <button v-if="s.file" class="file" @click="show('file')">
            <FileTypeIcon kind="excel" class="h-9 w-9"/><span>{{doc}}<small>24 KB · Excel 工作表</small></span><Icon name="eye"/>
          </button>
        </div>
        <QuestionCard v-if="s.ask" :card="{runnerId:'quote',waitId:form.wait_id,form}"/>
      </div>
      <small v-if="s.reply&&!s.active" class="stamp">14:21</small>
    </div>
  </div>
  <div class="composer">
    <div class="column">
      <DurableTaskStatus v-if="s.panel" :row="row" :busy="!!(s.pausing||s.resuming)" @control="control"/>
      <div v-if="s.verify" class="rounded-lg mb-3 bg-warning-50 border border-warning-200 p-3 text-sm">
        {{$t('chat.recovery.dispatchUnconfirmed')}}
        <div class="flex gap-2 flex-wrap mt-2">
          <BaseButton @click="emit('change','auto')">{{$t('chat.recovery.verifyAndContinue')}}</BaseButton>
          <BaseButton intent="secondary" @click="emit('change','cancel')">{{$t('chat.recovery.endWait')}}</BaseButton>
        </div>
      </div>
      <div class="inputMock">
        <span>输入您的问题或任务...</span>
        <div class="flex items-center gap-3">
          <Icon name="clip"/><span class="flex-1"></span>
          <label><input disabled type="checkbox" :checked="s.continuous"> 持续执行</label>
          <button v-if="canStop" class="round halt" aria-label="停止生成" @click="show('confirm')"><Icon name="stop"/></button>
          <button v-else disabled class="round" aria-label="发送"><Icon name="arrow"/></button>
        </div>
      </div>
    </div>
  </div>
  <dialog ref="dialog" class="modal" aria-label="模拟会话对话框">
    <template v-if="modal==='confirm'">
      <b>确定要停止生成吗？</b>
      <div class="mt-5 flex justify-end gap-2"><BaseButton intent="secondary" @click="dialog.close()">取消</BaseButton><BaseButton intent="danger" @click="confirmStop">停止任务</BaseButton></div>
    </template>
    <template v-else>
      <div class="flex items-center justify-between"><b>{{doc}}</b><button aria-label="关闭" @click="dialog.close()"><Icon name="close"/></button></div>
      <p class="text-xs text-muted my-3">示例预览 · 节选 3 行，单价单位为元</p>
      <table><thead><tr><th>物料</th><th>青禾</th><th>云杉</th><th v-if="s.reply!=='partial'">差异</th></tr></thead>
      <tbody><tr v-for="r in [['显示器支架',100,82,'−18%'],['网线',20,23,'+15%'],['扩展坞',200,176,'−12%']]" :key="r[0]"><td v-for="cell in r.slice(0,s.reply==='partial'?3:4)" :key="cell">{{cell}}</td></tr></tbody></table>
    </template>
  </dialog>
</section>
</template>
