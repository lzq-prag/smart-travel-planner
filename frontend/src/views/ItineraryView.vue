<script setup lang="ts">
import { FileText, CalendarDays, FileDown, Utensils, Bed, Camera, Coffee } from '@lucide/vue'
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError, downloadExport, errorText, submission, type Schema } from '../api/client'
import { dateTime, money } from '../format'
import { Cloud, CloudRain, CloudSnow, CloudLightning, Sun, LockKeyhole, MapPin, X, Check } from '@lucide/vue'
import TravelBackdrop from '../components/TravelBackdrop.vue'
import FlightLine from '../components/FlightLine.vue'
import { cityInfo, loadCityDirectory, vReveal } from '../journey'
import AmountText from '../components/AmountText.vue'
import TripSouvenir from '../components/TripSouvenir.vue'
import TravelAlbum from '../components/TravelAlbum.vue'
import DayMap from '../components/DayMap.vue'
import EvidenceSnippet from '../components/EvidenceSnippet.vue'
import PriceSource from '../components/PriceSource.vue'
import RevisionDiff from '../components/RevisionDiff.vue'
import { scenery } from '../journey'
import { planForm, readDraft, saveDraft, saveEditDraft, saveJobPreview, type EditDraft } from '../drafts'

type Revision = Schema['RevisionView']
type Activity = Schema['ActivityView']
import { getForecast, type Forecast } from '../forecast'
type RouteLeg = NonNullable<Schema['RouteView']['days'][number]['legs'][number]>
type RouteMode = 'driving' | 'walking'
type TimelineEntry = { kind: 'activity'; activity: Activity } | { kind: 'route'; leg: RouteLeg }

const route = useRoute(), router = useRouter()
const root = computed(() => '/itineraries/' + encodeURIComponent(String(route.params.id)))
const detail = ref<Schema['ItineraryDetail']>(), revision = ref<Revision>(), parent = ref<Revision>()
const versions = ref<Schema['RevisionSummary'][]>([]), exports = ref<Schema['ExportView'][]>([])
const shares = ref<Schema['ShareView'][]>([]), createdShare = ref<Schema['ShareCreated']>()
const sharesError = ref(''), shareMessage = ref('')
const forecast = ref<Forecast[]>([]), dayIndex = ref(1), instruction = ref('')
const lockedKeys = ref<string[]>([])
let restoringEdit = false
const weatherStatus = ref<'idle' | 'loading' | 'loaded' | 'failed'>('idle')
const selectedPlace = ref<string | null>(null)
watch(dayIndex, () => { selectedPlace.value = null })
const editDraftKey = computed(() => 'edit:' + String(route.params.id))
const replanRequired = ref(false)
function restoreEdit(saved?: EditDraft) {
  restoringEdit = true
  instruction.value = saved?.instruction ?? ''
  const allowed = new Set(revision.value?.days.find(item => item.day_index === dayIndex.value)?.activities.map(a => a.activity_key))
  lockedKeys.value = [...new Set(saved?.lockedKeys ?? [])].filter(key => allowed.has(key)).slice(0, 10)
  restoringEdit = false
}
watch([instruction, lockedKeys], ([value, keys]) => {
  if (revision.value && !loading.value && !restoringEdit) {
    saveEditDraft(String(route.params.id), { revision: revision.value.id, day: dayIndex.value, instruction: value, lockedKeys: [...keys] })
  }
  replanRequired.value = false
}, { flush: 'sync' })
watch(dayIndex, value => {
  if (revision.value && !loading.value) {
    restoreEdit(readDraft<EditDraft>(editDraftKey.value + ':' + revision.value.id + ':' + value))
  }
}, { flush: 'sync' })
const busy = ref(false), error = ref(''), exportsError = ref(''), loading = ref(true)
const downloading = ref(false), downloadError = ref('')
const versionMessage = ref('')
const copiedDay = ref<number>()
const copyErrorDay = ref<number>()
let copyTimer: ReturnType<typeof setTimeout> | undefined
const routeMode = ref<RouteMode>('driving')
const routes = ref<Schema['RouteView']>()
const enqueue = submission()
function scrollToSection(id: string) {
  if (id === 'trip-edit') mobileMap.value = false
  requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({block:'start'}))
}
const mobileMap = ref(false)
const preview = ref<HTMLDialogElement>()
const photo = ref({ url:'', title:'' })
const celebration = ref(false)
let celebrationTimer: ReturnType<typeof setTimeout>
const cityName = computed(() => cityInfo(detail.value?.city_code)?.name ?? '旅行计划')
void loadCityDirectory()
const countdown = computed(() => {
  const date = revision.value?.request.start_date
  if (!date) return ''
  const today = new Date(Date.now()+8*3600000).toISOString().slice(0,10)
  const n = (Date.parse(date)-Date.parse(today))/86400000
  return n > 0 ? '距出发 ' + n + ' 天' : n === 0 ? '今天出发' : ''
})
const distance = computed(() => {
  const legs = routes.value?.days.flatMap(d=>d.legs) ?? []
  if (!legs.length) return '暂无核验'
  const km = legs.reduce((sum,l)=>sum+l.distance_m,0)/1000
  return km < 1 ? Math.round(km*1000)+' 米' : km.toFixed(1)+' 公里'
})
const attractions = computed(() => revision.value?.days.flatMap(d=>d.activities).filter(a=>a.kind==='attraction').length)
function cardClick(event: MouseEvent, activity: Activity) {
  if (activity.place && !(event.target as HTMLElement).closest('button,a,details')) locate(activity.id)
}
function locate(id: string) {
  selectedPlace.value = id
  if (window.matchMedia('(max-width: 850px)').matches) {
    mobileMap.value = true
    document.querySelector('.day-section:not(.day-hidden) .mode-switch')?.scrollIntoView({block:'start'})
  }
}
function zoomPhoto(url: string, title: string) {
  photo.value = { url, title }
  preview.value?.showModal()
}
function weatherIcon(text: string) {
  return /雷/.test(text) ? CloudLightning : /雪/.test(text) ? CloudSnow : /雨/.test(text) ? CloudRain : text === '晴' ? Sun : Cloud
}
const day = computed(() => revision.value?.days.find(item => item.day_index === dayIndex.value))
const selectedWeather = computed(() => forecast.value.find(item => item.date === day.value?.date))
const current = computed(() => revision.value?.id === detail.value?.current_revision_id)
const categories = { transport: '交通', stay: '住宿', food: '餐饮', ticket: '门票', other: '其他' }
const sources = { guide: '攻略', map: '地图核验', estimate: '费用估算', web: '联网检索' }
const evidenceGroups = computed(() => Object.entries(sources)
  .map(([type, label]) => ({
    type,
    label,
    items: revision.value?.evidence.filter(item => item.source_type === type) ?? [],
  }))
  .filter(group => group.items.length > 0))
