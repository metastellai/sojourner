<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref,watch} from 'vue'
import Plot from './Plot.vue'
import ReplayPreview from './ReplayPreview.vue'
import RobotPlaybackLab from './RobotPlaybackLab.vue'
type Point=[number,number|null]
type Media={camera:string;linked:boolean;source:string|null;url?:string;segments?:number[][];gaps:number[][];frames:[number,string][];frame_base?:string;can_build?:boolean;duration?:number}
type Episode={id:string;start_ns:number|null;duration:number|null;task:string;phase:string;complete:boolean|null;verified:boolean|null;jump_count:number|null;reconnects:number|null;missing:string[];drops:Record<string,number>;validation:boolean;blockers:string[];existing_export:string|null;admission:string|null;camera_coverage:Record<string,number>}
type Topic={count:number;hz:number|null;duration:number;gaps:number[][];gap_count:number|null;aligned:boolean;indexed:boolean}
type Detail=Episode&{topics:Record<string,Topic>;media:Media[];notes:string[];timeline:string;clock_events:unknown[]}
type Run={id:string;episode:string;kind:string;camera:string|null;state:string;created:number;error?:string;frames?:number;output?:string;training_ready?:boolean;report_url?:string}
type Curve={topic:string;aligned:boolean;series:Record<string,Point[]>}
type Source<T>={data?:T;fresh?:boolean;error?:string}
type Status={rejection?:{time:number;text:string};observed:number;recorder:{fresh:boolean;age:number;phase:string|null;session:string|null;recording:boolean;teleop_enabled:boolean;factory_main_mode:number|null;pico_input_mode:string|null;mode_notice:string|null;errors:Record<string,string>|null};pico:{age:number|null;connected:boolean};clock:{verified?:boolean;unverified_hosts?:string[]};cameras:Record<string,{fps:number|null;age:number|null;preview_version:string|null;input_fps?:(number|null)[]}>;sources:{cc?:Source<{isMcRunning:boolean;isMotionUp:boolean;isEthercatSlaveOnline:boolean;workMode:string}>;passive?:Source<{battery?:{batsoc:number;voltage:number;charge_status:string}[]}>;lifter?:Source<{state:string;label:string;latest:{text:string;stamp:number}|null}>}}
type PicoState={usb:boolean;reverse:boolean|null;foreground:boolean|null;connection:string|null}
type Board={rows:{name:string;image:string;state:string;started:string;restarts:number}[];ethercat:{all_op:boolean|null;observed:number;in_op?:number}|null}
type Operation={id:string;action:string;label:string;state:string;stamp:number;text:string}
type Tools={inputs:{pico?:Source<PicoState>;motion?:Source<Board>;vision?:Source<Board>};actions:Record<string,string>;records:Operation[];active:boolean;control_network:boolean}
const tools=ref<Tools>()
const dialog=ref<HTMLDialogElement>()
const pendingAction=ref('')
const clearConfirmed=ref(false), estopConfirmed=ref(false), operatorKey=ref(''), sending=ref(false)
const recentAction=ref('')
const cameraOrder=['wrist_left','stereo','wrist_right']
const verifiedUsbReplay='teleop_20261206_204510_f604a9ae'
const headModes={left:'左目',right:'右目',stereo:'双目拼接'} as const
const headView=ref<keyof typeof headModes>('left')
const headEyeRatio=ref(5/6)
function rememberHeadRatio(event:Event,camera:string){
  if(camera!=='stereo')return
  const media=event.currentTarget
  const size=media instanceof HTMLVideoElement?[media.videoWidth,media.videoHeight]:
    media instanceof HTMLImageElement?[media.naturalWidth,media.naturalHeight]:[0,0]
  const [width,height]=size
  if(width && height) headEyeRatio.value=width/(2*height)
}
function cameraTitle(name:string){
  return name==='stereo' ? '头部（'+headModes[headView.value]+'）' : cameraNames[name]
}
function cameraFps(name:string, camera:Status['cameras'][string]){
  const format=(fps:number|null|undefined)=>fps==null?'—':fps.toFixed(1)
  if(name!=='stereo')return format(camera.fps)+' fps'
  const [left,right]=camera.input_fps??[]
  if(headView.value==='stereo')return '左/右 '+format(left)+' / '+format(right)+' fps'
  return format(headView.value==='left'?left:right)+' fps'
}
function syncAndRemember(event:Event,camera:string){
  rememberHeadRatio(event,camera)
  sync()
}
function independentVideo(camera:string){
  return document.getElementById('video-'+camera) as HTMLVideoElement|null
}
function playIndependent(camera:string){
  const video=independentVideo(camera)
  if(!video)return
  if(video.paused)void video.play().catch(()=>{})
  else video.pause()
}
function seekIndependent(event:Event,camera:string){
  const video=independentVideo(camera)
  if(video)video.currentTime=Number((event.target as HTMLInputElement).value)
}

