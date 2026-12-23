<script setup lang="ts">
import { ref, watch, watchEffect, onMounted, onUnmounted } from 'vue'
import { mode, playing } from '../motion'

const props = defineProps<{ src:string; weather?:string }>()
const canvas = ref<HTMLCanvasElement>()
const visible = ref(true)
const photo = ref('')
const dimensions=ref({naturalWidth:1,naturalHeight:1})
let observer: IntersectionObserver | undefined
watch(() => props.src, (src, _, cleanup) => {
  let active = true
  cleanup(() => { active = false })
  const img = new Image()
  img.src = src
  img.decode().then(() => { if (active) {
    dimensions.value={naturalWidth:img.naturalWidth,naturalHeight:img.naturalHeight}
    photo.value = src
  } })
    .catch(() => { if (active && !photo.value) photo.value = '/scenery/clouds.webp' })
}, {immediate:true})
onMounted(() => {
  observer = new IntersectionObserver(([entry]) => { visible.value = !!entry?.isIntersecting })
  observer.observe(canvas.value!)
})
onUnmounted(() => observer?.disconnect())

// Normalized water rectangles in the source photograph, before object-fit cropping.
const pools: Record<string,number[][]> = {
  lake:[[0,.57,.43,.99],[.43,.64,.62,.88]],
  island:[[0,.4,.34,.98],[.35,.7,.65,.96]],
  moon:[[0,.44,.5,.99]],
  'erhai-night':[[0,.59,.74,.99],[.74,.69,.98,.98]],
  '532900':[[0,.59,.44,.99]],
  'fuzhou-night':[[0,.63,.43,.99],[.44,.70,.60,.92]],
}
watchEffect(cleanup => {
  const el = canvas.value
  const ctx = el?.getContext('2d')
  if (!el || !ctx || !visible.value || !playing.value || !photo.value) return
  const name = photo.value.split('/').pop()!.split('.')[0]!
  const water = pools[name] || []
  const dark = /night|moon/.test(name)
  const weather = props.weather || ''
  const immersive = mode.value === '沉浸'
  const compact = matchMedia('(max-width: 640px)').matches || navigator.hardwareConcurrency <= 4
  const density = immersive ? 2 : compact ? .6 : 1
  const img = dimensions.value
  const resize = new ResizeObserver(() => {
    const width=el.clientWidth,height=el.clientHeight
    const scale=Math.min(1,(compact?800:1440)/Math.max(width,height,1))
    el.width=Math.round(width*scale)
    el.height=Math.round(height*scale)
  })
  resize.observe(el)
  let raf=0, last=0
  const frame = (now:number) => {
    raf = requestAnimationFrame(frame)
    if (now-last < (immersive?25:compact?60:48) || !img.naturalWidth) return
    last=now
    const t=now/1000, w=el.width,h=el.height
    const scale=Math.max(w/img.naturalWidth,h/img.naturalHeight)
    const W=scale*img.naturalWidth,H=scale*img.naturalHeight
    ctx.clearRect(0,0,w,h)
    ctx.fillStyle='#fff9d8'
    for (const rect of water) {
      const [x=0,y=0,r=0,b=0]=rect
      for(let i=1;i<165*density;i++) {
        const phase=t*(1+i%4*.3)+i*37
        const glow=Math.max(0,Math.sin(phase))**4
        if(glow<.05)continue
        const u=x+(r-x)*((i*.618034)%1)
        const v=y+(b-y)*((i*.31983)%1)
        ctx.globalAlpha=glow*.76
        ctx.fillRect((w-W)/2+u*W+Math.sin(phase*.6)*4,(h-H)/2+v*H,glow*(3+i%15),1.4)
      }
    }
    if (/雨|雪/.test(weather)){
      const rain=weather.includes('雨')
      ctx.globalAlpha=.46
      for(let i=1;i<130*density;i++){
        const x=w*((i*.361+t*.015)%1),y=h*((i*.627+t*(rain ? .6:.08))%1)
        ctx.fillRect(x,y,rain?1:3,rain?14:3)
      }
    } else if (dark) {
      for(let i=0;i<60*density;i++){
        ctx.globalAlpha=.45+.4*Math.sin(t+i)
        ctx.fillRect(w*(i*.724%1),h*.16*(i*.471%1),1.5,1.5)
      }
    } else {
      ctx.strokeStyle='#fffffff0'
      ctx.globalAlpha=.85
      ctx.lineWidth=1.7
      for(let i=0;i<4;i++){
        const x=(w+240)*(t/26%1)-80-i*29,y=h*.18+Math.sin(t*.4)*16+i%2*12
        const wing=Math.sin(t*4+i)*6
        ctx.beginPath()
        ctx.moveTo(x-10,y-wing)
        ctx.quadraticCurveTo(x-4,y-3,x,y+2)
        ctx.quadraticCurveTo(x+5,y-3,x+10,y-wing)
        ctx.stroke()
      }
    }
  }
  raf=requestAnimationFrame(frame)
  cleanup(()=>{cancelAnimationFrame(raf);resize.disconnect();ctx.clearRect(0,0,el.width,el.height)})
})
</script>
<template>
  <div class="landscape" aria-hidden="true" :class="{misty:/雾|云|阴/.test(weather||''),off:!visible}">
    <Transition name="dissolve"><img v-if="photo" :key="photo" :src="photo" alt=""></Transition>
    <canvas ref="canvas"></canvas>
    <div class="haze"></div>
  </div>
</template>
<style scoped>
.landscape,.landscape img,canvas,.haze {position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.landscape {overflow:hidden;background:linear-gradient(154deg,#0c3659,#126581 64%,#49acb0)}
.landscape canvas{mask-image:linear-gradient(transparent,#000 4%,#000 95%,transparent)}
.landscape img {object-fit:cover}
.dissolve-enter-active,.dissolve-leave-active {transition:opacity 1s}
.dissolve-enter-from,.dissolve-leave-to {opacity:0}
.haze {width:155%;background:radial-gradient(ellipse 29% 8% at 32% 32%,#f3ffff52,transparent),radial-gradient(ellipse 22% 6% at 64% 25%,#fff5ce45,transparent);animation:haze 15s ease-in-out infinite alternate}
.misty .haze {background-color:#e0efff35;filter:blur(8px)}
.off .haze {animation-play-state:paused}
@keyframes haze {from{transform:translateX(-32%)}to{transform:translateX(0)}}
</style>