const statuses = { candidate: '待确认', confirmed: '已确认', rejected: '已放弃' }
const exportStatuses = { queued: '排队中', running: '生成中', ready: '可下载', expired: '已过期', failed: '失败' }
const exportFormats: Record<Schema['ExportView']['format'], string> = { markdown: 'Markdown', pdf: 'PDF', ics: '日历（.ics）' }
const shareStatuses = { active: '有效', revoked: '已撤销', expired: '已过期' }
const categoryOrder = ['transport', 'stay', 'food', 'ticket', 'other'] as const
const candidateLocks = computed(() => revision.value
  ? revision.value.edit_diff?.locked_activity_keys ?? readDraft<string[]>('candidate-locks:' + revision.value.id) ?? []
  : [])
const parentError = ref(false)
function fallbackPhoto(event: Event) {
  const image = event.target as HTMLImageElement
  image.alt = '目的地示意图（原照片加载失败）'
  if (!image.src.endsWith(scenery(detail.value?.city_code))) image.src = scenery(detail.value?.city_code)
}


const categoryRows = computed(() => {
  const by = revision.value?.budget.by_category ?? []
  const total = Math.max(revision.value?.budget.total_fen ?? 0, 1)
  return categoryOrder
    .map(category => {
      const found = by.find(item => item.category === category)
      return { category, amount_fen: found?.amount_fen ?? 0 }
    })
    .filter(row => row.amount_fen > 0)
    .map(row => ({ ...row, ratio: row.amount_fen / total }))
})
const dayColumns = computed(() => {
  const amounts = new Map(revision.value?.days.map(day => [day.day_index, 0]))
  for (const row of revision.value?.budget.by_day ?? []) amounts.set(row.day_index, row.amount_fen)
  const max = Math.max(...amounts.values(), 1)
  return [...amounts.entries()]
    .sort(([a], [b]) => a - b)
    .map(([day_index, amount_fen]) => ({ day_index, amount_fen, ratio: amount_fen / max }))
})

let generation = 0
let routeRequest = 0
async function loadShares(base: string, attempt: number) {
  try {
    const items = await api<Schema['ShareView'][]>(base + '/shares')
    if (attempt === generation) { shares.value = items; sharesError.value = '' }
  } catch (e) { if (attempt === generation) sharesError.value = errorText(e) }
}
async function loadRoutes(base: string, revisionId: string, attempt: number) {
  const request = ++routeRequest
  const mode = routeMode.value
  routes.value = undefined
  try {
    const value = await api<Schema['RouteView']>(
      base + '/revisions/' + encodeURIComponent(revisionId) + '/routes?mode=' + mode,
    )
    if (attempt === generation && request === routeRequest) routes.value = value
  } catch { /* 路线失败时保留活动时间轴。 */ }
}
watch(routeMode, () => {
  if (revision.value) void loadRoutes(root.value, revision.value.id, generation)
})
async function load() {
  const attempt = ++generation
  const base = root.value
  const requested = route.query.revision
  loading.value = true
  error.value = ''
  exportsError.value = ''
  sharesError.value = shareMessage.value = ''
  shares.value = []
  createdShare.value = undefined
  revision.value = undefined
  parent.value = undefined
  forecast.value = []
  weatherStatus.value = 'idle'
  selectedPlace.value = null
  exports.value = []
  routes.value = undefined
  try {
    const [overview, history] = await Promise.all([
      api<Schema['ItineraryDetail']>(base),
      api<{ items: Schema['RevisionSummary'][] }>(base + '/revisions?page_size=50'),
    ])
    const id = typeof requested === 'string' ? requested : overview.current_revision_id ?? overview.latest_candidate_revision_id
    const selected = id ? await api<Revision>(base + '/revisions/' + encodeURIComponent(id)) : undefined
    if (attempt !== generation) return
    detail.value = overview
    versions.value = history.items
    revision.value = selected
    const saved = readDraft<EditDraft>(editDraftKey.value)
    const matching = saved?.revision === selected?.id ? saved : undefined
    dayIndex.value = matching && selected?.days.some(item => item.day_index === matching.day)
      ? matching.day : selected?.days[0]?.day_index ?? 1
    restoreEdit(matching)
    if (selected) void loadRoutes(base, selected.id, attempt)
    parentError.value = false
    if (selected?.parent_revision_id && selected.edit_diff) {
      void api<Revision>(base + '/revisions/' + selected.parent_revision_id).then(value => {
        if (attempt === generation) parent.value = value
      }).catch(() => { if (attempt === generation) parentError.value = true })
    }
    if (selected?.days.some(item => item.date)) {
      weatherStatus.value = 'loading'
      void getForecast(overview.city_code).then(value => {
        if (attempt !== generation) return
        forecast.value = value.days ?? []
        weatherStatus.value = 'loaded'
      }).catch(() => { if (attempt === generation) weatherStatus.value = 'failed' })
    }
    void api<Schema['ExportView'][]>(base + '/exports').then(value => {
      if (attempt === generation) exports.value = value
    }).catch(e => { if (attempt === generation) exportsError.value = errorText(e) })
    void loadShares(base, attempt)
  } catch (e) { if (attempt === generation) error.value = errorText(e) }
  finally { if (attempt === generation) loading.value = false }
}
watch(() => [route.params.id, route.query.revision], load, { immediate: true })
onUnmounted(() => {
  generation++
  clearTimeout(celebrationTimer)
  clearTimeout(copyTimer)
})
async function act(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() } catch (e) { error.value = errorText(e) } finally { busy.value = false }
}
function changeVersion(id: string) { return router.replace({ query: id ? { revision: id } : {} }) }
function confirm() {
  return act(async () => {
    if (!revision.value) return
    await api(root.value + '/revisions/' + revision.value.id + '/confirm', {
      method: 'POST', csrf: true, body: { expected_current_revision_id: detail.value?.current_revision_id ?? null },
    })
    await load()
    celebration.value = true
    clearTimeout(celebrationTimer)
    celebrationTimer = setTimeout(() => { celebration.value = false }, 2500)
  })
}
function discard() {
  return act(async () => {
    if (!revision.value || !window.confirm('放弃这个版本？')) return
    await api(root.value + '/revisions/' + revision.value.id, { method: 'DELETE', csrf: true })
    versionMessage.value = '已放弃候选版本'
    if (route.query.revision) await changeVersion('')
    else await load()
  })
}
function edit() {
  return act(async () => {
    if (!revision.value) return
    replanRequired.value = false
    try {
      const body: Schema['EditRequest'] = {
        base_revision_id: revision.value.id, instruction: instruction.value.trim(), scope: { day_index: dayIndex.value },
      }
      if (lockedKeys.value.length) body.locked_activity_keys = [...lockedKeys.value]
      const request = revision.value.request
      const job = await enqueue(root.value + '/edits', body)
      saveJobPreview(job, request, {editDay: body.scope.day_index})
      saveDraft('job-locks:' + job, body.locked_activity_keys ?? [])
      await router.push('/jobs/' + job)
    } catch (error) {
      replanRequired.value = error instanceof ApiError && error.code === 'REPLAN_REQUIRED'
      throw error
    }
  })
}

