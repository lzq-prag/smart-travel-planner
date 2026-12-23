<script setup lang="ts">
import { computed, ref, watchEffect } from 'vue'
import { ChevronLeft, ChevronRight, Pause, Play } from '@lucide/vue'
import { cityInfo, scenery } from '../journey'
import { playing } from '../motion'
import { money } from '../format'
import { readDraft, type JobPreviewTicket } from '../drafts'

const props = defineProps<{code?: string; id: string; editing?: boolean}>()
const ticket = readDraft<JobPreviewTicket>('ticket:'+props.id)
const SLIDE_MS = 3000
const city = computed(() => cityInfo(props.code))
const views = [...new Set([
  ...(props.code ? [scenery(props.code)] : []),
  ...(props.code === '350100' ? ['/scenery/slides/350100/lane.webp','/scenery/fuzhou-night.webp'] : []),
  ...(props.code === '350200' ? ['/scenery/island.webp','/scenery/moon.webp'] : []),
  ...(props.code === '532900' ? ['/scenery/lake.webp','/scenery/dali-sunset.webp','/scenery/erhai-night.webp'] : []),
  ...(props.code === '460200' ? ['/scenery/coast.webp','/scenery/moon.webp'] : []),
  '/scenery/clouds.webp',
])]
// 福州资料见 backend/data/SOURCES.md 第四轮 F1、F2、F3
const localTips: Record<string,string[]> = {
  '350200': ['鼓浪屿适合步行，希望乘船时请提前核对轮渡时间。','沿环岛路安排散步，出行前核对海边天气。'],
  '532900': ['洱海周边的步行和骑行可以安排充分休息时间。','大理古城与湖畔的行程可分开安排，减少折返。'],
  '510100': ['成都的公园茶馆适合安排慢节奏的休息时间。','品尝当地餐饮时可以按同行者偏好选择辣度。'],
  '110000': ['北京热门博物馆和景区需要提前核对开放日期与预约要求。','可将同一区域的景点安排在一天，减少跨城交通。'],
}
const tips = props.code === '350100' ? [
  '从三坊七巷往南，可以沿八一七中轴线探索上下杭和烟台山。',
  '福州西湖和左海之间有木栈道相连，适合留一段散步时间。',
  '看闽江夜景，可以选择江畔漫步或提前核对游船班次。',
] : (localTips[props.code ?? ''] ?? ['确认行程后，可以导出日历。','修改某一天时，可以锁定喜欢的活动。','确认行程后，可以分享给同行伙伴。'])
const failed = ref<string[]>([])
const slides = computed(()=>views.filter(v=>!failed.value.includes(v)))
const index = ref(0)
const paused = ref(false)
const current = computed(()=>slides.value[index.value] ?? slides.value[0])
function advance(step:number) {
  const n = slides.value.length
  if (n) index.value = (index.value + n + step) % n
}
watchEffect(cleanup=>{
  if (!playing.value || paused.value || slides.value.length < 2) return
  const timer = window.setInterval(()=>advance(1),SLIDE_MS)
  cleanup(()=>clearInterval(timer))
})
</script>

<template>
  <section class="ticket">
    <div class="land">
      <Transition name="blend">
        <img v-if="current" :key="current" :src="current" alt="" @error="failed.push(($event.target as HTMLImageElement).getAttribute('src')!)">
      </Transition>
      <div class="frame-glint" aria-hidden="true"></div>
      <div class="caption">
        <strong>{{ city?.name || '目的地' }} · 旅行预览</strong>
        <small>{{ (current?.includes('/slides/') || current?.includes('fuzhou-night')) ? 'AI 生成氛围图' : '旅行示意图' }}</small>
      </div>
      <div v-if="slides.length>1" class="slide-track" aria-hidden="true">
        <i v-for="(slide,i) in slides" :key="slide" :class="{selected:i===index}" />
      </div>
      <small class="sr-only">{{ city?.name }} 目的地风景预览 · {{ (current?.includes('/slides/') || current?.includes('fuzhou-night')) ? 'AI 生成氛围图' : '旅行示意图' }}</small>
      <div v-if="slides.length>1" class="browse">
        <button aria-label="上一张预览" @click="advance(-1)"><ChevronLeft/></button>
        <button v-if="playing" :aria-label="paused?'继续轮播':'暂停轮播'" @click="paused=!paused"><component :is="paused?Play:Pause"/></button>
        <button aria-label="下一张预览" @click="advance(1)"><ChevronRight/></button>
      </div>
    </div>
    <div class="stub">
      <div class="ticket-head"><strong>{{ city?.name ?? '旅行' }} · {{ editing ? '行程调整卡' : '电子登机牌' }}</strong><span class="airport-code">{{ city?.code ?? 'TRIP' }}</span></div>
      <dl v-if="ticket" class="trip-facts">
        <div><dt>出发日期</dt><dd>{{ ticket.date || '日期未定' }}</dd></div>
        <div><dt>行程</dt><dd>{{ ticket.days }} 天 · {{ ticket.people }} 人</dd></div>
        <div v-if="editing"><dt>调整范围</dt><dd>{{ ticket.editDay ? '第 ' + ticket.editDay + ' 天' : '局部调整' }}</dd></div>
        <div v-else><dt>方案</dt><dd>{{ ticket.count ?? 1 }} 套</dd></div>
        <div><dt>全员预算</dt><dd>{{ money(ticket.budget) }}</dd></div>
      </dl>
      <p v-else-if="editing" class="tip">正在根据原行程调整指定日期。</p>
      <Transition name="tip" mode="out-in">
        <p :key="index % tips.length" class="tip">{{ tips[index % tips.length] }}</p>
      </Transition>
    </div>
  </section>
