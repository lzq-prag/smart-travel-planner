<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { destinations, night } from '../journey'
import { mode } from '../motion'
import LivingScene from './LivingScene.vue'

const props = defineProps<{ cityCode?:string; weather?:string; journey?:boolean }>()
const progress = ref(0)
const backdrop=ref<HTMLElement>()
let frame=0
function sync() {
  if(frame)return
  frame=requestAnimationFrame(()=>{
    frame=0
    const value=Math.min(1,Math.max(0,scrollY/Math.max(document.documentElement.scrollHeight-innerHeight,1)))
    progress.value=value
    backdrop.value?.style.setProperty('--zoom',String(1+value*.065))
  })
}
let observer: ResizeObserver | undefined
onMounted(()=>{
  if(!props.journey)return
  observer=new ResizeObserver(sync)
  observer.observe(document.body)
  window.addEventListener('scroll',sync,{passive:true})
})
onUnmounted(()=>{observer?.disconnect();window.removeEventListener('scroll',sync);cancelAnimationFrame(frame)})
const phase=computed(()=>{
  if(mode.value==='节能')return 0
  if(progress.value>.78)return 2
  return progress.value>.39 ? 1 : 0
})
const image=computed(()=>{
  const city=props.cityCode
  if(city==='350100')return night.value||phase.value===2?'fuzhou-night':phase.value===1?'slides/350100/lane':city
  if(city==='532900')return night.value?'erhai-night':phase.value===2?'erhai-night':phase.value===1?'dali-sunset':'lake'
  if(city==='460200')return night.value||phase.value===2?'moon':phase.value===1?'coast':city
  if(city==='350200') return night.value||phase.value===2?'moon':phase.value===1?city:'island'
  if(night.value&&!city)return 'moon'
  return destinations.some(c=>c.code===city)?city:'clouds'
})
</script>
<template>
  <div ref="backdrop" class="panorama no-print" :data-city="cityCode" aria-hidden="true">
    <LivingScene :src="'/scenery/'+image+'.webp'" :weather="weather" class="journey-scene" />
  </div>
</template>
<style scoped>
:global(main:has(.panorama)){isolation:isolate}
[data-motion]:not([data-motion="节能"]) .journey-scene{transform:scale(var(--zoom,1))}
.panorama {position:fixed;inset:0;z-index:-1;overflow:hidden;pointer-events:none;background:#124566}
[data-theme=night] .panorama::after{background:linear-gradient(115deg,#031a37b0,#052a4950)}
.panorama::after {content:'';position:absolute;inset:0;background:linear-gradient(105deg,#02294ccc,transparent 77%),linear-gradient(transparent 42%,#0c45623d)}
@media(max-width:720px){.panorama::after{background:linear-gradient(#01274ab3,transparent 78%)}}
.panorama[data-city="510100"]::before,.panorama[data-city="110000"]::before,.panorama[data-city="350100"]::before{content:'';position:absolute;inset:-12%;z-index:1;pointer-events:none;opacity:.5;background:radial-gradient(ellipse at 80% 10%,#ffe5a744,transparent 40%),radial-gradient(ellipse at 35% 60%,#bfffee22,transparent 35%);animation:city-lights 16s ease-in-out alternate infinite}.panorama[data-city="510100"]::before{background:repeating-linear-gradient(75deg,transparent 0 14%,#102b1917 15% 16%,transparent 18% 32%)}.panorama[data-city="350100"]::before{background:radial-gradient(ellipse at 95% 28%,#ffb35044,transparent 30%),radial-gradient(ellipse at 10% 85%,#d6fffa30,transparent 40%)}@keyframes city-lights{from{transform:translateX(-3%);opacity:.25}to{transform:translateX(3%);opacity:.65}}
</style>
