<script setup>
import {computed,ref,nextTick} from 'vue'
import Icon from './Icon.vue'
import Scene from './Scene.vue'
import BaseButton from '@/components/ui/BaseButton.vue'
import {groups,scenes,flow} from './scenes'
const current=ref(scenes.find(s=>s.id===location.hash.slice(1)) || scenes.find(s=>s.id==='open'))
const index=computed(()=>scenes.findIndex(s=>s.id===current.value.id))
const narrow=ref(false), menu=ref(false), playing=ref(false), gallery=ref(false)
const selected=ref([{question_id:'tax',selected_keys:['gross']}])
const withAnswer=ref(false)
const override=ref(null)
let timer
function stop(){clearTimeout(timer);playing.value=false}
function go(id,auto=false){
  if(!auto) stop()
  menu.value=false
  gallery.value=false
  current.value=scenes.find(s=>s.id===id)
  if(!auto)withAnswer.value=false
  override.value=null
  history.replaceState(null,'','#'+id)
  nextTick(()=>document.querySelector('nav [aria-current]')?.scrollIntoView({block:'nearest'}))
}
function advance(id){
  const origin=current.value
  const following={resume:'watch',pausing:'pause',stopping:'cancel',auto:'open',uncertain:'open',offline:'open'}[id]
  go(id)
  if(['cancel','kept','stopping'].includes(id)){
    const keep={continuous:origin.continuous,steps:origin.steps,reply:origin.reply,file:origin.file}
    override.value=keep
    if(following)timer=setTimeout(()=>{go('cancel');override.value=keep},1600)
  }else if(following)timer=setTimeout(()=>go(following),1900)
}
function next(offset){go(scenes[(index.value+offset+scenes.length)%scenes.length].id)}
function play(){
  if(playing.value)return stop()
  stop()
  playing.value=true
  if(current.value.id!=='answered')withAnswer.value=false
  function show(i){
    const id=flow[i]
    go(id,true)
    if(id==='ask'||id==='done')return stop()
    timer=setTimeout(()=>show(i+1),id==='open'?3500:1900)
  }
  show(['ask','answered'].includes(current.value.id)?6:0)
}
function answer(data){
  selected.value=data
  go('answered')
  withAnswer.value=true
  play()
}
function keys(e){
  if(document.querySelector('dialog[open]')||e.target.closest('input,textarea,select'))return
  if(e.key==='Escape')menu.value=false
  if(e.key==='ArrowLeft')next(-1)
  if(e.key==='ArrowRight')next(1)
}
window.addEventListener('keydown',keys)
function overview(){stop(); gallery.value=!gallery.value;menu.value=false}
</script>
<template>
<div class="shell">
  <header class="toolbar">
    <button class="mobile" aria-label="选择场景" @click="menu=!menu"><Icon name="menu"/></button>
    <span class="mark"><Icon name="steps"/></span>
    <h1>会话执行过程</h1><span class="caption">交互设计稿</span>
    <div class="flex-1"></div>
    <BaseButton intent="ghost" @click="overview"><Icon name="grid"/>{{ gallery?'返回':'总览' }}</BaseButton>
    <div class="switch" v-if="!gallery">
      <button v-for="(v,i) in ['桌面','窄屏']" :key="v" :aria-pressed="narrow===!!i" @click="narrow=!!i"><Icon :name="i?'phone':'screen'"/>{{v}}</button>
    </div>
    <BaseButton @click="play"><Icon :name="playing?'pause':'play'"/>{{playing?'暂停演示':current.id==='ask'?'跳过提问':current.id==='answered'?'继续演示':'演示'}}</BaseButton>
  </header>
  <div class="layout">
    <button v-if="menu" class="shade" aria-label="收起目录" @click="menu=false"></button>
    <nav :class="{shown:menu}" aria-label="场景目录">
      <div class="catalog">场景目录 <span>{{scenes.length}}</span></div>
      <section v-for="[group,list] in groups" :key="group">
        <h2>{{group}}</h2>
        <button v-for="[id,name] in list" :key="id" :data-id="id" :aria-current="current.id===id?'step':null" @click="go(id)">
          <small>{{String(scenes.findIndex(s=>s.id===id)+1).padStart(2,'0')}}</small>{{name}}
          <Icon v-if="current.id===id" name="next"/>
        </button>
      </section>
    </nav>
    <main v-if="!gallery" class="stage">
      <div class="sceneHeading">
        <div><small>{{String(index+1).padStart(2,'0')}} / {{scenes.length}}</small><h2>{{current.name}}</h2></div>
        <div class="flex items-center gap-1">
          <button class="step" aria-label="上一个场景" @click="next(-1)"><Icon name="back"/></button>
          <button class="step" aria-label="下一个场景" @click="next(1)"><Icon name="next"/></button>
        </div>
      </div>
      <Scene :s="current" :override="override" :with-answer="withAnswer" :narrow="narrow" :selected="selected" :playing="playing" @answer="answer" @change="advance" @hold="stop" />
      <footer aria-live="polite"><strong>交互说明</strong><span>{{current.hint}}</span></footer>
    </main>
    <main v-else class="overview">
      <h2>全部场景 <small>点击任意画面进入交互</small></h2>
      <div class="gallery">
        <article v-for="(s,i) in scenes" :key="s.id">
          <h3>{{String(i+1).padStart(2,'0')}}　{{s.name}}</h3>
          <div inert><Scene :s="s" :selected="selected" mini /></div>
          <button @click="go(s.id)" :aria-label="'查看'+s.name"></button>
        </article>
      </div>
    </main>
  </div>
</div>
</template>
