<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { mode, playing } from '../motion'

const surface = ref<HTMLCanvasElement>()
const points: { x:number; y:number; t:number }[] = []
let frame = 0
let ctx: CanvasRenderingContext2D | null = null

function clear() {
  cancelAnimationFrame(frame)
  frame = 0
  points.length = 0
  ctx?.clearRect(0,0,innerWidth,innerHeight)
}

function resize() {
  clear()
  const canvas = surface.value
  if (!canvas || !playing.value) return
  const ratio = Math.min(devicePixelRatio, 1.5)
  canvas.width = innerWidth * ratio
  canvas.height = innerHeight * ratio
  ctx = canvas.getContext('2d')
  ctx?.scale(ratio,ratio)
}

function draw(now:number) {
  frame = 0
  if (!ctx) return
  ctx.clearRect(0,0,innerWidth,innerHeight)
  const vivid = mode.value === '沉浸'
  const life = vivid ? 420 : 280
  while (points.length && now - points[0]!.t > life) points.shift()
  if (points.length < 2) return
  ctx.lineCap = 'round'
  for (let i=1; i<points.length; i++) {
    const a = points[i-1]!, b = points[i]!
    const power = Math.min(1,1-(now-b.t)/life) * i/points.length
    ctx.beginPath()
    ctx.moveTo(a.x,a.y)
    ctx.lineTo(b.x,b.y)
    ctx.globalAlpha = power * .24
    ctx.lineWidth = 1 + power * (vivid ? 13 : 8)
    ctx.strokeStyle = '#138fff'
    ctx.stroke()
    ctx.globalAlpha = power
    ctx.lineWidth = .6 + power * 3
    ctx.strokeStyle = power > .58 ? '#49ffe3' : '#298dff'
    ctx.stroke()
    if (i % 4 === 0) {
      const x = b.x + Math.sin(b.t)*11, y = b.y - (1-power)*22
      const r = (vivid ? 5 : 3) * power
      ctx.fillStyle = '#5dfce3'
      ctx.fillRect(x-r,y-.7,2*r,1.4)
      ctx.fillRect(x-.7,y-r,1.4,2*r)
    }
  }
  ctx.globalAlpha = 1
  frame = requestAnimationFrame(draw)
}

function move(e:PointerEvent) {
  if (!playing.value || e.pointerType !== 'mouse') return
  const t = performance.now()
  const last = points[points.length-1]
  if (last && t-last.t > 90) points.length = 0
  points.push({x:e.clientX,y:e.clientY,t})
  if (points.length > 36) points.shift()
  if (!frame) frame = requestAnimationFrame(draw)
}

watch(playing,resize)
onMounted(() => {
  resize()
  window.addEventListener('resize',resize)
  window.addEventListener('pointermove',move,{passive:true})
  window.addEventListener('blur',clear)
  document.addEventListener('pointerleave',clear)
})
onUnmounted(() => {
  clear()
  window.removeEventListener('resize',resize)
  window.removeEventListener('pointermove',move)
  window.removeEventListener('blur',clear)
  document.removeEventListener('pointerleave',clear)
})
</script>

<template>
  <canvas ref="surface" class="comet" aria-hidden="true" />
</template>

<style scoped>
.comet {position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:9999}
@media print { .comet {display:none} }
</style>