const enlarged=ref('')
async function toggleCamera(event:MouseEvent,name:string){
  const picture=(event.currentTarget as HTMLElement).closest<HTMLElement>('.picture')
  if(!picture)return
  if(document.fullscreenElement===picture){await document.exitFullscreen();return}
  if(enlarged.value===name){enlarged.value='';return}
  try{await picture.requestFullscreen()}
  catch{enlarged.value=name}
}
function closeEnlarged(event:KeyboardEvent){if(event.key==='Escape')enlarged.value=''}

const pages=[{id:'live',label:'实时总览',icon:'◉',about:'查看录制与设备状态'},{id:'episodes',label:'录制列表',icon:'▤',about:'浏览已保存的遥操记录'},{id:'review',label:'单段回看',icon:'▷',about:'在同一时间轴回看相机与信号'},{id:'exports',label:'数据导出',icon:'⇩',about:'生成和查看 10 Hz LeRobot 数据集'},{id:'tools',label:'设备与操作',icon:'◇',about:'遥操准备、Pico 连接和 UDoke 运行状态'}]
const station=ref<Status>()
const episodes=ref<Episode[]>([])
const detail=ref<Detail>()
const jobs=ref<Run[]>([])
const route=ref(location.hash.slice(2)||'live')
watch(route,()=>{enlarged.value=''})
const page=computed(()=>pages.find(p=>p.id===route.value.split('/')[0])??pages[0])
const replayLab=new URLSearchParams(location.search).get('replayLab')==='1' && ['127.0.0.1','localhost'].includes(location.hostname)
const replayCursor=ref<number>()
function followReplay(value:number|undefined){
  replayCursor.value=value
  if(value!==undefined){playing.value=false;seek(value)}
}
const offlineReplayPreview=new URLSearchParams(location.search).get('dryrun')==='1'
const currentEpisode=computed(()=>route.value.split('/')[1]||'')
const error=ref(''), listFilter=ref(''), completeOnly=ref(false)
const exportSelection=ref('')
const busy=ref(false)
const cameraNames:Record<string,string>={stereo:'头部双目（拼接）',wrist_left:'左腕',wrist_right:'右腕'}
const topicChoices=[['left_arm','左臂'],['right_arm','右臂'],['lifter','升降'],['head','头部'],['waist','腰部'],['/ecat/left_grip/state','左夹爪反馈'],['/ecat/right_grip/state','右夹爪反馈'],['/sensor/imu/x86','IMU · motion'],['/sensor/imu/orin','IMU · vision'],['/mc/ft_states/L_hand_ft','左腕力'],['/mc/ft_states/R_hand_ft','右腕力'],['/mc/odom','底座里程计']]
const selectedGroup=ref('right_arm'), selectedField=ref('')
const result=ref<Curve[]>([])
const chartBusy=ref(false)
const position=ref(0), speed=ref(1), playing=ref(false), windowLen=ref(12), windowStart=ref(0)
const duration=computed(()=>Math.max(.01,...Object.values(detail.value?.topics??{}).filter(t=>t.aligned||detail.value?.timeline==='independent').map(t=>t.duration)))
const windowEnd=computed(()=>Math.min(duration.value,windowStart.value+windowLen.value))
const fields=computed(()=>{const [first,second]=result.value;return Object.keys(first?.series??second?.series??{})})
const lines=computed(()=>result.value.flatMap((value,i)=>{
  const data=value.series[selectedField.value]
  return data?[{name:i===0?'指令 / 源数据':'实测',color:i===0?'#f4be78':'#78c0b9',points:data}]:[]
}))
const gaps=computed(()=>result.value.flatMap(c=>detail.value?.topics[c.topic]?.gaps??[]))
const noSync=computed(()=>detail.value?.timeline==='independent'||result.value.some(c=>!c.aligned))
const filtered=computed(()=>episodes.value.filter(e=> (!completeOnly.value||e.complete) && (e.id+' '+taskName(e.task)).toLowerCase().includes(listFilter.value.toLowerCase())))
const selectedExport=computed(()=>episodes.value.find(e=>e.id===exportSelection.value))
const orderedMedia=computed(()=>cameraOrder.flatMap(name=>(detail.value?.media??[]).filter(item=>item.camera===name)))
const liveCameras=computed(()=>cameraOrder.flatMap(name=>{const camera=station.value?.cameras[name];return camera?[[name,camera] as const]:[]}))
const cameraTimes=ref<Record<string,number>>({})
let timer:number, frameId=0, last=0, chartSequence=0, refreshing=false
let videoTick=0
function taskName(task:unknown) {
  if(typeof task==='string')return task||'未分组'
  if(task&&typeof task==='object')return String((task as Record<string,unknown>).name??(task as Record<string,unknown>).task??'未分组')
  return '未分组'
}
function date(ns:number|null) {return ns ? new Date(ns/1e6).toLocaleString('zh-CN',{hour12:false}) : '—'}
function sec(value?:number|null) {return value == null ? '—' : value.toFixed(1)+' s'}
function bool(value:boolean|undefined,label='正常') {return value==null?'待确认':value?label:'未就绪'}
function formatWork(mode?:string){return ({teleop:'厂商遥操',joystick:'摇杆控制',develop:'开发者模式',auto_task:'自动任务',standby:'待机'} as Record<string,string>)[mode??'']||'待确认'}
function core(mode?:number|null, enabled?:boolean){if(mode==null)return enabled?'状态待确认':'未开启';return ({0:'未开启',7:'原地全身遥操',8:'移动模式（底盘）'} as Record<number,string>)[mode]??`未知（${mode}）`}
function phase(value?:string|null){return ({ready:'待机',waiting_for_b_release:'等待松开 B 键',recording:'录制中',stopping:'停止中',arming:'准备中',starting:'准备中',finalizing:'保存中',failed:'故障',stopped:'已停止'} as Record<string,string>)[value??'']||'待确认'}
function shortTime(value:number){return new Date(value*1000).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false})}
function containerLabel(state:string){return ({running:'运行中',exited:'已停止',dead:'异常退出',restarting:'正在重启',created:'已创建',paused:'暂停',removing:'移除中'} as Record<string,string>)[state]||'待确认'}
function signalLabel(value?:boolean|null,yes='已连接',no='未连接'){return value==null?'待确认':value?yes:no}
const peek=computed(()=>tools.value?.inputs.pico?.fresh?tools.value.inputs.pico.data:undefined)
const ecat=computed(()=>tools.value?.inputs.motion?.fresh?tools.value.inputs.motion.data?.ethercat?.all_op:undefined)
const cc=computed(()=>station.value?.sources.cc?.fresh?station.value.sources.cc.data:undefined)
function openConfirmation(action:string){
  pendingAction.value=action
  clearConfirmed.value=false
  estopConfirmed.value=false
  dialog.value?.showModal()
}
function closeConfirmation(){
  pendingAction.value=''
  dialog.value?.close()
}
async function confirmControl(){
  if(!pendingAction.value||!clearConfirmed.value||!estopConfirmed.value||!operatorKey.value.trim())return
  sending.value=true;error.value='';recentAction.value=''
  try {
    const r=await fetch('/api/actions/'+pendingAction.value,{method:'POST',headers:{
      'Content-Type':'application/json','X-CRUZR-Operator-Key':operatorKey.value.trim()},
      body:JSON.stringify({cleared:true,estop_attended:true}),signal:AbortSignal.timeout(7000)})
    const body=await r.json()
    if(!r.ok)throw new Error(typeof body.detail==='string'?body.detail:'操作未受理')
    recentAction.value='已受理：'+body.label
    closeConfirmation()
    tools.value=await api('/api/tools')
  }catch(e){error.value=String(e);closeConfirmation()}finally{sending.value=false}
}
async function api<T>(path:string,method='GET'):Promise<T>{
  const r=await fetch(path,{method,cache:'no-store',signal:AbortSignal.timeout(12500)})
  if(!r.ok){const v=await r.json().catch(()=>({}));throw new Error(typeof v.detail==='string'?v.detail:`请求失败（${r.status}）`)}
  return r.json()
}
async function getList(){episodes.value=await api('/api/episodes')}
async function refresh(){
  if(refreshing)return
  refreshing=true
  try{
    if(page.value.id==='live'||page.value.id==='tools')station.value=await api('/api/status')
    if(page.value.id==='tools')tools.value=await api('/api/tools')
    if(page.value.id==='exports'||page.value.id==='review'){
      const before=jobs.value
      jobs.value=await api('/api/jobs')
      if(page.value.id==='review'&&currentEpisode.value&&jobs.value.some(j=>j.episode===currentEpisode.value&&j.kind==='media'&&j.state==='finished'&&before.find(b=>b.id===j.id)?.state!=='finished'))await loadDetail(false)
    }
  }catch(e){error.value=String(e)}finally{refreshing=false}
}
async function loadDetail(reset=true){
  if(reset){detail.value=undefined;position.value=0;windowStart.value=0;playing.value=false;cameraTimes.value={};result.value=[]}
  const id=currentEpisode.value
  if(!id)return
  const value=await api<Detail>(`/api/episodes/${id}`)
  if(currentEpisode.value!==id)return
  detail.value=value
  if(reset)await loadCurves()
}
async function onRoute(){
  error.value=''
  try{
    if(['episodes','review','exports'].includes(page.value.id)) await getList()
    if(page.value.id==='review')await loadDetail()
    else playing.value=false
    await refresh()
  }catch(e){error.value=String(e)}
}
async function loadCurves(){
  const d=detail.value
  if(!d)return
  const n=++chartSequence
  const group=selectedGroup.value
  const command=group.startsWith('/')?group:`/mc/${group}/joint_command`
  const first=d.topics[command]?command:('/mc/whole_joint_states' in d.topics?'/mc/whole_joint_states':'/mc/joint_states')
  const feedback=d.timeline==='independent'?null:(d.topics['/mc/whole_joint_states']?.aligned?'/mc/whole_joint_states':'/mc/joint_states')
  const targets=group.startsWith('/')||!d.topics[first]?.aligned||!feedback||first===feedback||!d.topics[feedback]?[first]:[first,feedback]
  chartBusy.value=true
  try{
    const q=(t:string)=>api<Curve>(`/api/episodes/${d.id}/curves?topic=${encodeURIComponent(t)}&start=${windowStart.value}&end=${Math.max(windowEnd.value,windowStart.value+.001)}&pixels=360`)
    const data=await Promise.all(targets.map(q))
    if(n!==chartSequence)return
    result.value=data
    if(!fields.value.includes(selectedField.value))selectedField.value=fields.value[0]??''
  }catch(e){if(n===chartSequence)error.value=String(e)}
  finally{if(n===chartSequence)chartBusy.value=false}
}
function updateRoute(){route.value=location.hash.slice(2)||'live'}
function selectEpisode(id:string){location.hash=`/review/${id}`}
function videoTime(m:Media,t:number){
  for(const [a,b,offset,span] of m.segments??[])if(t>=a&&t<=b+.03)return Math.max(0,offset+Math.min(span-.001,t-a))
  return null
}
function frameAt(m:Media,t:number){
  if(m.gaps.some(([a,b])=>t>a+.07&&t<b-.07))return ''
  let lo=0,hi=m.frames.length
  while(lo<hi){const mid=(lo+hi)>>1;if(m.frames[mid][0]<=t)lo=mid+1;else hi=mid}
  const v=m.frames[lo-1]
  return v&&t-v[0]<.85?m.frame_base+v[1]+'.jpg':''
}
function displayedTime(m:Media){return m.linked?position.value:(cameraTimes.value[m.camera]??0)}
function sync(){
  for(const m of detail.value?.media??[]){
    if(!m.linked||!m.url)continue
    const el=document.querySelector<HTMLVideoElement>('#video-'+m.camera)
    if(!el)continue
    const t=videoTime(m,position.value)
    if(t===null){el.pause();continue}
    if(el.readyState&&Math.abs(el.currentTime-t)>(playing.value ? .20 : .035))el.currentTime=t
    el.playbackRate=speed.value
    if(playing.value&&el.paused)el.play().catch(()=>{})
    if(!playing.value&&!el.paused)el.pause()
  }
}
function seek(t:number){
  position.value=Math.max(0,Math.min(duration.value,t))
  if(t<windowStart.value||t>windowEnd.value){
    windowStart.value=Math.max(0,Math.min(duration.value-windowLen.value,t-windowLen.value/5))
    void loadCurves()
  }
  sync()
}
function tick(now:number){
  if(playing.value&&last){
    const next=position.value+(now-last)*speed.value/1000
    position.value=Math.min(next,duration.value)
    if(position.value>=duration.value)playing.value=false
    if(position.value>windowEnd.value){windowStart.value=Math.max(0,Math.min(duration.value-windowLen.value,position.value));void loadCurves()}
    if(now-videoTick>100){sync();videoTick=now}
  }
  last=now;frameId=requestAnimationFrame(tick)
}
async function action(kind:'export'|'media',camera?:string){
  const id=kind==='export'?exportSelection.value:currentEpisode.value
  busy.value=true;error.value=''
  try{
    await api(`/api/episodes/${id}/${kind==='media'?'media/'+camera:'export'}`,'POST')
    await refresh()
  }catch(e){error.value=String(e)}finally{busy.value=false}
}
function jobLabel(state:string){return ({queued:'排队中',running:'进行中',finished:'完成',failed:'失败',interrupted:'已中断',waiting:'等待预检',ready:'已准备',preparing:'预检中',blocked:'未通过'} as Record<string,string>)[state]||'待确认'}
watch(route,onRoute)
watch(selectedGroup,loadCurves)
watch(windowLen,()=>{windowStart.value=Math.max(0,Math.min(position.value,duration.value-windowLen.value));void loadCurves()})
watch([playing,speed],sync)
onMounted(()=>{window.addEventListener('hashchange',updateRoute);void onRoute();timer=window.setInterval(refresh,2500);frameId=requestAnimationFrame(tick)})
onUnmounted(()=>{window.removeEventListener('hashchange',updateRoute);clearInterval(timer);cancelAnimationFrame(frameId)})
</script>