function replan() {
  if (!revision.value) return
  saveDraft('plan', { pending: true, form: planForm(revision.value.request), text: instruction.value })
  void router.push('/plan/new')
}
function exportFile(format: Schema['ExportRequest']['format']) {
  return act(async () => {
    if (!revision.value) return
    const job = await enqueue(root.value + '/exports', { revision_id: revision.value.id, format })
    await router.push('/jobs/' + job)
  })
}
function absoluteShareLink(path: string) { return window.location.origin + path }
function createShare() {
  return act(async () => {
    const selected = revision.value, base = root.value, attempt = generation
    if (selected?.status !== 'confirmed') return
    const result = await api<Schema['ShareCreated']>(base + '/shares', {
      method: 'POST', csrf: true, body: { revision_id: selected.id },
    })
    if (attempt !== generation) return
    createdShare.value = result
    shareMessage.value = '分享链接已创建。'
    await loadShares(base, attempt)
  })
}
async function copyShare(path: string) {
  try {
    await navigator.clipboard.writeText(absoluteShareLink(path))
    shareMessage.value = '链接已复制。'
  } catch { shareMessage.value = '复制失败，请手动选择并复制链接文本。' }
}
function revokeShare(shareId: string) {
  return act(async () => {
    const base = root.value, attempt = generation
    await api<void>('/shares/' + encodeURIComponent(shareId), { method: 'DELETE', csrf: true })
    if (attempt !== generation) return
    shares.value = shares.value.map(item => item.share_id === shareId ? { ...item, status: 'revoked', path: null } : item)
    if (createdShare.value?.share_id === shareId) createdShare.value = undefined
    shareMessage.value = '分享链接已撤销。'
    await loadShares(base, attempt)
  })
}
async function download(id: string, format: Schema['ExportView']['format']) {
  downloading.value = true
  downloadError.value = ''
  try { await downloadExport(id, format) }
  catch (e) { downloadError.value = errorText(e) }
  finally { downloading.value = false }
}
function evidence(id: string) { return revision.value?.evidence.find(item => item.id === id) }
function safeLink(url: string | null | undefined) {
  return url && /^https?:\/\//i.test(url) ? url : undefined
}
function printPage() { window.print() }

function copyWithSelection(text: string) {
  const previousFocus = document.activeElement
  const field = document.createElement('textarea')
  field.value = text
  field.readOnly = true
  field.style.position = 'fixed'
  field.style.opacity = '0'
  document.body.append(field)
  try {
    field.select()
    return document.execCommand('copy')
  } finally {
    field.remove()
    if (previousFocus instanceof HTMLElement) previousFocus.focus({ preventScroll: true })
  }
}

async function copyDay(item: Schema['DayView']) {
  const heading = `第 ${item.day_index} 天${item.date ? `（${item.date}）` : ''}`
  const activities = item.activities.map(activity => {
    const time = [activity.start_time, activity.end_time].filter(Boolean).join('–')
      || (activity.kind === 'stay' ? '入住' : '待定')
    const place = [activity.place?.name, activity.place?.address].filter(Boolean).join(' · ')
      || activity.transport_note
    return `${time} ${activity.title}${place ? ` ｜ ${place}` : ''}`
  })
  const text = [heading, ...activities].join('\n')
  const attempt = generation

  copyErrorDay.value = undefined
  try {
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      if (!copyWithSelection(text)) throw new Error('Copy failed')
    }
    if (attempt !== generation) return
    clearTimeout(copyTimer)
    copiedDay.value = item.day_index
    copyTimer = setTimeout(() => { copiedDay.value = undefined }, 2000)
  } catch {
    if (attempt === generation) copyErrorDay.value = item.day_index
  }
}

