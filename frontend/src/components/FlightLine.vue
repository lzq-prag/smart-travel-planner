<script setup lang="ts">
import { Plane, MapPin } from '@lucide/vue'
import { computed, onMounted, onUnmounted, ref } from 'vue'

const props = defineProps<{progress?:number}>()
const ready = ref(false)
let frame = 0
onMounted(() => {
  frame = requestAnimationFrame(() => { frame = requestAnimationFrame(() => { ready.value = true }) })
})
onUnmounted(() => cancelAnimationFrame(frame))
const position = computed(() => props.progress === undefined ? undefined : (ready.value ? props.progress : 0) * 100 + '%')
</script>
<template>
  <div class="flight" aria-hidden="true">
    <svg viewBox="0 0 420 145">
      <path d="M12 118 Q115 -25 217 60 T404 92" class="flight-path" stroke="currentColor" stroke-width="1.8" stroke-dasharray="7 7" fill="none"/>
      <circle cx="12" cy="118" r="5" fill="currentColor"/>
      <Plane class="plane" :class="{ 'stage-flight': progress !== undefined }" :style="position===undefined?undefined:{offsetDistance:position}" :size="34" fill="currentColor" />
      <MapPin class="pin" :x="390" :y="60" :size="28" />
    </svg>
  </div>
</template>
<style scoped>
.flight {color:white;filter:drop-shadow(0 2px 5px #00416dcc);pointer-events:none}
[data-theme=night] .flight {color:#8ffff1;filter:drop-shadow(0 0 7px #34dbff)}
.plane {transition:offset-distance .9s ease;offset-path:path('M12 118 Q115 -25 217 60 T404 92');offset-distance:41%;offset-rotate:auto 45deg;offset-anchor:17px 17px;animation:fly 12s linear infinite}
.stage-flight {animation:none;transition:offset-distance 12s linear}
.pin {transform-origin:404px 92px;animation:breathe 2.4s infinite}
@keyframes fly {0%{offset-distance:0%;opacity:0}10%,86%{opacity:1}100%{offset-distance:100%;opacity:0}}
.flight-path{animation:path-flow 2.8s linear infinite;opacity:.85}@keyframes path-flow{to{stroke-dashoffset:-28}}.stage-flight{transition:offset-distance 2.4s linear}
</style>