</template>

<style scoped>
.ticket {display:grid;grid-template-columns:1fr;overflow:hidden;border-radius:26px;background:var(--surface);text-align:left;min-width:0;border:1px solid #ffffff80;box-shadow:0 18px 54px #042f5840}
.land {position:relative;isolation:isolate;overflow:hidden;display:flex;align-items:end;justify-content:space-between;gap:12px;min-height:clamp(235px,27vh,340px);padding:20px;background:#0c3954;color:white}
.land img,.land::after {position:absolute;inset:0;width:100%;height:100%;object-fit:cover;z-index:-2}
.land img {animation:approach 3.8s linear both}
.land::after {content:'';background:linear-gradient(transparent 35%,#022445dd);z-index:-1}
@keyframes approach {from{transform:scale(1.03)}to{transform:scale(1.12)}}
.blend-enter-active,.blend-leave-active {transition:opacity .6s}
.blend-enter-from,.blend-leave-to {opacity:0}
.caption {display:grid;gap:4px;min-width:0;text-shadow:0 2px 8px #001a33}
.caption strong {font-size:clamp(17px,1.65vw,24px)}
.caption small {color:#d3ecfa;font-size:11px}
.frame-glint {position:absolute;inset:0;pointer-events:none;background:linear-gradient(120deg,transparent 25%,#bff9ff20 51%,transparent 66%);transform:translateX(-100%);animation:glint 6s ease-in-out infinite}
@keyframes glint {0%,30%{transform:translateX(-100%)}75%,100%{transform:translateX(100%)}}
.slide-track {position:absolute;left:20px;right:20px;top:15px;display:flex;gap:5px}
.slide-track i {flex:1;height:3px;border-radius:3px;background:#ffffff50;transition:background .32s}
.slide-track .selected {background:#e1ffff;box-shadow:0 0 8px #88f7ff}
.browse {display:flex;gap:5px;flex-shrink:0}
.browse button {display:grid;place-items:center;background:#03214394;color:white;border:1px solid #ffffff88;border-radius:50%;width:36px;min-height:36px;padding:6px}
.browse svg {width:17px;height:17px}
.stub {position:relative;padding:18px 23px;border-top:2px dashed var(--color-border);color:var(--color-text);display:flex;flex-direction:column;justify-content:center}
.ticket-head {display:flex;align-items:center;justify-content:space-between;gap:10px}
.stub strong {font-size:clamp(16px,1.45vw,21px);color:var(--teal)}
.airport-code {font-size:11px;letter-spacing:.12em;color:var(--color-muted)}
.trip-facts {margin:13px 0;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.trip-facts dt {font-size:11px;color:var(--color-muted)}
.trip-facts dd {margin:4px 0;font-size:14px;font-weight:750}
.tip {margin:0;min-height:2.4em;padding-top:10px;border-top:1px solid var(--color-border);font-size:13px;color:var(--color-muted)}
.tip-enter-active,.tip-leave-active {transition:opacity .18s,transform .18s}
.tip-enter-from,.tip-leave-to {opacity:0;transform:translateY(4px)}
.sr-only {position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
@media(max-width:760px){.ticket{grid-template-columns:1fr}.stub{border:0;border-top:2px dashed var(--color-border);padding:16px}.land{min-height:210px;padding:14px}.trip-facts{grid-template-columns:1fr 1fr}}
</style>