function hasRefs(activity: Activity) {
  return activity.evidence_ids.length > 0
}
function resolvedEvidence(activity: Activity) {
  return activity.evidence_ids.filter(id => evidence(id))
}
function durationLabel(activity: Activity) {
  const minutes = activity.duration_min
  if (!minutes) return ''
  const hours = Math.floor(minutes / 60), rest = minutes % 60
  if (hours === 0) return rest + ' 分钟'
  return rest === 0 ? hours + ' 小时' : hours + ' 小时 ' + rest + ' 分'
}
function badges(activity: Activity) {
  return [...new Set(activity.evidence_ids.map(id => evidence(id)?.source_type).filter((value): value is 'guide' | 'map' | 'estimate' | 'web' => Boolean(value)))]
}
function sourceLabel(type: string) {
  return type in sources ? sources[type as keyof typeof sources] : type
}
function activityCost(activity: Activity) {
  const item = revision.value?.budget.items.find(cost => cost.activity_key === activity.activity_key)
  if (!item) return ''
  return (item.category in categories ? categories[item.category as keyof typeof categories] : item.category) + ' · ' + money(item.amount_fen)
}
function dayCosts(dayIdx: number) {
  return revision.value?.budget.items.filter(item => item.day_index === dayIdx) ?? []
}
function dayTotal(dayIdx: number) {
  return revision.value?.budget.by_day.find(item => item.day_index === dayIdx)?.amount_fen ?? 0
}
function legBetween(dayIdx: number, fromId: string, toId: string) {
  return routes.value?.days.find(item => item.day_index === dayIdx)
    ?.legs.find(leg => leg.from_activity_id === fromId && leg.to_activity_id === toId)
}
function routeText(leg: RouteLeg) {
  const label = routeMode.value === 'driving' ? '驾车' : '步行'
  const distance = leg.distance_m >= 1000 ? (leg.distance_m / 1000).toFixed(1) + ' 公里' : leg.distance_m + ' 米'
  const minutes = Math.max(1, Math.round(leg.duration_s / 60))
  return label + ' ' + distance + ' · 约 ' + minutes + ' 分钟'
}
function timelineFor(item: Schema['DayView']): TimelineEntry[] {
  const entries: TimelineEntry[] = []
  item.activities.forEach((activity, index) => {
    entries.push({ kind: 'activity', activity })
    const next = item.activities[index + 1]
    if (next && activity.place && next.place) {
      const leg = legBetween(item.day_index, activity.id, next.id)
      if (leg) entries.push({ kind: 'route', leg })
    }
  })
  return entries
}
</script>

