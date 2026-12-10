<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import Plot from './Plot.vue'

type Point=[number,number]
type State={phase:string;armed?:boolean;simulated?:boolean;approaching?:boolean;speed?:number;
 checks?:{work_mode?:string;mc?:boolean;op?:{all_op?:boolean;observed?:number;in_op?:number}};
 controller?:{manipulation?:string;sdk?:string;vla_sdk?:string;sample_ns?:number};goal?:string;cursor_s?:number;command?:number[];measured?:number[];names?:string[];reason?:string;vendor_terminal?:string;end_error_rad?:Record<string,number>;result_pending?:boolean;clock_unavailable?:boolean}
const props=defineProps<{episode:string;lab?:boolean}>()
const emit=defineEmits<{feedback:[number|undefined]}>()
const status=ref<State>(), error=ref(''), key=ref('')
const dialog=ref<HTMLDialogElement>()
const stopDialog=ref<HTMLDialogElement>()
const cleared=ref(false), estop=ref(false), idle=ref(false)
const busy=ref(false), joint=ref(0)
const samples=ref<{t:number;q:number[];y:number[]}[]>([])
const url=computed(()=>'/api/'+(props.lab?'replay-lab':'robot-replay')+'/'+props.episode)
const active=computed(()=>['prechecking','running','cancelling','checking_hold'].includes(status.value?.phase??''))
const labels:Record<string,string>={prechecking:'正在预检',prepared:'待开始',running:'回放中',cancelling:'正在取消',checking_hold:'采集结束后反馈',stopped:'厂商已停止',completed:'厂商已完成',unresolved:'结果待核对'}
const endError=computed(()=>{
  const entries=Object.entries(status.value?.end_error_rad??{}).sort((a,b)=>b[1]-a[1])
  return entries[0]
})
const canStop=computed(()=>['prechecking','running'].includes(status.value?.phase??''))
const lines=computed(()=>[
  {name:'指令',color:'#f4be78',points:samples.value.map(s=>[s.t,s.q[joint.value]] as Point)},
  {name:'实测',color:'#83c9b2',points:samples.value.map(s=>[s.t,s.y[joint.value]] as Point)},
])
function update(next:State){
  const previous=status.value
  status.value=next
  if(next.goal&&previous?.goal!==next.goal)samples.value=[]
  emit('feedback',active.value?next.cursor_s:undefined)
  if(next.cursor_s!==undefined&&next.command&&next.measured&&active.value){
    samples.value=[...samples.value,{t:next.cursor_s,q:next.command,y:next.measured}].slice(-250)
  }
}
async function read(){
  try{
    const response=await fetch(url.value,{signal:AbortSignal.timeout(180)})
    if(response.ok)update(await response.json())
  }catch{}
}
async function invoke(action:'start'|'stop'){
  if(busy.value||!key.value)return
  busy.value=true
  error.value=''
  try{
    const response=await fetch(url.value+'/'+action,{method:'POST',
      headers:{'Content-Type':'application/json','X-CRUZR-Operator-Key':key.value},
      ...(action==='start'?{body:JSON.stringify({cleared:cleared.value,estop:estop.value,idle:idle.value})}:{}),
      signal:AbortSignal.timeout(3000)})
    const content=await response.json()
    if(!response.ok)throw new Error(typeof content.detail==='string'?content.detail:'请求未受理')
    if(action==='start')update(content)
    dialog.value?.close()
    stopDialog.value?.close()
  }catch(e){error.value=String(e)}
  finally{busy.value=false}
}
function confirm(){
  cleared.value=false
  estop.value=false
  idle.value=false
  dialog.value?.showModal()
}
let polling:number
onMounted(()=>{void read();polling=window.setInterval(read,200)})
onUnmounted(()=>{clearInterval(polling);emit('feedback',undefined)})
</script>
<template>
  <section class="panel info replay-preview">
    <h2>机器人同步回放{{lab?' · 隔离模拟':''}}</h2>
    <p>{{status?.approaching?'起步过渡中':(labels[status?.phase??'']??'未选中已核片段')}} · {{(status?.speed??.5).toFixed(1)}}×<template v-if="status?.reason"> · {{status.reason==='operator'?'操作员停止':'结果待核对'}}</template></p>
    <p>保护以原厂 URDF 为准（用户 2026-12-06 决定）。轨迹检查使用 URDF 写明的位置和速度限位，厂商运行时保护照常生效。</p>
    <p v-if="status?.clock_unavailable">厂商起播时钟未确认，图表时间仅供参考。</p>
    <p v-if="status?.result_pending" role="status">仍在等待厂商终态，请核对现场状态。</p>
    <p v-if="endError">终点最大误差 {{endError[1].toFixed(5)}} rad · {{endError[0]}}（仅记录）</p>
    <p v-if="!lab&&status&&!status.armed&&!active">等待现场「开始」授权</p>
    <dl v-if="status?.checks">
      <dt>厂商工作模式</dt><dd>{{({auto_task:'自动任务',teleop:'厂商遥操',joystick:'手柄',develop:'开发者',standby:'待机'} as Record<string,string>)[status.checks.work_mode??'']??'待确认'}}</dd>
      <dt>运控 / EtherCAT</dt><dd>{{status.checks.mc?'运行中':'待确认'}} · {{status.checks.op?.all_op===true?'全站 OP ('+status.checks.op.in_op+'/'+status.checks.op.observed+')':status.checks.op?.all_op===false?'未全 OP':'待确认'}}</dd>
      <dt>控制器归属</dt><dd>{{status.controller?.manipulation==='running'&&status.controller.sdk!=='running'&&status.controller.vla_sdk!=='running'?'manipulation_controller（最近一次核对）':'待确认'}}</dd>
    </dl>
    <button type="button" class="primary" :disabled="!status||active||status.phase==='unresolved'||(!lab&&!status.armed)" @click="confirm">开始机器人同步回放</button>
    <button type="button" :disabled="!canStop||busy" @click="key?invoke('stop'):stopDialog?.showModal()">停止</button>
    <p v-if="error" role="alert">{{error}}</p>
    <template v-if="samples.length">
      <label>关节 <select v-model.number="joint"><option v-for="(name,i) in status?.names" :key="name" :value="i">{{name}}</option></select></label>
      <span v-for="line in lines" :key="line.name" class="legend"><i :style="{background:line.color}"></i>{{line.name}}</span>
      <Plot :series="lines" :start="samples[0].t" :end="Math.max(samples[0].t+.2,samples.at(-1)!.t)" :cursor="status?.cursor_s??0" :gaps="[]"/>
    </template>
    <dialog ref="dialog">
      <form @submit.prevent="invoke('start')">
        <h2>确认同步回放</h2>
        <label class="check"><input v-model="cleared" type="checkbox">周围已清空</label>
        <label class="check"><input v-model="estop" type="checkbox">有人守急停</label>
        <label class="check"><input v-model="idle" type="checkbox">无人遥操或录制</label>
        <label class="access-key">操作密钥<input v-model="key" type="password" autocomplete="off"></label>
        <div class="tool-actions">
          <button type="button" @click="dialog?.close()">取消</button>
          <button type="submit" class="primary" :disabled="!(cleared&&estop&&idle&&key)||busy">确认开始</button>
        </div>
      </form>
    </dialog>
    <dialog ref="stopDialog">
      <form @submit.prevent="invoke('stop')">
        <h2>停止同步回放</h2>
        <label class="access-key">操作密钥<input v-model="key" type="password" autocomplete="off"></label>
        <div class="tool-actions">
          <button type="button" @click="stopDialog?.close()">取消</button>
          <button type="submit" :disabled="!key||busy">停止</button>
        </div>
      </form>
    </dialog>
  </section>
</template>
