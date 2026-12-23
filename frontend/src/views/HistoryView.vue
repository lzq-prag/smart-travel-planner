<script setup lang="ts">
import TravelBackdrop from '../components/TravelBackdrop.vue'
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, errorText, type Schema } from '../api/client'
import { dateTime, money } from '../format'

import { ArrowUpRight, MapPinned, Plus, Trash2 } from '@lucide/vue'
import MapCanvas from '../components/MapCanvas.vue'
import { cities, scenery, vReveal } from '../journey'

const footprints = ref(false), selected = ref<string|null>(null), collecting = ref(false), incomplete = ref(false)
const pages = new Map<string, number>()
async function locate(code:string){
  const dest=pages.get(code)
  if(dest && dest!==page.value)await load(dest)
  filterCity.value = code
  await new Promise<void>(resolve=>requestAnimationFrame(()=>resolve()))
  document.querySelector<HTMLAnchorElement>('[data-city="'+code+'"] a')?.focus()
}
const cityCodes = ref<string[]>([])
const points = computed(() => cities.filter(c => cityCodes.value.includes(c.code)).map(c => ({
  id:c.code, title:c.name, lng:c.point[0]!,lat:c.point[1]!,color:'#076bca',
})))
let collection: AbortController | undefined
async function collect() {
  if (!history.value) return
  collection?.abort()
  const { signal } = collection = new AbortController()
  collecting.value = true
  incomplete.value = false
  selected.value = null
  const codes = new Set(history.value.items.map(item => item.city_code))
  pages.clear()
  codes.forEach(code=>pages.set(code,page.value))
  cityCodes.value = [...codes]
  try {
    const count = Math.ceil(history.value.total/history.value.page_size)
    for (let n=1;n<=count;n++) {
      if (n===page.value) continue
      const batch = await api<Schema['ItineraryPage']>('/itineraries?page='+n, {signal})
      if (signal.aborted) return
      batch.items.forEach(item=>{codes.add(item.city_code);if(!pages.has(item.city_code))pages.set(item.city_code,n)})
    }
    cityCodes.value = [...codes]
  } catch { if (!signal.aborted) incomplete.value=true }
  finally { if (!signal.aborted) collecting.value=false }
}
function toggle() {
  footprints.value = !footprints.value
  if (footprints.value) void collect()
  else collection?.abort()
}
const page = ref(1), history = ref<Schema['ItineraryPage']>()
const busy = ref(false), error = ref('')
const deleting = ref<string>()
const details = ref<Record<string, Schema['RevisionView']>>({})
const revisionCache = new Map<string, Schema['RevisionView']>()
let detailController: AbortController | undefined
const cityNames = ref<Record<string, string>>({})
const filterCity = ref('')
const dateSort = ref<'latest'|'earliest'>('latest')
const filtered = computed(() => [...(history.value?.items ?? [])]
  .filter(item => !filterCity.value || item.city_code === filterCity.value)
  .sort((a,b) => dateSort.value === 'earliest'
    ? (a.start_date ?? '9999').localeCompare(b.start_date ?? '9999')
    : (b.start_date ?? '').localeCompare(a.start_date ?? '')))
