<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
type Point = [number, number|null]
const props=defineProps<{series:{name:string;color:string;points:Point[]}[]; start:number; end:number; cursor:number; gaps:number[][]}>()
const emit=defineEmits<{seek:[number]}>()
const canvas=ref<HTMLCanvasElement>()
let observer:ResizeObserver|undefined
function draw() {
  const el=canvas.value
  if (!el) return
  const {width:w,height:h}=el.getBoundingClientRect()
  if (!w || !h) return
  const dpi=window.devicePixelRatio||1
  el.width=w*dpi; el.height=h*dpi
  const c=el.getContext('2d')
  if (!c) return
  c.scale(dpi,dpi)
  const m={l:56,r:20,t:22,b:33},sw=w-m.l-m.r,sh=h-m.t-m.b
  let lo=Infinity,hi=-Infinity
  for (const line of props.series) for (const [_,y] of line.points) if(y!==null){lo=Math.min(lo,y);hi=Math.max(hi,y)}
  const has=Number.isFinite(lo)
  if (!has){lo=-1;hi=1}
  const padding=Math.max((hi-lo)*.12,.02); lo-=padding;hi+=padding
  const dx=(t:number)=>m.l+(t-props.start)/Math.max(.001,props.end-props.start)*sw
  const dy=(v:number)=>m.t+(hi-v)/(hi-lo)*sh
  c.font='11px ui-monospace, monospace'; c.fillStyle='#91a1ae'; c.strokeStyle='#2c3943'; c.lineWidth=1
  for(let i=0;i<=4;i++) {
    const y=m.t+sh*i/4
    c.beginPath(); c.moveTo(m.l,y); c.lineTo(w-m.r,y); c.stroke()
    c.fillText((hi-(hi-lo)*i/4).toFixed(2),8,y+4)
  }
  for(let i=0;i<=5;i++) c.fillText((props.start+(props.end-props.start)*i/5).toFixed(1)+'s',m.l+sw*i/5-10,h-11)
  c.save();c.beginPath();c.rect(m.l,m.t,sw,sh);c.clip()
  c.fillStyle='#f2a75a1c'
  for(const [a,b] of props.gaps)c.fillRect(dx(a),m.t,dx(b)-dx(a),sh)
  for(const line of props.series) {
    let fresh=true
    c.beginPath();c.strokeStyle=line.color;c.lineWidth=1.6
    for(const [t,y] of line.points){
      if(y===null){fresh=true;continue}
      if(fresh){c.moveTo(dx(t),dy(y));fresh=false}else c.lineTo(dx(t),dy(y))
    }
    c.stroke()
  }
  c.strokeStyle='#f7f1df88';c.beginPath();c.moveTo(dx(props.cursor),m.t);c.lineTo(dx(props.cursor),h-m.b);c.stroke()
  c.restore()
  if(!has){c.fillStyle='#9babb7';c.fillText('当前时间窗无可用采样',m.l+12,m.t+23)}
}
function seek(event:MouseEvent){
  const hit=canvas.value?.getBoundingClientRect()
  if(hit)emit('seek',props.start+Math.min(1,Math.max(0,(event.clientX-hit.left-56)/Math.max(1,hit.width-76)))*(props.end-props.start))
}
watch(()=>[props.series,props.start,props.end,props.cursor,props.gaps],draw)
onMounted(()=>{observer=new ResizeObserver(draw);if(canvas.value)observer.observe(canvas.value);draw()})
onUnmounted(()=>observer?.disconnect())
</script>
<template><canvas ref="canvas" role="img" aria-label="指令与反馈时间序列" class="plot" @click="seek"/></template>
