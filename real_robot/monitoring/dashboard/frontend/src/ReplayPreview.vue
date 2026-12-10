<script setup lang="ts">
import {computed,ref} from 'vue'
import Plot from './Plot.vue'

type Point=[number,number]
type Signal={original:Point[];preview:Point[];max_error_rad:number;urdf_position_limit_rad:[number,number];urdf_velocity_limit_rad_s:number|null}
type Preview={
  schema:string;episode:string;physical_accepted:false;source_duration_s:number
  interval_offset_s:number;duration_s:number;effective_speed:number;sample_hz:number
  requested_speed:number;limit_policy:string;acceleration_constrained:false;
  samples:number;blockers:string[];tracks:Record<string,Signal>
}
const limitPolicy='仅按 URDF 位置/速度限位，加速度未约束'
const props=defineProps<{episode:string}>()
const plan=ref<Preview>(),joint=ref(''),cursor=ref(0),error=ref('')
const names=computed(()=>Object.keys(plan.value?.tracks??{}))
const track=computed(()=>plan.value?.tracks[joint.value])
const lines=computed(()=>track.value?[
  {name:'录制已发指令',color:'#83c9b2',points:track.value.original},
  {name:'插值预览',color:'#f4be78',points:track.value.preview},
]:[])
const validPoints=(points:unknown):points is Point[]=>Array.isArray(points)&&points.length>=2&&points.length<=1200&&
  points.every(p=>Array.isArray(p)&&p.length===2&&p.every(x=>typeof x==='number'&&Number.isFinite(x)))
async function open(event:Event){
  const input=event.target as HTMLInputElement
  const file=input.files?.[0]
  if(!file)return
  plan.value=undefined
  error.value=''
  try {
    if(file.size>24_000_000)throw new Error('预览文件超出大小限制')
    const val=JSON.parse(await file.text()) as Preview
    if(val.schema!=='cruzr_sync_replay_dryrun_urdf_v2'||val.episode!==props.episode||val.physical_accepted!==false
       ||val.limit_policy!==limitPolicy||val.acceleration_constrained!==false
       ||!Number.isFinite(val.requested_speed)||!Number.isFinite(val.source_duration_s)||val.source_duration_s<=0||val.source_duration_s>90
       ||!Number.isFinite(val.duration_s)||!Number.isFinite(val.effective_speed)
       ||!Array.isArray(val.blockers)||val.blockers.some(x=>typeof x!=='string')
       ||!val.tracks||Object.keys(val.tracks).length!==20
       ||Object.values(val.tracks).some(t=>!t||!validPoints(t.original)||!validPoints(t.preview)||!Number.isFinite(t.max_error_rad)
         ||!Array.isArray(t.urdf_position_limit_rad)||t.urdf_position_limit_rad.length!==2
         ||!t.urdf_position_limit_rad.every(Number.isFinite)
         ||(t.urdf_velocity_limit_rad_s!==null&&!Number.isFinite(t.urdf_velocity_limit_rad_s)))){
      throw new Error('请选择当前录制对应的离线预览文件')
    }
    plan.value=val
    joint.value=Object.keys(val.tracks).find(n=>n==='R_shoulder_pitch_joint')??Object.keys(val.tracks)[0]
    cursor.value=0
  } catch(e){error.value=e instanceof Error?e.message:'预览文件读取失败'}
  finally{input.value=''}
}
</script>

<template>
  <section class="panel info replay-preview" aria-label="机器人同步回放离线预览">
    <h2>机器人同步回放 · 离线预览</h2>
    <label>选择本机生成的预览文件 <input type="file" accept=".json,application/json" @change="open"></label>
    <p v-if="error" class="banner warn" role="alert">{{error}}</p>
    <template v-if="plan">
      <p>{{plan.limit_policy}}</p>
      <dl>
        <dt>录制区间</dt><dd>{{plan.interval_offset_s.toFixed(2)}} 至 {{(plan.interval_offset_s+plan.source_duration_s).toFixed(2)}} 秒（指令公共时间）</dd>
        <dt>计划时长</dt><dd>{{plan.duration_s.toFixed(2)}} 秒 · {{plan.effective_speed.toFixed(3)}}×（请求 {{plan.requested_speed.toFixed(3)}}×）</dd>
        <dt>离线网格</dt><dd>{{plan.sample_hz}} Hz · {{plan.samples}} 帧</dd>
        <template v-if="track">
          <dt>URDF 位置限位</dt><dd>{{track.urdf_position_limit_rad[0]}} 至 {{track.urdf_position_limit_rad[1]}} rad</dd>
          <dt>URDF 速度限位</dt><dd>{{track.urdf_velocity_limit_rad_s===null?'未给':track.urdf_velocity_limit_rad_s+' rad/s'}}</dd>
        </template>
        <dt>所选关节最大偏差</dt><dd>{{track?.max_error_rad.toFixed(6)}} rad</dd>
      </dl>
      <div class="toolbar">
        <select v-model="joint" aria-label="预览关节"><option v-for="name in names" :key="name">{{name}}</option></select>
        <span v-for="line in lines" :key="line.name" class="legend"><i :style="{background:line.color}"></i>{{line.name}}</span>
        <span class="push">{{cursor.toFixed(2)}} 秒</span>
      </div>
      <Plot :series="lines" :start="0" :end="plan.source_duration_s" :cursor="cursor" :gaps="[]" @seek="cursor=$event"/>
      <p>当前预览未获实体执行资格</p>
      <ul><li v-for="reason in plan.blockers" :key="reason">{{reason}}</li></ul>
    </template>
  </section>
</template>