const availableCities = computed(() => [...new Set(history.value?.items.map(item=>item.city_code) ?? [])])
let pageLoad = 0
onUnmounted(() => { ++pageLoad; collection?.abort(); detailController?.abort() })
async function load(next = page.value) {
  const requestId = ++pageLoad
  detailController?.abort()
  const {signal} = detailController = new AbortController()
  busy.value = true
  error.value = ''
  try {
    const result = await api<Schema['ItineraryPage']>('/itineraries?page=' + next, {signal})
    if (requestId !== pageLoad) return
    history.value = result
    page.value = next
    if (filterCity.value && !result.items.some(item=>item.city_code===filterCity.value)) filterCity.value = ''
    details.value = {}
    if (footprints.value) void collect()
    const remaining = [...history.value.items]
    async function readSummary() {
      while (requestId === pageLoad && remaining.length) {
        const item = remaining.shift()!
        if (!item.current_revision_id) continue
        try {
          const key = item.current_revision_id
          const rev = revisionCache.get(key) ?? await api<Schema['RevisionView']>('/itineraries/' + item.id + '/revisions/' + key, {signal})
          if (requestId === pageLoad) {
            revisionCache.set(key,rev)
            if (revisionCache.size > 60) revisionCache.delete(revisionCache.keys().next().value!)
            details.value[item.id] = rev
          }
        } catch { /* Keep the summary and direct link available. */ }
      }
    }
    for (let i=0; i<3; i++) void readSummary()
  } catch (e) { if (requestId === pageLoad) error.value = errorText(e) }
  finally { if (requestId === pageLoad) busy.value = false }
}
async function remove(item: Schema['ItinerarySummary']) {
  if (busy.value) return
  if (!window.confirm('删除「' + item.title + '」？')) return
  deleting.value = item.id
  busy.value = true
  error.value = ''
  try {
    await api('/itineraries/' + item.id, { method: 'DELETE', csrf: true })
    await load(history.value?.items.length === 1 ? Math.max(1, page.value - 1) : page.value)
  } catch (e) { error.value = errorText(e) }
  finally { busy.value = false; deleting.value = undefined }
}
onMounted(() => {
  void load()
  void api<Schema['CityView'][]>('/cities').then(cities => {
    cityNames.value = Object.fromEntries(cities.map(city => [city.code, city.name]))
  }).catch(() => undefined)
})
</script>

<template>
  <section>
    <TravelBackdrop />
    <div class="atlas no-print" aria-hidden="true"></div>
    <div class="row spread heading">
      <div><small>旅 行 收 藏 馆</small><h1>行程历史</h1></div>
      <div class="row">
        <button v-if="history?.total" class="secondary" :aria-expanded="footprints" @click="toggle"><MapPinned />旅行足迹</button>
        <RouterLink class="button" to="/plan/new"><Plus />新建行程</RouterLink>
      </div>
    </div>
    <section v-if="footprints && history?.total" class="panel appear">
      <h2>已规划的城市</h2>
      <p class="muted">标记为已确认行程的城市中心，不代表实际到访记录。</p>
      <p v-if="collecting" role="status">正在汇总历史行程…</p>
      <p v-if="incomplete" class="notice">其他分页暂不可用，当前仅显示本页。</p>
      <MapCanvas v-if="points.length" :points="points" :selected="selected" @pick="selected=$event" />
      <div class="row places">
        <button v-for="(point,i) in points" :key="point.id" :class="{secondary:selected!==point.id}" :aria-pressed="selected===point.id" @click="selected = selected===point.id ? null : point.id">{{ i+1 }} · {{ point.title }}</button>
        <button v-if="selected" class="secondary" :disabled="busy" @click="locate(selected)">定位行程 ↓</button>
      </div>
      <p v-if="points.length < cityCodes.length" class="muted">部分城市缺少坐标，未在地图标注。</p>
    </section>
    <p v-if="error" role="alert" class="error">{{ error }} <button class="secondary" @click="load()">重试</button></p>
    <p v-if="busy" class="skeleton" role="status">加载中…</p>
    <div v-else-if="history && !history.items.length" class="cover"><img src="/scenery/lake.webp" alt="雪山湖畔"><h2>下一段旅程，从这里开始</h2>
      <p>还没有已确认的行程。</p>
      <RouterLink class="button" to="/plan/new">去新建行程</RouterLink>
    </div>
    <div v-if="history?.items.length" class="panel history-filters">
      <label>本页城市 <select v-model="filterCity"><option value="">所有城市</option><option v-for="code in availableCities" :key="code" :value="code">{{ cityNames[code] ?? cities.find(c=>c.code===code)?.name ?? code }}</option></select></label>
      <label>本页出发日期 <select v-model="dateSort"><option value="latest">较晚日期优先</option><option value="earliest">较早日期优先</option></select></label>
    </div>
    <ul v-if="history?.items.length" class="gallery">
      <li v-for="(item,index) in filtered"  :key="item.id" :data-city="item.city_code" v-reveal class="panel reveal" :style="{ '--i':index%3 }">
        <RouterLink :to="'/itineraries/' + item.id">
          <div class="cover">
            <img loading="lazy" :src="scenery(item.city_code)" alt="">
            <strong>{{ cityNames[item.city_code] ?? item.city_code }}</strong> <ArrowUpRight />
          </div>
          <h3>{{ item.title }}</h3>
        </RouterLink>
        <p>{{ item.start_date || '日期未定' }}
          <template v-if="details[item.id]"> · {{ details[item.id]?.request.days }} 天 · {{ details[item.id]?.request.people }} 人</template>
        </p>
        <div class="row spread">
          <strong>{{ details[item.id] ? '预计 ' + money(details[item.id]!.budget.total_fen) : '查看详情' }}</strong>
          <button class="secondary" :disabled="busy" @click="remove(item)"><Trash2 />{{ deleting === item.id ? '处理中…' : '删除' }}</button>
        </div>
        <small class="muted">更新于 {{ dateTime(item.updated_at) }}</small>
      </li>
    </ul>
    <div v-if="history?.total" class="row pagination">
      <button class="secondary" :disabled="busy || page === 1" @click="load(page - 1)">上一页</button>
      <span>第 {{ page }} 页 · 共 {{ history.total }} 条</span>
      <button class="secondary" :disabled="busy || page * history.page_size >= history.total" @click="load(page + 1)">下一页</button>
    </div>
  </section>
