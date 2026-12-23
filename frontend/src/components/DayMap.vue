<script setup lang="ts">
import { computed, ref } from 'vue'
import { Play, LocateFixed } from '@lucide/vue'
import type { Schema } from '../api/client'
import MapCanvas from './MapCanvas.vue'

const props = defineProps<{ transport?:string; day: Schema['DayView']; route?: Schema['RouteView']['days'][number] }>()
const selected = defineModel<string | null>('selected', { required: true })
const play = ref(0)
const colors = { attraction: '#0873db', meal: '#c55719', stay: '#7c54c8', free: '#018576' }
const types = { attraction: '景点', meal: '餐饮', stay: '住宿', free: '自由活动' }
const points = computed(() => props.day.activities.flatMap(a => a.place ? [{
  id:a.id, title:a.title, lat:a.place.lat, lng:a.place.lng, color:colors[a.kind], kind:a.kind,
}] : []))
const active = computed(() => props.day.activities.find(a => a.id === selected.value))
function fallback(event: Event) {
  const image=event.target as HTMLImageElement
  image.style.display='none'
}
</script>

<template>
  <section v-if="points.length" class="map-box">
    <MapCanvas :transport="transport" :points="points" :legs="route?.legs" :play="play" :selected="selected" @pick="selected = $event" />
    <div class="row">
      <button v-if="route?.legs.length" class="secondary" @click="selected = null; play++"><Play />播放路线</button>
      <button v-if="selected" class="secondary" @click="selected = null"><LocateFixed />全览</button>
      <small class="muted">{{ route?.legs.length ? '连线为示意，非导航轨迹' : '暂无已核验路段' }}</small>
    </div>
    <div v-if="active" :key="active.id" class="selection appear" role="status">
      <img v-if="active.place?.photos[0]" :src="active.place.photos[0].url" referrerpolicy="no-referrer" :alt="active.title" @error="fallback">
      <div><strong>{{ active.title }}</strong>
        <div>{{ types[active.kind] }} · {{ active.start_time || '入住' }} {{ active.end_time ? '– ' + active.end_time : '' }} · {{ active.duration_min }} 分钟</div>
        <small class="muted">{{ active.place?.address }}</small></div>
    </div>
    <div class="stops">
      <button v-for="(point,i) in points" :key="point.id" class="secondary" :aria-pressed="point.id === selected" @click="selected = point.id">
        <b :style="{background:point.color}">{{ i+1 }}</b>{{ point.title }}
      </button>
    </div>
  </section>
  <p v-else class="notice">暂无可定位地点，请查看文字行程。</p>
</template>

<style scoped>
.row,.selection,.stops {margin-top:12px}
.selection,.stops button {display:flex;align-items:center;gap:10px;text-align:left}
.selection img {width:86px;height:80px;object-fit:cover;border-radius:12px}
.stops {max-height:145px;overflow:auto}
.stops button {width:100%;justify-content:flex-start;background:none;color:inherit;border:none;font-size:14px;min-height:36px;padding:6px}
.stops button[aria-pressed=true] {background:var(--color-primary-soft)}
.stops b {color:white;display:grid;place-items:center;width:23px;height:23px;border-radius:50%;flex:none}
</style>
