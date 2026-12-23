<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Maximize2, X } from '@lucide/vue'
import { playing, mode } from '../motion'
import { scenery } from '../journey'
import { money } from '../format'
import type { Schema } from '../api/client'
import DayMap from './DayMap.vue'
const props = defineProps<{ revision: Schema['RevisionView']; title: string; routes?: Schema['RouteView'] }>()
const viewer = ref<HTMLDialogElement>()
const open = ref(false), index = ref(0), selected = ref<string|null>(null)
const day = computed(() => props.revision.days[index.value])

const auto = ref(false)
const slide = ref(0)
const clips = computed(()=>props.revision.days.flatMap((d,i)=>d.activities.map(a=>({
  i, id:a.id, title:a.title, time:a.start_time || '入住',
  image:a.place?.photos[0]?.url || scenery(props.revision.request.city_code)
}))))
const current = computed(()=>clips.value[slide.value])
function seek(n:number, manual=true){
  if(manual)auto.value=false
  const count=clips.value.length
  if(!count)return
  slide.value=(n+count)%count
  index.value=current.value!.i
  selected.value=current.value!.id
}
watch([auto,playing,open,slide],(_,__,cleanup)=>{
  if(!auto.value || !playing.value || !open.value)return
  const timer=setTimeout(()=>slide.value+1>=clips.value.length?auto.value=false:seek(slide.value+1,false),4200)
  cleanup(()=>clearTimeout(timer))
})
watch(mode,m=>{if(m==='节能')auto.value=false})
let x=0,y=0
function down(e:TouchEvent){x=e.touches[0]!.clientX;y=e.touches[0]!.clientY}
function up(e:TouchEvent){
  const t=e.changedTouches[0]!,dx=t.clientX-x
  if(Math.abs(dx)>Math.max(45,Math.abs(t.clientY-y)))seek(slide.value+(dx<0?1:-1))
}
function show() {
  auto.value=false
  slide.value=0
  index.value = 0
  selected.value = null
  viewer.value?.showModal()
  open.value = true
}
</script>
<template>
  <button class="secondary" @click="show"><Maximize2 />全屏浏览</button>
  <dialog ref="viewer" aria-label="旅行画册" @close="open=false" @keydown.left.prevent="seek(slide-1)" @keydown.right.prevent="seek(slide+1)">
    <template v-if="open">
      <div class="bar row spread">
        <strong>旅行画册</strong>
        <button class="secondary" autofocus @click="viewer?.close()"><X />退出画册</button>
      </div>
      <div class="pages">
        <header class="cover" @touchstart.passive="down" @touchend.passive="up">
          <Transition name="fade-shot">
            <img :key="slide" :src="current?.image || scenery(revision.request.city_code)" referrerpolicy="no-referrer" alt="" @error.once="($event.target as HTMLImageElement).src=scenery(revision.request.city_code)">
          </Transition>
          <strong v-if="current">{{ day?.date || '第 '+(index+1)+' 天' }} · {{ current.time }} · {{ current.title }}</strong>
          <p class="kicker">{{ revision.request.start_date || '日期待定' }} · {{ revision.request.days }} 天 · {{ revision.request.people }} 人</p>
          <h1>{{ title }}</h1>
          预计花费 {{ money(revision.budget.total_fen) }} · 预算 {{ money(revision.request.budget_fen) }}
        </header>
        <div class="row">
          <button class="secondary" @click="seek(slide-1)">上一站</button>
          <button v-if="mode!=='节能'" @click="slide===clips.length-1 && !auto && seek(0);auto=!auto">{{ auto?'暂停画册':'播放画册' }}</button>
          <button class="secondary" @click="seek(slide+1)">下一站</button>
        </div>
        <div class="row">
          <button v-for="(d,i) in revision.days" :key="d.day_index" :aria-pressed="index===i" :class="{secondary:index!==i}" @click="seek(clips.findIndex(c=>c.i===i))">第 {{ d.day_index }} 天</button>
        </div>
        <div v-if="day" :key="index" class="spread-view appear">
          <div>
            <h2>{{ day.date || '第 ' + day.day_index + ' 天' }}</h2>
            <article v-for="a in day.activities" :key="a.id" :class="{chosen:a.id===selected}">
              <img v-if="a.place?.photos[0]" :src="a.place.photos[0].url" :alt="a.title" loading="lazy" referrerpolicy="no-referrer">
              <div><span class="muted">{{ a.start_time || '入住' }} {{ a.end_time ? '– ' + a.end_time : '' }}</span>
                <h3>{{ a.title }}</h3>{{ a.place?.address || a.transport_note }}</div>
            </article>
          </div>
          <DayMap :transport="routes?.mode" v-model:selected="selected" :day="day" :route="routes?.days.find(d => d.day_index === day?.day_index)" />
        </div>
      </div>
    </template>
  </dialog>
</template>
<style scoped>
dialog {width:100%;height:100dvh;max-width:none;max-height:none;padding:0;border:none;border-radius:0;background:var(--wash)}
.bar {position:sticky;top:0;background:var(--glass);backdrop-filter:blur(14px);padding:10px 5vw;z-index:5}
.pages {max-width:1440px;margin:auto;padding:16px 4vw 60px}
.cover {padding-block:clamp(46px,9vh,110px)}
.spread-view {display:grid;grid-template-columns:1fr 1fr;gap:30px;margin-top:20px}
article {display:flex;align-items:center;gap:20px;background:var(--surface);border-radius:18px;margin:16px 0;padding:14px}
article img {width:36%;height:135px;object-fit:cover;border-radius:12px}
.chosen {outline:2px solid var(--color-primary)}
h3 {margin:5px 0}
@media(max-width:780px){.spread-view{display:block}article{gap:10px}article img{height:100px}}
.cover{touch-action:pan-y;min-height:30vh}
.cover img{animation:push-shot 7s ease-out both}
.fade-shot-enter-active,.fade-shot-leave-active{transition:opacity .72s}
.fade-shot-enter-from,.fade-shot-leave-to{opacity:0}
@keyframes push-shot{to{transform:scale(1.08)}}
</style>