<template>
  <div class="shell" @keydown="closeEnlarged">
    <aside class="rail">
      <a href="#/live" class="brand"><span class="mark">C</span><span><strong>CRUZR S2</strong><small>采集工作台</small></span></a>
      <nav aria-label="主导航"><a v-for="item in pages" :key="item.id" :href="'#/'+item.id" :class="{selected:page.id===item.id}" :aria-current="page.id===item.id?'page':undefined"><span class="nav-icon">{{item.icon}}</span>{{item.label}}</a></nav>
      <div class="rail-end"><span class="dot neutral"></span> P6000 <span class="tag">只读监控</span></div>
    </aside>
    <main>
      <div class="topline"><span>CRUZR S2 / {{ page.label }}</span><span class="muted">{{station?.observed ? '状态更新 '+new Date(station.observed*1000).toLocaleTimeString('zh-CN') : ''}}</span></div>
      <header class="heading">
        <div><h1>{{page.label}}</h1><p>{{page.about}}</p></div>
        <a v-if="page.id==='review'" class="button ghost" href="#/episodes">返回录制列表</a>
      </header>
      <div v-if="error" class="banner warn" role="alert">{{error}}<button class="text" @click="error=''">关闭</button></div>
      <template v-if="page.id==='live'">
        <section class="cards">
          <article class="panel metric"><p>运控与工作模式</p><strong>{{station?.sources.cc?.fresh?bool(station.sources.cc.data?.isMcRunning,'运行中'):'待确认'}}</strong><span>{{formatWork(station?.sources.cc?.fresh?station.sources.cc.data?.workMode:undefined)}} · EtherCAT {{station?.sources.cc?.fresh?bool(station.sources.cc.data?.isEthercatSlaveOnline,'在线'):'待确认'}}</span></article>
          <article class="panel metric"><p>录制器</p><strong>{{phase(station?.recorder.phase)}}</strong><span :title="station?.recorder.session||station?.recorder.mode_notice||'无当前会话'">{{station?.recorder.session||station?.recorder.mode_notice||'无当前会话'}}</span></article>
          <article class="panel metric"><p>板间时钟</p><strong :class="{okay:station?.clock.verified}">{{station?.clock.verified===true?'已核验':station?.clock.verified===false?'未核验':'待确认'}}</strong><span>{{station?.clock.verified===false?'等待两板时钟同步':'以录制器检查为准'}}</span></article>
          <article class="panel metric"><p>Pico 连接</p><strong>{{station?station.pico.connected?'输入在线':'无新输入':'待确认'}}</strong><span>{{station?.recorder.pico_input_mode==='factory'?'厂商直连':station?.recorder.pico_input_mode==='project'?'项目会话':'来源待确认'}} · {{sec(station?.pico.age)}}</span></article>
        </section>
        <section class="panel info live-preview">
          <h2>相机画面</h2>
          <div class="view-grid live-cameras">
            <article v-for="[name,camera] of liveCameras" :key="name" class="panel camera">
              <header><strong :title="cameraTitle(name)">{{cameraTitle(name)}}</strong><span>{{cameraFps(name,camera)}}</span></header>
              <div class="picture" :class="{enlarged:enlarged===name,'single-eye':name==='stereo'&&headView!=='stereo','right-eye':name==='stereo'&&headView==='right'}" :style="name==='stereo'?{'--eye-ratio':headEyeRatio}:undefined">
                <div class="head-modes" v-if="name==='stereo'" role="group" aria-label="头部画面">
                  <button v-for="(label,mode) in headModes" :key="mode" type="button" :aria-pressed="headView===mode" @click="headView=mode">{{label}}</button>
                </div>
                <div v-if="camera.preview_version" class="media-viewport">
                  <img :src="'/api/live/'+name+'.jpg?v='+camera.preview_version" :alt="cameraTitle(name)" @load="rememberHeadRatio($event,name)" @click="toggleCamera($event,name)">
                </div>
                <span v-else>无预览</span>
                <button v-if="camera.preview_version" class="zoom" type="button" :aria-label="cameraTitle(name)+'：切换全屏'" @click="toggleCamera($event,name)">全屏</button>
              </div>
              <footer><span>帧龄</span><span>{{sec(camera.age)}}</span></footer>
            </article>
          </div>
        </section>
        <section class="live-bottom">
          <article class="panel info"><h2>设备与保护</h2><dl>
             <dt>遥操模式</dt><dd>{{station?.recorder.fresh?core(station.recorder.factory_main_mode,station.recorder.teleop_enabled):'待确认'}}</dd>
             <template v-for="n in 2" :key="n">
               <dt>电池 {{n}}</dt><dd v-if="station?.sources.passive?.fresh && station.sources.passive.data?.battery?.[n-1]">{{station.sources.passive.data.battery[n-1].batsoc.toFixed(1)}}% · {{station.sources.passive.data.battery[n-1].voltage.toFixed(1)}} V · {{station.sources.passive.data.battery[n-1].charge_status}}</dd><dd v-else>待确认</dd>
             </template>
             <dt>升降架看护</dt><dd>{{station?.sources.lifter?.fresh?station.sources.lifter.data?.label:'待确认'}}</dd>
             <dt>看护最近动作</dt><dd :title="station?.sources.lifter?.data?.latest?.text">{{station?.sources.lifter?.data?.latest ? shortTime(station.sources.lifter.data.latest.stamp)+' '+station.sources.lifter.data.latest.text : '暂无动作记录'}}</dd>
             <template v-if="station?.rejection"><dt>最近起录拒绝</dt><dd :title="station.rejection.text">{{shortTime(station.rejection.time)}} {{station.rejection.text}}</dd></template>
          </dl></article>
        </section>
        <details class="panel info technical"><summary>技术详情</summary><pre>{{JSON.stringify(station,null,2)}}</pre></details>
      </template>
      <template v-else-if="page.id==='episodes'">
        <section class="panel list"><div class="toolbar"><input v-model="listFilter" placeholder="搜索会话编号或任务" aria-label="搜索录制"><label><input v-model="completeOnly" type="checkbox"> 仅完整录制</label><span class="push">{{filtered.length}} 段</span><button class="ghost" @click="getList">刷新</button></div>
          <div class="scroll"><table><thead><tr><th>会话 / 时间</th><th>任务</th><th>时长</th><th>数据完整性</th><th>时钟 / 掉线</th><th>导出</th></tr></thead>
            <tbody><tr v-for="e in filtered" :key="e.id"><td><a :href="'#/review/'+e.id">{{date(e.start_ns)}}</a><small :title="e.id">{{e.id}}</small></td><td>{{taskName(e.task)}}</td><td>{{sec(e.duration)}}</td><td><span class="tag" :class="e.complete?'good':'caution'">{{e.complete?'完整':e.validation?'诊断':e.phase==='writer_failed'?'写入失败':'待核验'}}</span><small>相机 {{Object.values(e.camera_coverage).filter(Boolean).length}}/3<span v-if="e.missing.length"> · 缺 {{e.missing.length}} 路</span></small><small v-if="Object.values(e.drops).some(Boolean)">写入有丢包</small></td><td>{{e.verified?'已核验':'未确认'}}<small>跳变 {{e.jump_count??'—'}} · 重连 {{e.reconnects??'—'}}</small></td><td>{{e.existing_export?jobLabel(e.existing_export):'—'}}</td></tr></tbody>
          </table></div><p class="empty" v-if="!filtered.length">没有匹配的录制</p>
        </section>
      </template>
      <template v-else-if="page.id==='review'">
        <section v-if="!detail" class="panel info"><label>选择录制 <select :value="currentEpisode" @change="selectEpisode(($event.target as HTMLSelectElement).value)"><option value="">选择一段已保存的录制</option><option v-for="e in episodes" :key="e.id" :value="e.id">{{date(e.start_ns)}} · {{e.id}}</option></select></label></section>
        <template v-else>
          <div class="session-bar"><strong>{{date(detail.start_ns)}}</strong><span>{{detail.id}}</span><span class="tag">{{detail.complete?'完整录制':'录制数据不全'}}</span><span class="tag" :class="{good:detail.id===verifiedUsbReplay}">{{detail.id===verifiedUsbReplay?'实体可回放':'实体候选 '+(detail.admission?jobLabel(detail.admission):'无')}}</span><span class="muted" v-if="detail.timeline!=='independent'">共同接收时间</span></div>
          <div v-if="detail.id===verifiedUsbReplay && detail.missing.length" class="banner warn">原始录制缺少 {{detail.missing.join('、')}}。已核对实体回放使用的目标、反馈和时钟。</div>
          <div v-if="noSync || detail.notes.length" class="banner warn">{{noSync?'部分时间轴独立显示。来源时钟未经核验或缺定位记录。':''}} {{detail.notes.join(' · ')}}</div>
          <div class="view-grid">
            <article v-for="m in orderedMedia" :key="m.camera" class="panel camera">
              <header><strong :title="cameraTitle(m.camera)">{{cameraTitle(m.camera)}}</strong><span class="tag">{{m.source==='export'?'导出 MP4':m.source==='cache'?'原始帧缓存':m.source==='preview'?'JPEG 预览':'未生成'}}</span></header>
              <div class="picture" :class="{enlarged:enlarged===m.camera,'single-eye':m.camera==='stereo'&&headView!=='stereo','right-eye':m.camera==='stereo'&&headView==='right'}" :style="m.camera==='stereo'?{'--eye-ratio':headEyeRatio}:undefined">
                <div class="head-modes" v-if="m.camera==='stereo'" role="group" aria-label="头部画面">
                  <button v-for="(label,mode) in headModes" :key="mode" type="button" :aria-pressed="headView===mode" @click="headView=mode">{{label}}</button>
                </div>
                <div v-if="m.url||m.frames.length" class="media-viewport">
                  <video v-if="m.url" :id="'video-'+m.camera" :src="m.url" :controls="!m.linked && (m.camera!=='stereo'||headView==='stereo')" muted playsinline preload="metadata" @click="m.linked && toggleCamera($event,m.camera)" @loadedmetadata="syncAndRemember($event,m.camera)" @timeupdate="!m.linked && (cameraTimes[m.camera]=($event.currentTarget as HTMLVideoElement).currentTime)" :class="{hidden:m.linked&&videoTime(m,position)===null}"/>
                <img v-else-if="m.frames.length&&frameAt(m,displayedTime(m))" :src="frameAt(m,displayedTime(m))" :alt="cameraTitle(m.camera)" @load="rememberHeadRatio($event,m.camera)" @click="toggleCamera($event,m.camera)">
                </div>
                <span v-if="m.url?(m.linked&&videoTime(m,position)===null):!frameAt(m,displayedTime(m))">此时无可用帧</span>
                <button v-if="m.url||m.frames.length" class="zoom" type="button" :aria-label="cameraTitle(m.camera)+'：切换全屏'" @click="toggleCamera($event,m.camera)">全屏</button>
              </div>
              <footer>
                <template v-if="!m.linked&&m.url&&m.camera==='stereo'&&headView!=='stereo'">
                  <button type="button" class="text" @click="playIndependent(m.camera)">播放／暂停</button>
                  <input type="range" min="0" :max="m.duration??0" step=".01" :value="cameraTimes[m.camera]??0" @input="seekIndependent($event,m.camera)" aria-label="头部独立时间">
                </template>
                <input v-if="!m.linked&&m.frames.length" type="range" min="0" :max="m.duration" step=".01" v-model.number="cameraTimes[m.camera]" :aria-label="cameraTitle(m.camera)+'独立时间'">
                <button class="text" v-if="m.can_build" :disabled="busy || jobs.some(j=>j.kind==='media'&&j.camera===m.camera&&j.episode===detail!.id&&['queued','running'].includes(j.state))" @click="action('media',m.camera)">生成原始帧回看缓存</button>
                <span v-if="!m.linked">独立时间轴</span><span class="caution" v-if="jobs.find(j=>j.kind==='media'&&j.camera===m.camera&&j.episode===detail!.id&&j.state==='failed')">缓存失败，详见导出页</span>
              </footer>
            </article>
          </div>
          <section class="panel playback">
            <div class="toolbar"><button class="primary" :disabled="replayCursor!==undefined" @click="playing=!playing">{{playing?'暂停':'播放'}}</button><strong>{{position.toFixed(2)}} / {{duration.toFixed(2)}} s</strong><input class="timeline" type="range" min="0" :max="duration" step=".01" :value="position" @input="seek(Number(($event.target as HTMLInputElement).value))" aria-label="共享播放时间" :disabled="replayCursor!==undefined"><select v-model.number="speed" aria-label="播放倍速"><option :value=".5">0.5×</option><option :value="1">1×</option><option :value="2">2×</option></select></div>
            <div class="toolbar compact"><select v-model="selectedGroup" aria-label="曲线来源"><option v-for="[key,text] of topicChoices" :key="key" :value="key">{{text}}</option></select><select v-model="selectedField" aria-label="信号"><option v-for="f in fields" :key="f">{{f}}</option></select><select v-model.number="windowLen" aria-label="可见时间窗"><option :value="3">3 秒窗口</option><option :value="12">12 秒窗口</option><option :value="60">60 秒窗口</option></select><span class="push muted" v-if="chartBusy">读取曲线中…</span>
              <span class="legend" v-for="line in lines" :key="line.name"><i :style="{background:line.color}"></i>{{line.name}}</span>
            </div>
            <Plot :series="lines" :start="windowStart" :end="windowEnd" :cursor="position" :gaps="gaps" @seek="seek"/>
          </section>
          <RobotPlaybackLab :lab="replayLab" :episode="detail.id" :key="detail.id" @feedback="followReplay"/>
          <ReplayPreview v-if="offlineReplayPreview" :key="detail.id" :episode="detail.id"/>
          <details class="panel info technical"><summary>话题完整性与时间诊断</summary><p>缺失 {{detail.missing.length}} 路 · 时钟跳变 {{detail.jump_count??'—'}} · 重连 {{detail.reconnects??'—'}}</p><p v-if="detail.missing.length">{{detail.missing.join('、')}}</p>
          <div class="scroll"><table><thead><tr><th>话题</th><th>消息</th><th>实测频率</th><th>间断</th><th>时间轴</th></tr></thead><tbody><tr v-for="(topic,key) in detail.topics" :key="key"><td>{{key}}</td><td>{{topic.count}}</td><td>{{topic.hz??'—'}} Hz</td><td>{{topic.gap_count??'—'}}</td><td>{{!topic.indexed?'仅清单':topic.aligned?'共同接收时间':'独立'}}</td></tr></tbody></table></div></details>
        </template>
      </template>
      <template v-else-if="page.id==='tools'">
        <div class="action-grid">
          <section class="panel info"><h2>遥操准备</h2>
            <dl><dt>当前工作模式</dt><dd>{{formatWork(cc?.workMode)}}</dd>
              <dt>运控</dt><dd>{{signalLabel(cc?.isMcRunning,'运行中','未运行')}}</dd>
              <dt>EtherCAT</dt><dd>{{signalLabel(ecat,'全站 OP','未全到 OP')}}</dd></dl>
            <div class="tool-actions">
             <button v-for="id in ['teleop_enter','teleop_exit','lifter_ready']" :key="id" :class="id==='teleop_enter'?'primary':'ghost'" :disabled="tools?.active||!tools?.control_network" @click="openConfirmation(id)">{{tools?.actions[id]??{teleop_enter:'一键进入遥操（升降就位）',teleop_exit:'退出遥操',lifter_ready:'升降架就位'}[id]}}</button>
            </div>
          </section>
          <section class="panel info"><h2>XRoboToolkit / Pico</h2>
            <dl><dt>USB</dt><dd>{{signalLabel(peek?.usb)}}</dd>
              <dt>USB 通道</dt><dd>{{signalLabel(peek?.reverse,'已建立','未建立')}}</dd>
              <dt>App 前台</dt><dd>{{signalLabel(peek?.foreground,'在前台','不在前台')}}</dd>
              <dt>PC 服务</dt><dd>{{peek?.connection??'待确认'}}</dd></dl>
            <div class="tool-actions"><button class="ghost" :disabled="tools?.active||!tools?.control_network" @click="openConfirmation('usb_rebuild')">重建 USB 通道</button><button class="ghost" :disabled="tools?.active||!tools?.control_network" @click="openConfirmation('pico_launch')">启动 XRoboToolkit App</button></div>
            <p class="muted hint">开始前长按 Home 重置视角。</p>
          </section>
        </div>
        <p class="banner" v-if="recentAction" role="status">{{recentAction}}</p>
        <p class="banner" v-if="tools && !tools.control_network">操作入口请通过 Tailscale 或本机访问。</p>
        <section class="panel info"><h2>UDoke 容器</h2><p class="muted hint">仅查看。运行中重建 CC 曾导致 EtherCAT 掉站，页面不提供重启或重建。</p>
          <details v-for="board in ['motion','vision'] as const" :key="board" class="board" :open="board==='motion'">
            <summary>{{board==='motion'?'运控板':'视觉板'}} · {{tools?.inputs[board]?.fresh?tools.inputs[board].data?.rows.length+' 个容器':'状态待确认'}}</summary>
            <div class="scroll" v-if="tools?.inputs[board]?.fresh"><table><thead><tr><th>名称</th><th>状态</th><th>镜像版本</th><th>启动时间</th><th>重启次数</th></tr></thead>
            <tbody><tr v-for="row in tools.inputs[board].data?.rows??[]" :key="row.name" :class="{abnormal:row.state!=='running'&&(row.state!=='exited'||row.name!=='walker-motion.debug-1')}"><td :title="row.name">{{row.name}}</td><td>{{containerLabel(row.state)}}</td><td :title="row.image">{{row.image.split('/').at(-1)}}</td><td>{{Number.isFinite(Date.parse(row.started))&&Date.parse(row.started)>0?date(Date.parse(row.started)*1e6):'—'}}</td><td>{{row.restarts}}</td></tr></tbody>
            </table></div>
          </details>
        </section>
        <section class="panel info"><h2>操作记录</h2><div class="scroll" v-if="tools?.records.length"><table><thead><tr><th>时间</th><th>操作</th><th>状态</th><th>说明</th></tr></thead><tbody><tr v-for="row in tools.records" :key="row.id+row.state"><td>{{shortTime(row.stamp)}}</td><td>{{row.label}}</td><td>{{jobLabel(row.state)}}</td><td>{{row.text}}</td></tr></tbody></table></div><p v-else class="muted">暂无操作</p></section>
        <details class="panel info technical"><summary>技术详情</summary><pre>{{JSON.stringify({cc,tools},null,2)}}</pre></details>
        <dialog ref="dialog" @cancel.prevent="closeConfirmation">
          <form @submit.prevent="confirmControl">
            <h2>确认操作</h2><p>{{tools?.actions[pendingAction]}}</p>
            <label class="check"><input v-model="clearConfirmed" type="checkbox">周围已清空</label>
            <label class="check"><input v-model="estopConfirmed" type="checkbox">有人守急停</label>
            <label class="access-key">操作密钥<input v-model="operatorKey" type="password" autocomplete="off" placeholder="输入操作密钥"></label>
            <div class="tool-actions"><button type="button" @click="closeConfirmation">取消</button><button type="submit" class="primary" :disabled="!clearConfirmed||!estopConfirmed||!operatorKey.trim()||sending">确认执行</button></div>
          </form>
        </dialog>
      </template>
      <template v-else>
        <section class="panel info export-select"><h2>新建导出</h2><label>录制 <select v-model="exportSelection"><option value="">选择一段录制</option><option v-for="e in episodes" :key="e.id" :value="e.id">{{date(e.start_ns)}} · {{e.id}}</option></select></label>
          <p v-if="selectedExport?.blockers.length" class="caution">{{selectedExport.blockers.join('、')}}</p>
          <p v-else>LeRobot v3 · 10 Hz · 输出保存到看板目录<span v-if="selectedExport?.existing_export"> · recorder 导出：{{jobLabel(selectedExport.existing_export)}}</span></p>
          <button class="primary" :disabled="busy||!selectedExport||!!selectedExport.blockers.length" @click="action('export')">提交离线导出</button>
        </section>
        <section class="panel info"><h2>作业记录</h2><div class="scroll"><table><thead><tr><th>提交时间</th><th>录制 / 作业</th><th>状态</th><th>结果</th></tr></thead><tbody><tr v-for="j in jobs" :key="j.id"><td>{{date(j.created*1e9)}}</td><td>{{j.episode}}<small>{{j.kind==='export'?'LeRobot 导出':'相机缓存 · '+cameraNames[j.camera??'']}}</small></td><td>{{jobLabel(j.state)}}</td><td :title="j.error||undefined">{{j.error|| (j.frames!=null?j.frames+' 帧':'—')}} <a :href="j.report_url" v-if="j.report_url">质量报告</a><small v-if="j.output" class="output" :title="j.output">{{j.output}}</small></td></tr></tbody></table></div><p v-if="!jobs.length" class="empty">暂无看板作业</p></section>
      </template>
    </main>
  </div>
</template>
