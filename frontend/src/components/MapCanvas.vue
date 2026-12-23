<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { CarFront, Footprints } from '@lucide/vue'
import { playing as motionEnabled } from '../motion'
import { night, reduced } from '../journey'

type Point = { id: string; title: string; lng: number; lat: number; color: string }
type XY = [number, number]
type MapInstance = {
  setFitView(items?: Overlay[], immediately?: boolean, padding?: number[]): void
  setZoomAndCenter(zoom: number, position: XY, immediately: boolean, duration: number): void
  destroy(): void
}
type Overlay = { setMap(map: MapInstance | null): void }
type Sdk = {
  Map: new (element: HTMLElement, options: object) => MapInstance
  Marker: new (options: object) => Overlay & { setPosition(position:XY):void; on(event: string, handler: () => void): void }
  Polyline: new (options: object) => Overlay & { setPath(points: XY[]): void }
}
const props = defineProps<{ transport?:string; points: Point[]; legs?: {from_activity_id: string; to_activity_id: string}[]; selected: string | null; play?: number }>()
const emit = defineEmits<{ pick: [id: string] }>()
const key = (import.meta.env.VITE_AMAP_JS_KEY as string | undefined)?.trim()
const security = (import.meta.env.VITE_AMAP_JS_SECURITY as string | undefined)?.trim()
const el = ref<HTMLDivElement>()
const sized = ref(false)
watch(el, (target, _, cleanup) => {
  if (!target) return
  const resize = new ResizeObserver(() => { sized.value = !!target.clientWidth })
  resize.observe(target)
  cleanup(() => resize.disconnect())
})
const state = ref<'loading'|'offline'|'ready'>('loading')
const playing = ref(false)
const head = ref(0)
const cursor = computed(()=>{
  const n=head.value*segments.value.length,i=Math.floor(n), leg=segments.value[i]
  if(!leg)return
  const a=projected.value[leg.a]!,b=projected.value[leg.b]!
  return {left:a.x+(b.x-a.x)*(n-i)+'%',top:a.y+(b.y-a.y)*(n-i)+'%'}
})
const segments = computed(() => {
  const byId = new Map(props.points.map((p,i) => [p.id,i]))
  return (props.legs ?? []).flatMap(leg => {
    const a = byId.get(leg.from_activity_id), b = byId.get(leg.to_activity_id)
    return a == null || b == null ? [] : [{ a, b }]
  })
})
const projected = computed(() => {
  const xs = props.points.map(p => p.lng), ys = props.points.map(p => p.lat)
  const x = (Math.max(...xs)+Math.min(...xs))/2, y = (Math.max(...ys)+Math.min(...ys))/2
  const aspect = Math.cos(y * Math.PI / 180)
  const scale = 74 / Math.max(.0001,(Math.max(...xs)-Math.min(...xs))*aspect,Math.max(...ys)-Math.min(...ys))
  return props.points.map(p => ({...p, x:50+(p.lng-x)*aspect*scale, y:50+(y-p.lat)*scale}))
})
let focus: ((id: string | null) => void) | undefined
let draw: ((fraction: number) => void) | undefined
let frame = 0
function stop() {
  cancelAnimationFrame(frame)
  playing.value = false
  draw?.(1)
}
watch(motionEnabled,enabled=>{if(!enabled)stop()})
watch(() => props.selected, id => focus?.(id))
watch(() => props.play, () => {
  stop()
  if (reduced() || !segments.value.length || document.hidden) return
  head.value=0
  playing.value = true
  const start = performance.now()
  function step(now: number) {
    const progress = Math.min(1,Math.max(0,now-start)/(segments.value.length*800))
    head.value=progress
    draw?.(progress)
    if (progress < 1) frame = requestAnimationFrame(step)
    else playing.value = false
  }
  frame = requestAnimationFrame(step)
})
watch([el, () => props.points, segments, night, sized], async ([target, points, paths, dark, visible], _, cleanup) => {
  state.value = 'offline'
  if (!target || !visible || !points.length) return
  let disposed = false, map: MapInstance | undefined, timer = 0
  document.addEventListener('visibilitychange',stop)
  cleanup(() => {
    disposed = true
    document.removeEventListener('visibilitychange',stop)
    window.clearTimeout(timer)
    draw = focus = undefined
    stop()
    map?.destroy()
  })
  if (!key) return
  state.value = 'loading'
  try {
    const { default: loader } = await import('@amap/amap-jsapi-loader')
    if (disposed) return
    if (security) {
      Object.assign(window,{ _AMapSecurityConfig: {securityJsCode:security} })
    }
    const sdk = await Promise.race([
      loader.load({ key, version:'2.0', plugins:['AMap.Polyline','AMap.InfoWindow'] }) as Promise<Sdk>,
      new Promise<never>((_, reject) => { timer = window.setTimeout(reject,9000) }),
    ])
    window.clearTimeout(timer)
    if (disposed) return
    const coords: XY[] = points.map(p => [p.lng,p.lat])
    const instance = new sdk.Map(target, {zoom:13, center:coords[0],mapStyle:dark?'amap://styles/darkblue':'amap://styles/normal'})
    map = instance
    const pins = points.map((point,i) => {
      const node = document.createElement('div')
      node.className = 'geo-pin'
      node.style.animationDelay=Math.min(i*85,720)+'ms'
      node.textContent = String(i+1)
      node.style.background = point.color
      const marker = new sdk.Marker({position:coords[i],content:node,anchor:'center'})
      marker.setMap(instance)
      marker.on('click', () => { if (!disposed) emit('pick',point.id) })
      return node
    })
    const lines = paths.map(({a,b}) => {
      const line = new sdk.Polyline({path:[coords[a],coords[b]],strokeColor:dark?'#34fce3':'#087ef5',strokeWeight:5,strokeOpacity:.85})
      line.setMap(instance)
      return line
    })
    const moving=document.createElement('span')
    moving.className='vehicle'
    moving.setAttribute('aria-hidden','true')
    moving.hidden=true
    const rider=new sdk.Marker({position:coords[0],content:moving,anchor:'center',zIndex:180,clickable:false})
    if(paths.length)rider.setMap(instance)
    draw = portion => paths.forEach(({a,b},i) => {
      const t = Math.max(0,Math.min(1,portion*paths.length-i))
      const [x,y] = coords[a]!, [xx,yy] = coords[b]!
      moving.hidden=portion>=1
      if(Math.floor(portion*paths.length)===i){
        moving.textContent=props.transport==='walking'?'🚶':'🚙'
        rider.setPosition([x+(xx-x)*t,y+(yy-y)*t])
      }
      lines[i]!.setPath([[x,y],[x+(xx-x)*t,y+(yy-y)*t]])
    })
    focus = id => {
      const i = points.findIndex(p => p.id === id)
      pins.forEach((pin,n) => pin.classList.toggle('picked',i === n))
      if (i>=0) instance.setZoomAndCenter(15,coords[i]!,reduced(),480)
      else if (points.length>1) instance.setFitView(undefined,reduced(),[50,50,50,50])
    }
    focus(props.selected)
    state.value = 'ready'
  } catch {
    if (!disposed) {
      focus = draw = undefined
      map?.destroy()
      map = undefined
      state.value = 'offline'
    }
  }
}, {flush:'post'})
</script>