<template>
  <p v-if="loading" class="skeleton" role="status">正在加载行程…</p>
  <div v-if="celebration" class="celebration no-print" role="status"><Check />行程已确认，祝旅途愉快！</div>
  <dialog ref="preview" class="preview" aria-label="照片预览">
    <button autofocus aria-label="关闭照片" @click="preview?.close()"><X /></button>
    <img v-if="photo.url" :src="photo.url" :alt="photo.title" referrerpolicy="no-referrer" @error="fallbackPhoto">
    <strong>{{ photo.title }}</strong>
  </dialog>
  <p v-if="error" role="alert" class="error">{{ error }} <button class="secondary" @click="load">刷新行程</button></p>
  <template v-if="detail && !loading">
    <TravelBackdrop journey :weather="selectedWeather?.day_weather" :city-code="detail.city_code" />
    <header class="trip-heading">
      <FlightLine class="route-art no-print" />
      <p class="kicker"><MapPin class="inline-icon" /> {{ cityName }} <span v-if="countdown"> · {{ countdown }}</span></p>
      <h1>{{ detail.title }}</h1>
      <p v-if="revision">{{ revision.request.start_date || '日期未定' }} · {{ revision.request.days }} 天 · {{ revision.request.people }} 人 · {{ statuses[revision.status] }}</p>
      <div class="row no-print">
        <TravelAlbum v-if="revision" :revision="revision" :routes="routes" :title="detail.title" />
        <TripSouvenir v-if="revision?.status === 'confirmed'" :itinerary="detail" :revision="revision" :city="cityName" />
        <RouterLink class="button secondary" to="/history">行程历史</RouterLink>
      </div>
    </header>
    <section v-if="revision" class="stats panel">
      <div>旅行天数<strong>{{ revision.request.days }} 天</strong></div>
      <div>景点数量<strong>{{ attractions }} 个</strong></div>
      <div>预计总费用<strong><AmountText :fen="revision.budget.total_fen" /></strong></div>
      <div>预计人均<strong><AmountText :fen="Math.round(revision.budget.total_fen/revision.request.people)" /></strong></div>
      <div>已核验{{ routeMode === 'driving' ? '驾车' : '步行' }}路段<strong>{{ distance }}</strong>
        <small v-if="routes?.unresolved_legs">另有 {{ routes.unresolved_legs }} 段未核验</small>
      </div>
    </section>
    <section class="panel summary">
      <p v-if="versionMessage" role="status" class="notice">{{ versionMessage }}</p>
      <label v-if="versions.length" class="no-print">行程版本
        <select :value="revision?.id ?? ''" :disabled="busy" @change="changeVersion(($event.target as HTMLSelectElement).value)">
          <option v-if="!revision" value="">选择版本</option>
          <option v-for="version in versions" :key="version.id" :value="version.id">版本 {{ version.revision_no }} · {{ statuses[version.status] }}{{ version.is_current ? '（当前）' : '' }}</option>
        </select>
      </label>
      <p v-if="!revision">当前没有可显示的版本。<RouterLink to="/plan/new">新建行程</RouterLink></p>
      <template v-else>
        <p>全体预算 {{ money(revision.request.budget_fen) }} · 已列费用占 {{ +(revision.budget.total_fen * 100 / revision.request.budget_fen).toFixed(1) }}%</p>
        <p v-if="revision.budget.total_fen > revision.request.budget_fen" class="notice">
          估算超出预算 {{ money(revision.budget.total_fen - revision.request.budget_fen) }}
        </p>
        <p v-if="revision.summary">{{ revision.summary }}</p>
        <p v-for="(warning, index) in revision.warnings" :key="index" class="notice">{{ typeof warning === 'string' ? warning : warning.message }}</p>
        <p v-if="!revision.evidence.some(item => item.source_type === 'guide')" class="notice">
          该城市暂无本地攻略。请核对已展示的联网资料和地图来源，费用和营业信息以实际情况为准。
        </p>
        <div v-if="revision.status === 'candidate'" class="row no-print">
          <p class="notice">这是候选版本，需确认后生效。</p>
          <button :disabled="busy || (revision.parent_revision_id ?? null) !== (detail.current_revision_id ?? null)" @click="confirm">{{ busy ? '处理中…' : '确认此版本' }}</button>
          <button class="secondary" :disabled="busy" @click="discard">{{ busy ? '处理中…' : '放弃版本' }}</button>
        </div>
        <RevisionDiff v-if="revision.edit_diff && parent" :before="parent" :after="revision" :locked="candidateLocks" />
        <p v-else-if="revision.edit_diff" class="notice">{{ parentError ? '基准版本暂不可用，请刷新重试。' : '正在加载原版本以比较修改…' }}</p>
      </template>
    </section>
    <div v-if="revision" class="trip-workbench">
      <nav class="work-nav panel no-print" aria-label="旅行工作台导航">
        <strong>行程导航</strong>
        <div class="row day-picker" aria-label="选择日期">
          <button v-for="item in revision.days" :key="item.day_index" :class="{ secondary: dayIndex !== item.day_index }" :aria-pressed="dayIndex === item.day_index" @click="dayIndex = item.day_index; scrollToSection('trip-schedule')">第 {{ item.day_index }} 天</button>
        </div>
        <div class="module-nav"><button class="secondary" @click="scrollToSection('trip-schedule')">每日安排</button><button class="secondary" @click="scrollToSection('trip-budget')">预算</button><button v-if="revision.evidence.length" class="secondary" @click="scrollToSection('trip-evidence')">资料来源</button><button v-if="current && revision.status==='confirmed'" class="secondary" @click="scrollToSection('trip-edit')">局部修改</button><button class="secondary" @click="scrollToSection('trip-share')">分享</button><button class="secondary" @click="scrollToSection('trip-export')">导出</button></div>
      </nav>
      <div class="trip-main">
    <section id="trip-schedule" class="panel">
      <div v-for="item in revision.days" :key="item.day_index" class="day-section" :class="{ 'day-hidden': item.day_index !== dayIndex }">
        <div class="row spread calendar">
          <h2>{{ item.date || '第 ' + item.day_index + ' 天' }}</h2>
          <button type="button" class="secondary no-print" @click="copyDay(item)">
            {{ copiedDay === item.day_index ? '已复制' : '复制当天行程' }}
          </button>
        </div>
        <p v-if="copyErrorDay === item.day_index" role="alert" class="error no-print">复制失败，请手动选择文本</p>
        <template v-if="item.day_index === dayIndex">
          <p v-if="selectedWeather"><component :is="weatherIcon(selectedWeather.day_weather)" class="weather inline-icon" /> 白天 {{ selectedWeather.day_weather }} · {{ selectedWeather.night_temp_c }}–{{ selectedWeather.day_temp_c }} ℃</p>
          <p v-else class="muted" role="status">
            {{ !item.date ? '填写出发日期后可查看预报。' : weatherStatus === 'loading' ? '正在读取天气…'
              : weatherStatus === 'failed' ? '天气服务暂时不可用。' : '该日期超出当前天气预报范围。' }}
          </p>
        </template>
        <div class="mode-switch row no-print">
          <button :class="{secondary:mobileMap}" :aria-pressed="!mobileMap" @click="mobileMap=false">每日行程</button>
          <button :class="{secondary:!mobileMap}" :aria-pressed="mobileMap" @click="mobileMap=true">地图路线</button>
        </div>
        <div class="workspace" :class="{mapOnly:mobileMap}">
        <aside v-if="item.day_index===dayIndex" class="no-print">
        <DayMap :transport="routeMode" :key="dayIndex" :day="item" v-model:selected="selectedPlace" :route="routes?.days.find(d=>d.day_index===dayIndex)" />
        <div v-if="item.day_index === dayIndex" class="row no-print">
          <span class="muted">路线方式</span>
          <button class="secondary" :aria-pressed="routeMode === 'driving'" @click="routeMode = 'driving'">驾车</button>
          <button class="secondary" :aria-pressed="routeMode === 'walking'" @click="routeMode = 'walking'">步行</button>
        </div>
        </aside>
        <div class="schedule">
        <div class="timeline">
          <div v-for="(entry, index) in timelineFor(item)" :key="index" class="timeline-row appear" :style="{'--i':Math.min(index,7)}">
            <template v-if="entry.kind === 'activity'">
              <div class="timeline-time">
                <template v-if="entry.activity.kind === 'stay'">入住</template>
                <template v-else-if="entry.activity.start_time">{{ entry.activity.start_time }}<span class="timeline-end" v-if="entry.activity.end_time">–{{ entry.activity.end_time }}</span></template>
                <template v-else>待定</template>
              </div>
              <div class="timeline-card" :data-kind="entry.activity.kind" @mouseenter="selectedPlace=entry.activity.id" @focusin="selectedPlace=entry.activity.id" @click="cardClick($event, entry.activity)" :class="{ 'timeline-card-selected': selectedPlace === entry.activity.id }">
                <div class="row spread">
                  <strong><component :is="({meal:Utensils,stay:Bed,attraction:Camera,free:Coffee})[entry.activity.kind]" class="inline-icon" /> {{ entry.activity.title }}</strong>
                  <span v-if="item.day_index===dayIndex && (lockedKeys.includes(entry.activity.activity_key) || candidateLocks.includes(entry.activity.activity_key))" class="badge appear no-print"><LockKeyhole class="inline-icon" /> 已锁定</span>
                  <span class="muted">{{ durationLabel(entry.activity) }}</span>
                </div>
                <p v-if="entry.activity.place?.name" class="muted">
                  {{ entry.activity.place.name }}<template v-if="entry.activity.place?.address"> · {{ entry.activity.place.address }}</template>
                </p>
                <button v-if="entry.activity.place" type="button" class="secondary no-print"
                  :aria-pressed="selectedPlace === entry.activity.id"
                  @click="locate(entry.activity.id)"><MapPin />在地图上查看</button>
                <div v-if="entry.activity.place?.photos.length" class="place-photos">
                  <button v-for="pic in entry.activity.place.photos.slice(0, 3)" :key="pic.url" type="button" @click="zoomPhoto(pic.url,pic.title || entry.activity.title)">
                    <img :src="pic.url" :alt="pic.title || entry.activity.title" loading="lazy" referrerpolicy="no-referrer" @error="fallbackPhoto">
                  </button>
                </div>
                <p v-if="activityCost(entry.activity)" class="muted">{{ activityCost(entry.activity) }}</p>
                <p v-if="entry.activity.transport_note" class="muted">{{ entry.activity.transport_note }}</p>
                <div class="row">
                  <span v-for="badge in badges(entry.activity)" :key="badge" class="badge" :class="'badge-' + badge">{{ sourceLabel(badge) }}</span>
                  <span v-if="!badges(entry.activity).length" class="badge badge-none">{{ hasRefs(entry.activity) ? '来源缺失' : '无来源' }}</span>
                </div>
                <details v-for="id in resolvedEvidence(entry.activity)" :key="id">
                  <summary>{{ evidence(id) ? sourceLabel(evidence(id)!.source_type) + ' · ' + (evidence(id)?.title || '来源详情') : '来源暂不可用' }}</summary>
                  <EvidenceSnippet :snippet="evidence(id)?.snippet" :source-type="evidence(id)?.source_type" />
                  <a v-if="safeLink(evidence(id)?.source_url)" :href="safeLink(evidence(id)?.source_url)" target="_blank" rel="noopener noreferrer">查看来源</a>
                </details>
              </div>
            </template>
            <template v-else>
              <div class="timeline-time"></div>
              <div class="timeline-route">{{ routeText(entry.leg) }}</div>
            </template>
          </div>
        </div>
        <h3>当日费用 · {{ revision.request.people }} 人 · {{ money(dayTotal(item.day_index)) }}</h3>
        <ul v-if="dayCosts(item.day_index).length" class="records"><li v-for="cost in dayCosts(item.day_index)" :key="cost.id">{{ categories[cost.category] }} · {{ money(cost.amount_fen) }} <span class="muted">{{ cost.basis }}</span><PriceSource :snapshot="cost.source_snapshot" /></li></ul>
        <p v-else class="muted">当天暂无费用明细。</p>
        <form id="trip-edit" v-if="item.day_index === dayIndex && current && revision.status === 'confirmed'" class="no-print" @submit.prevent="edit">
          <h2>修改第 {{ dayIndex }} 天</h2>
          <fieldset v-if="item.activities.length" class="activity-locks" :disabled="busy">
            <legend>锁定当天安排（勾选后 AI 不会改动这些活动）</legend>
            <label v-for="activity in item.activities" :key="activity.activity_key">
              <input v-model="lockedKeys" type="checkbox" :value="activity.activity_key"
                :disabled="lockedKeys.length >= 10 && !lockedKeys.includes(activity.activity_key)">
              <span>{{ activity.start_time && activity.end_time ? activity.start_time + ' – ' + activity.end_time : '入住' }}</span>
              {{ activity.title }}
            </label>
            <small v-if="item.activities.length > 10" class="muted">最多锁定 10 项，已选 {{ lockedKeys.length }} 项</small>
          </fieldset>
          <label>修改要求<textarea v-model="instruction" required maxlength="2000" rows="2" placeholder="例如：减少步行，下午安排室内活动"></textarea></label>
          <button :disabled="busy || !instruction.trim()">{{ busy ? '处理中…' : '生成修改候选' }}</button>
          <button v-if="replanRequired" type="button" class="secondary" @click="replan">用当前需求新建行程</button>
        </form>
        </div>
        </div>
      </div>
    </section>
    <section id="trip-budget" v-reveal class="panel reveal budget">
      <div v-if="revision.request.budget_fen>0" class="usage" tabindex="0" :title="money(revision.budget.total_fen)+' / '+money(revision.request.budget_fen)" :style="{'--used':Math.min(100,100*revision.budget.total_fen/revision.request.budget_fen)+'%'}">
        <span>预算使用<br>{{ +(100*revision.budget.total_fen/revision.request.budget_fen).toFixed(1) }}%</span>
      </div>
      <h2>预算一览 · {{ revision.request.people }} 人</h2>
      <p class="budget-total">预计总费用 <strong><AmountText :fen="revision.budget.total_fen" /></strong> / 预算 {{ money(revision.request.budget_fen) }}</p>
      <p :class="revision.budget.total_fen>revision.request.budget_fen ? 'error' : 'muted'">
        {{ revision.budget.total_fen>revision.request.budget_fen ? '超出预算' : '预算剩余' }}
        {{ money(Math.abs(revision.budget.total_fen-revision.request.budget_fen)) }}
      </p>
      <h3>按类别</h3>
      <div v-for="row in categoryRows" :key="row.category" class="budget-bar-row" tabindex="0">
        <span>{{ categories[row.category] }}</span>
        <span class="budget-bar"><span :style="{ width: (row.ratio * 100).toFixed(1) + '%' }"></span></span>
        <span class="budget-bar-amount"><AmountText :fen="row.amount_fen" /></span>
        <span class="budget-bar-share">{{ (row.ratio * 100).toFixed(1) }}%</span>
      </div>
      <p v-if="!categoryRows.length" class="muted">暂无数据</p>
      <h3>按天</h3>
      <div v-if="dayColumns.length" class="budget-columns">
        <div v-for="column in dayColumns" :key="column.day_index" class="budget-column">
          <div class="budget-column-track">
            <span class="budget-column-bar" :style="{ height: (column.ratio * 100).toFixed(1) + '%' }" aria-hidden="true"></span>
          </div>
          <strong class="budget-column-amount"><AmountText :fen="column.amount_fen" /></strong>
          <span class="muted">第 {{ column.day_index }} 天</span>
        </div>
      </div>
    </section>
    <section id="trip-evidence" v-if="revision.evidence.length" class="panel">
      <h2>资料来源</h2>
      <div v-for="group in evidenceGroups" :key="group.type">
        <h3>{{ group.label }}（{{ group.items.length }}）</h3>
        <ul class="records">
          <li v-for="item in group.items" :key="item.id">
            <details><summary>{{ item.title || '来源详情' }}</summary>
            <EvidenceSnippet :snippet="item.snippet" :source-type="item.source_type" />
            <a v-if="safeLink(item.source_url)" :href="safeLink(item.source_url)" target="_blank" rel="noopener noreferrer">查看来源</a></details>
          </li>
        </ul>
      </div>
    </section>
    <section id="trip-share" class="panel no-print">
      <div class="row spread">
        <h2>分享</h2>
        <button v-if="revision.status === 'confirmed'" :disabled="busy" @click="createShare">创建分享链接</button>
      </div>
      <p class="muted">链接有效期为 7 天，收到链接的人无需登录即可查看该版本的行程。撤销后立即失效。</p>
      <p v-if="shareMessage" role="status">{{ shareMessage }}</p>
      <p v-if="sharesError" class="error" role="alert">{{ sharesError }}</p>
      <div v-if="createdShare && !shares.some(item => item.share_id === createdShare?.share_id)">
        <p class="muted">有效期至 {{ dateTime(createdShare.expires_at) }}</p>
        <input :value="absoluteShareLink(createdShare.path)" readonly aria-label="新分享链接" @focus="($event.target as HTMLInputElement).select()">
        <div class="row"><button class="secondary" @click="copyShare(createdShare.path)">复制链接</button><button class="secondary" :disabled="busy" @click="revokeShare(createdShare.share_id)">撤销</button></div>
      </div>
      <p v-if="!shares.length && !createdShare && !sharesError" class="muted">暂无分享记录。</p>
      <ul v-if="shares.length" class="records">
        <li v-for="item in shares" :key="item.share_id">
          <p>{{ shareStatuses[item.status] }} · 版本 {{ versions.find(version => version.id === item.revision_id)?.revision_no ?? '历史' }} · 有效期至 {{ dateTime(item.expires_at) }}</p>
          <template v-if="item.status === 'active' && item.path">
            <input :value="absoluteShareLink(item.path)" readonly aria-label="分享链接" @focus="($event.target as HTMLInputElement).select()">
            <div class="row">
              <button class="secondary" @click="copyShare(item.path)">复制链接</button>
              <button class="secondary" :disabled="busy" @click="revokeShare(item.share_id)">撤销</button>
            </div>
          </template>
        </li>
      </ul>
    </section>
    <section id="trip-export" class="panel no-print">
      <div class="row spread"><h2>导出</h2>
        <div class="row">
          <button class="secondary" @click="printPage">打印预览</button>
          <button class="secondary" v-if="revision.status === 'confirmed'" :disabled="busy" @click="exportFile('markdown')"><FileText class="inline-icon" /> 导出 Markdown</button>
          <button v-if="revision.status === 'confirmed'" :disabled="busy" @click="exportFile('pdf')"><FileDown class="inline-icon" />{{ busy ? '处理中…' : '导出 PDF' }}</button>
          <button class="secondary" v-if="revision.status === 'confirmed'" :disabled="busy" @click="exportFile('ics')"><CalendarDays class="inline-icon" /> 导出日历(.ics)</button>
        </div>
      </div>
      <p class="muted">Markdown、PDF 与日历文件均由服务端生成；PDF 使用内置中文字体，日历（.ics）需要填写出发日期，下载后可导入日历应用。</p>
      <p v-if="exportsError" class="error">{{ exportsError }}</p>
      <p v-if="downloadError" class="error" role="alert">{{ downloadError }}</p>
      <p v-else-if="!exports.length" class="muted">暂无导出记录。</p>
      <ul v-else class="records"><li v-for="item in exports" :key="item.export_id">
        {{ exportStatuses[item.status] }} · {{ exportFormats[item.format] }} · 有效期至 {{ dateTime(item.expires_at) }}
        <button v-if="item.status === 'ready'" class="secondary" :disabled="downloading" @click="download(item.export_id, item.format)">下载 {{ exportFormats[item.format] }}</button>
      </li></ul>
    </section>
      </div>
    </div>
  </template>