</template>

<style scoped>
.heading,.places {margin:0 0 22px}
.places {margin:16px 0 0}
h1,h2 {margin:0}
.gallery {display:grid;grid-template-columns:repeat(auto-fill,minmax(min(300px,100%),1fr));gap:20px;list-style:none;padding:0}
li {padding:18px;overflow:hidden;margin:0}
li a {text-decoration:none;color:inherit}
li .cover {margin:-18px -18px 16px;padding:120px 18px 14px;font-size:22px;display:flex;align-items:center;justify-content:space-between;border-radius:0}
li .cover::before {background:linear-gradient(0deg,#001d43b8,transparent 70%)}
li .cover img {animation:none;transition:transform .6s}
li a:is(:hover,:focus-visible) img {transform:scale(1.06)}
li a:focus-visible {outline:none}
li a:is(:hover,:focus-visible) h3 {text-decoration:underline;color:var(--color-primary)}
li .row strong {color:var(--teal)}
li button {font-size:14px}
li small {display:block;margin-top:10px}
.atlas {position:fixed;inset:-120px;pointer-events:none;z-index:-1;background-image:linear-gradient(#ffffff18 1px,transparent 1px),linear-gradient(90deg,#ffffff18 1px,transparent 1px);background-size:90px 90px;animation:drift-grid 38s linear infinite}
@keyframes drift-grid{to{transform:translate(90px,90px)}}
.heading,.pagination{background:#062d51bc;border:1px solid #ffffff40;color:white;padding:22px;border-radius:22px;backdrop-filter:blur(14px)}
.heading h1{color:white}
li .cover::after{content:'已确认';position:absolute;right:16px;top:14px;transform:rotate(12deg);border:3px double #fff9dd;padding:5px 12px;color:#fff9dd;font-size:13px;letter-spacing:3px;background:#00294266}
li:focus-within{outline:3px solid #48ffe6;scroll-margin:100px}
.history-filters{display:flex;gap:18px;flex-wrap:wrap;align-items:center;padding:14px 18px}.history-filters label{flex:1;min-width:140px;margin:0}.history-filters select{margin-top:6px}.gallery li{border-radius:20px;box-shadow:0 12px 35px #042d4526}.gallery li h3{font-size:1.15rem}
</style>