<template>
  <div class="geo">
    <div ref="el" class="layer" :class="{visible:state==='ready'}"></div>
    <div v-if="state!=='ready'" class="layer chart" aria-label="地点相对位置示意图">
      <svg :key="play" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <line v-for="({a,b},i) in segments" :key="i" :x1="projected[a]!.x" :x2="projected[b]!.x" :y1="projected[a]!.y" :y2="projected[b]!.y"
          pathLength="1" :class="{playing}" :style="{animationDelay:i*.8+'s'}" />
      </svg>
      <span v-if="playing && cursor" class="cursor" :style="cursor" aria-hidden="true"><component :is="transport==='walking'?Footprints:CarFront" :size="19"/></span>
      <button v-for="(point,i) in projected" :key="point.id" class="geo-pin" :class="{picked:selected===point.id}"
        :style="{animationDelay:Math.min(i*85,720)+'ms',background:point.color,left:point.x+'%',top:point.y+'%'}" :aria-label="point.title" @click="emit('pick',point.id)">{{ i+1 }}</button>
      <small>{{ state==='loading'?'正在载入地图…':'底图暂不可用 · 位置示意' }}</small>
    </div>
  </div>
</template>
<style scoped>
.geo {height:clamp(285px,44vh,470px);position:relative;overflow:hidden;border-radius:16px;isolation:isolate;background:var(--wash)}
.layer,.chart svg {position:absolute;inset:0;width:100%;height:100%}
.layer:not(.visible,.chart) {opacity:0;pointer-events:none}
.chart {background:radial-gradient(ellipse at 70% 25%,#00cece2b,transparent 65%),linear-gradient(90deg,#4785a415 1px,transparent 1px) 0 0/30px 30px,linear-gradient(#4785a415 1px,transparent 1px) 0 0/30px 30px,var(--color-primary-soft)}
.chart small {position:absolute;bottom:4px;right:8px;font-size:12px;color:var(--color-muted)}
.chart line {stroke:var(--color-primary);stroke-width:4px;vector-effect:non-scaling-stroke}
.chart .playing {stroke-dasharray:1;animation:draw .8s linear both}
@keyframes draw {from {stroke-dashoffset:1}to {stroke-dashoffset:0}}
.geo :deep(.geo-pin) {font:700 14px system-ui;line-height:1;color:white;display:grid;place-items:center;padding:0;border:3px solid white;min-width:32px;min-height:32px;width:32px;height:32px;border-radius:50%;box-shadow:0 2px 7px #00204348;transition:scale .24s}
.chart button {position:absolute;translate:-50% -50%}
.geo :deep(.geo-pin.picked) {scale:1.22;outline:5px solid #087ef55c;z-index:1}
.geo :deep(.vehicle){font-size:24px;pointer-events:none;filter:drop-shadow(0 1px 3px white)}
.cursor{display:grid;place-items:center;color:#072f50;position:absolute;translate:-50% -50%;background:#ffbd52;border:3px solid white;width:32px;height:32px;border-radius:50%;box-shadow:0 0 0 8px #ffac3a40;pointer-events:none;z-index:3}
.chart .cursor :deep(svg){position:static;width:19px;height:19px}
.geo :deep(.geo-pin){animation:rise-pin .36s ease-out backwards}
@keyframes rise-pin{from{opacity:0;translate:0 -16px}}
</style>