</template>

<style scoped>
.activity-locks { min-width: 0; margin: 1.25rem 0; padding: .5rem 1rem; border: 1px solid var(--color-border); border-radius: var(--radius-sm); }
.activity-locks legend { font-weight: 600; }
.activity-locks label { display: grid; grid-template-columns: auto auto 1fr; align-items: center; gap: .6rem; font-weight: 400; cursor: pointer; }
.activity-locks input { width: 1rem; height: 1rem; margin: 0; accent-color: var(--color-primary); }
.activity-locks span { color: var(--color-primary); font-variant-numeric: tabular-nums; font-size: .9rem; }
@media screen {
  :global(main:has(.trip-heading)) {isolation:isolate;max-width:1480px}
  .trip-heading {position:relative;color:white;text-shadow:0 2px 12px #00234799;padding:clamp(20px,4vh,60px) 0}
  .trip-heading h1 {color:inherit;font-size:clamp(28px,3.2vw,52px);line-height:1.25;margin:12px 0}
  .route-art {position:absolute;right:3%;top:50%;transform:translateY(-50%);width:27%}
  .trip-heading .row {margin-top:20px;text-shadow:none}
}
@media screen and (min-width:960px) {
  .trip-heading {padding-right:32%}
}
@media(max-width:959px) {.route-art {display:none}}
.trip-heading .button,.trip-heading :deep(button.secondary) {background:var(--surface);color:var(--color-secondary-text)}
.stats {display:grid;grid-template-columns:repeat(5,minmax(0,1fr));padding:20px 12px;text-align:center;gap:14px;font-size:14px;color:var(--color-muted)}
.stats strong {display:block;font-size:clamp(18px,1.5vw,24px);color:var(--color-text)}
.stats div:nth-child(3) strong {color:var(--teal)}
.summary>label {display:flex;align-items:center;gap:14px;margin-top:0}
.summary select {max-width:60%;width:auto}
.day-picker {flex-wrap:nowrap;overflow:auto;padding:5px}
.day-picker button {flex:none}
.workspace {display:grid;grid-template-columns:minmax(0,1.18fr) minmax(0,1fr);align-items:start;gap:30px}
.schedule {grid-column:1;grid-row:1;min-width:0}
aside {position:sticky;top:calc(var(--bar) + 10px);grid-column:2;max-height:calc(100dvh - var(--bar) - 28px);overflow:auto;padding:5px}
aside>.row {margin-top:12px}
aside button[aria-pressed=true],.timeline-card button[aria-pressed=true] {color:white;background:#006ac8}
.mode-switch {display:none}
.calendar {margin-top:10px}
.calendar h2 {margin:0;font-size:clamp(16px,2vw,21px)}
.calendar button {font-size:14px;padding-inline:10px}
.day-section:not(.day-hidden) {animation:rise .25s ease-out}
.budget-column-track {display:flex;align-items:flex-end;justify-content:center;width:100%;height:7rem}
.budget-columns {align-items:stretch;height:auto}
.budget-column {height:auto;min-width:0}
.budget-column-amount {overflow-wrap:anywhere}
.place-photos {display:flex;gap:8px;flex-wrap:wrap;margin-block:10px}
.place-photos img {width:112px;height:78px;object-fit:cover}
.timeline-card {position:relative;transition:box-shadow .25s}
.timeline-card:has(button):hover {cursor:pointer;box-shadow:var(--shadow)}
.timeline-card-selected {outline:2px solid var(--color-primary)!important}
.timeline-card button {font-size:14px;min-height:36px}
.timeline-row {--time-width:5.6rem;grid-template-columns:5.6rem minmax(0,1fr);gap:18px}
.timeline-time {font-size:14px;white-space:normal}
.timeline-end {display:block}
.place-photos button {padding:0;overflow:hidden;border:none}
.place-photos img {transition:transform .4s}
.place-photos button:hover img {transform:scale(1.08)}
.preview {padding:16px}
.preview img {display:block;max-width:83vw;max-height:78vh;object-fit:contain}
.preview button {position:absolute;right:20px;top:20px;padding:8px}
.weather {color:#f28d29;animation:breathe 3s infinite}
.activity-locks label {padding:7px;border-radius:9px;transition:background .25s}
.activity-locks label:has(:checked) {background:var(--color-primary-soft);color:var(--teal)}
.budget-bar {background:var(--color-primary-soft)}
.budget-bar>span,.budget-column-bar {transform-origin:left;background:linear-gradient(90deg,#087ef5,#00bfa6);transition:transform .75s ease-out}
.budget-column-bar {transform-origin:bottom;background:linear-gradient(#00bfa6,#087ef5)}
.waiting .budget-bar>span {transform:scaleX(0)}
.waiting .budget-column-bar {transform:scaleY(0)}
.celebration {display:flex;gap:10px;position:fixed;top:13%;left:50%;translate:-50% 0;z-index:1100;background:#00776f;color:white;padding:15px 20px;border-radius:40px;animation:rise .4s,celebrate 1s ease-out;white-space:nowrap}
@keyframes celebrate {from {box-shadow:0 0 0 0 #ffb657bb}to {box-shadow:0 0 0 40px transparent}}
@media(max-width:850px) {
  .mode-switch {display:flex;margin-block:12px}
  .stats {grid-template-columns:repeat(2,minmax(0,1fr))}
  .stats div:last-child {grid-column:1/-1}
  .workspace {display:block}
  .workspace:not(.mapOnly) aside,.mapOnly .schedule {display:none}
  aside {position:static;max-height:none}
}
@media(max-width:560px) {
 .timeline-row {--time-width:3rem;grid-template-columns:3rem minmax(0,1fr);gap:12px}
 .timeline-time {font-size:12px}
 .timeline-card {font-size:14px;padding:10px}
 .place-photos img {width:75px;height:55px}
 .activity-locks label {grid-template-columns:auto 1fr;font-size:14px}
 .budget-columns {gap:4px;font-size:12px}
 .budget-column-amount {font-size:11px}
}
@media print {
  .workspace,.workspace .schedule {display:block!important}
  .stats {grid-template-columns:repeat(5,minmax(0,1fr))}
  .stats div:last-child {grid-column:auto}
  .stats strong {font-size:15px}
  .budget-bar>span,.budget-column-bar {transform:none!important}
  .mapOnly .schedule {display:block!important}
}
.usage{float:right;padding:7px;border-radius:50%;background:conic-gradient(#00aba3 var(--used),#709fc537 0);margin:0 0 14px 10px}
.usage span{display:grid;place-content:center;border-radius:50%;background:var(--surface);width:82px;height:82px;text-align:center;font-size:14px;font-weight:700}
.usage~.budget-bar-row{clear:both}
.budget-bar-row:is(:hover,:focus),.records details[open]{background:#00afbd12}
.records summary{cursor:pointer;font-weight:700;padding:12px 0}
.panel:has(> .row.spread h2){border-left:5px solid #15afa9;background:linear-gradient(120deg,#28cbcb16,transparent),var(--surface)}
.trip-workbench{display:grid;grid-template-columns:175px minmax(0,1fr);gap:18px;align-items:start}.trip-main{min-width:0}
.work-nav{position:sticky;top:calc(var(--bar) + 12px);display:grid;gap:12px;padding:14px;border-radius:18px;z-index:8}
.work-nav .day-picker,.module-nav{display:grid;gap:7px;padding:0}.work-nav button{min-height:38px;text-align:left}
.timeline-card[data-kind=attraction]{border-left:4px solid #1b95b1}.timeline-card[data-kind=meal]{border-left:4px solid #dc8a43}.timeline-card[data-kind=stay]{border-left:4px solid #8e71c8}.timeline-card[data-kind=free]{border-left:4px solid #3b9d85}
.timeline-card .badge:has(svg){color:#ad822e;background:#d8b25922;border:1px solid #c9a34966}
@media(max-width:1100px){.trip-workbench{display:block}.work-nav{padding:8px;gap:5px;top:var(--bar);margin-bottom:11px}.work-nav>strong{display:none}.work-nav .day-picker,.module-nav{display:flex;overflow-x:auto;flex-wrap:nowrap}.work-nav button{white-space:nowrap;flex:none;padding:7px 10px;font-size:13px}}
@media print{.trip-workbench{display:block}.work-nav{display:none}}
</style>
