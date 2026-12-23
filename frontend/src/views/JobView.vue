<script setup lang="ts">
import { Check, CircleCheck, CloudSun } from '@lucide/vue'
import { cityInfo, loadCityDirectory, scenery } from '../journey'
import TravelPreview from '../components/TravelPreview.vue'
import FlightLine from '../components/FlightLine.vue'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError, downloadExport, errorText, submission, type Schema } from '../api/client'
import { planForm, readDraft, saveDraft, saveEditDraft, saveJobPreview, type JobPreviewTicket } from '../drafts'

const route = useRoute(), router = useRouter()
const cityCode = readDraft<string>('destination:' + route.params.id)
const city = computed(() => cityInfo(cityCode))
void loadCityDirectory()
const path = '/jobs/' + encodeURIComponent(String(route.params.id))
const job = ref<Schema['JobView']>(), error = ref(''), cancelling = ref(false)
const retrying = ref(false), enqueue = submission()
const retryInput = computed(() => job.value?.retry_input)
const queuedSince = ref<number>()
const waitedWhileQueued = ref(false)
const downloading = ref(false), downloadError = ref('')
const terminal = computed(() => ['succeeded', 'failed', 'cancelled'].includes(job.value?.status ?? ''))
const showPreview = computed(() => (!terminal.value || arriving.value) && (job.value?.type === 'generate' || job.value?.type === 'edit'))
const labels = { queued: '等待执行', running: '处理中', succeeded: '已完成', failed: '任务失败', cancelled: '已取消' }
const phases = [
  ['queued','等待执行'], ['retrieve_or_candidates','检索攻略、联网资料与地点'], ['generate','AI 规划行程'],
  ['validate','校验结构与预算'], ['persist','保存行程'],
]
const steps = computed(() => job.value?.type === 'export'
  ? [['queued','等待执行'], ['render','渲染导出文件']]
  : job.value?.type === 'edit'
    ? phases.map(([key,title]) => [key, key === 'generate' ? 'AI 调整当天行程' : key === 'persist' ? '保存修改候选' : title])
    : phases)
const currentStep = computed(() => steps.value.findIndex(([key]) => key === job.value?.stage))
const phaseText = computed(() => {
  const hint = job.value?.progress_hint?.replace(/^自动重试 · /, '')
  if (job.value?.type === 'edit' && hint === '生成行程') return '正在调整指定日期'
  return hint || steps.value[currentStep.value]?.[1] || '正在处理'
})
const requeued = ref(false)
const reconnecting = ref(false)
let failures = 0
const arriving = ref(false)
let arrivalTimer: ReturnType<typeof setTimeout> | undefined
let onlineHandler: (() => void) | undefined
const controller = new AbortController()
let timer: ReturnType<typeof setTimeout> | undefined
let epoch = 0
const elapsedSeconds = ref<number>()
const activeCreatedAt = computed(() => terminal.value ? undefined : job.value?.created_at)
watch(activeCreatedAt, (createdAt, _, onCleanup) => {
  elapsedSeconds.value = undefined
  if (!createdAt) return
  const started = Date.parse(createdAt)
  if (!Number.isFinite(started)) return

  function updateElapsed() {
    elapsedSeconds.value = Math.max(0, Math.floor((Date.now() - started) / 1000))
  }

  updateElapsed()
  const elapsedTimer = setInterval(updateElapsed, 1000)
  onCleanup(() => clearInterval(elapsedTimer))
})
async function poll() {
  const current = ++epoch
  clearTimeout(timer)
  error.value = ''
  try {
    const latest = await api<Schema['JobView']>(path, { signal: controller.signal })
    if (current !== epoch || controller.signal.aborted) return
    if (job.value?.status === 'running' && latest.type !== 'export' &&
        (latest.status === 'queued' || (latest.status === 'running' && phases.findIndex(([s]) => s === latest.stage) < currentStep.value))) {
      requeued.value = true
    }
    if (latest.progress_hint?.startsWith('自动重试')) requeued.value = true
    job.value = latest
    failures = 0
    reconnecting.value = false
    if (latest.status === 'queued' && latest.stage === 'queued') {
      const createdAt = Date.parse(latest.created_at)
      queuedSince.value ??= Number.isFinite(createdAt) ? Math.min(createdAt, Date.now()) : Date.now()
      waitedWhileQueued.value = Date.now() - queuedSince.value >= 10_000
    } else {
      queuedSince.value = undefined
      waitedWhileQueued.value = false
    }
    if (latest.status === 'succeeded' && (latest.result?.variants?.length || latest.result?.itinerary_id && latest.result.revision_id)) {
      const result = latest.result
      if (latest.type === 'edit' && result.revision_id) {
        const keys = readDraft<string[]>('job-locks:' + route.params.id)
        if (keys) saveDraft('candidate-locks:' + result.revision_id, keys)
      }
      arriving.value = true
      clearTimeout(arrivalTimer)
      arrivalTimer = setTimeout(() => {
        if (current !== epoch || controller.signal.aborted) return
        if (result.variants?.length) void router.replace('/compare/' + encodeURIComponent(String(route.params.id)))
        else void router.replace({ path: '/itineraries/' + result.itinerary_id, query: { revision: result.revision_id } })
      }, document.documentElement.dataset.motion === '节能' ? 0 : 550)
    } else if (!terminal.value) timer = setTimeout(poll, 2000)
  } catch (e) {
    if (current !== epoch || controller.signal.aborted) return
    error.value = errorText(e)
    if (!terminal.value && (!(e instanceof ApiError) || e.status === 0 || e.status === 429 || e.status >= 500)) {
      reconnecting.value = true
      failures++
      timer = setTimeout(poll, Math.min(15000, 2000 * failures))
    } else reconnecting.value = false
  }
}
async function cancel() {
  if (cancelling.value) return
  cancelling.value = true
  clearTimeout(timer)
  ++epoch
  try { await api(path + '/cancel', { method: 'POST', csrf: true }); await poll() }
  catch (e) {
    if (e instanceof ApiError && e.status === 409) await poll()
    else {
      error.value = errorText(e)
      timer = setTimeout(poll, 2000)
    }
  } finally { cancelling.value = false }
}
onMounted(() => {
  void poll()
  onlineHandler = () => { if (!terminal.value && !cancelling.value && reconnecting.value) void poll() }
  window.addEventListener('online', onlineHandler)
})
onUnmounted(() => {
  controller.abort()
  clearTimeout(timer)
  clearTimeout(arrivalTimer)
  if (onlineHandler) window.removeEventListener('online', onlineHandler)
})
async function download() {
  const exportId = job.value?.result?.export_id
  if (!exportId) return
  downloading.value = true
  downloadError.value = ''
  try { await downloadExport(exportId) }
  catch (e) { downloadError.value = errorText(e) }
  finally { downloading.value = false }
}

async function retry() {
  const input = retryInput.value
  if (!input || retrying.value) return
  retrying.value = true
  error.value = ''
  try {
    const base = 'itinerary_id' in input ? '/itineraries/' + encodeURIComponent(input.itinerary_id) : '/itineraries'
    const id = 'request' in input ? await enqueue(base + '/generate', input)
      : 'edit' in input ? await enqueue(base + '/edits', input.edit)
      : await enqueue(base + '/exports', input.export)
    if ('request' in input) saveDraft('plan-job:' + id, readDraft<string>('plan-job:' + job.value?.job_id))
    if ('request' in input) {
      saveJobPreview(id, input.request, {count: input.alternatives ?? 1})
    } else if ('edit' in input) {
      saveDraft('job-locks:' + id, input.edit.locked_activity_keys ?? [])
      const oldTicket = readDraft<JobPreviewTicket>('ticket:' + route.params.id)
      if (oldTicket && cityCode) {
        saveDraft('destination:' + id, cityCode)
        saveDraft('ticket:' + id, {...oldTicket, editDay: input.edit.scope.day_index})
      }
    }
    await router.replace('/jobs/' + id)
  } catch (e) { error.value = errorText(e) }
  finally { retrying.value = false }
}

async function editInput() {
  const input = retryInput.value
  if (!input) return
  if ('request' in input) {
    saveDraft('plan', { pending: true, form: planForm(input.request), text: readDraft<string>('plan-job:' + job.value?.job_id) ?? '' })
    await router.push('/plan/new')
  } else if ('edit' in input) {
    try {
      const path = '/itineraries/' + input.itinerary_id
      const overview = await api<Schema['ItineraryDetail']>(path)
      const revision = overview.current_revision_id ?? input.edit.base_revision_id
      saveEditDraft(input.itinerary_id, {
        revision, day: input.edit.scope.day_index, instruction: input.edit.instruction,
        lockedKeys: revision === input.edit.base_revision_id ? input.edit.locked_activity_keys : undefined,
      })
      await router.push({ path, query: { revision } })
    } catch (e) { error.value = errorText(e) }
  } else {
    await router.push({ path: '/itineraries/' + input.itinerary_id, query: { revision: input.export.revision_id } })
  }
}

async function replan() {
  const input = retryInput.value
  if (!input || !('edit' in input)) return
  try {
    const overview = await api<Schema['ItineraryDetail']>('/itineraries/' + input.itinerary_id)
    saveDraft('plan', { pending: true, form: planForm(overview.request ?? undefined), text: input.edit.instruction })
    await router.push('/plan/new')
  } catch (e) { error.value = errorText(e) }
}
</script>

<template>
  <section class="journey" :class="{arriving}">
    <div class="sky" aria-hidden="true">
      <img v-if="city" class="horizon" :src="scenery(city.code)" alt="">
    </div>
    <div v-if="!terminal" class="atmosphere" aria-hidden="true"><i v-for="i in 9" :key="i" :style="{ '--n': i, '--y': (i*19)%83 + '%' }" /></div>
    <div class="boarding" :class="{'has-preview':showPreview}">
    <header class="takeoff">
      <div v-if="city" class="porthole">
        <img :src="scenery(city.code)" alt="">
        <div>{{ city.name }}<small v-if="city.point">{{ city.point[1] }}° N · {{ city.point[0] }}° E</small></div>
      </div>
      <FlightLine v-if="!terminal || arriving" class="fly" :progress="arriving ? 1 : Math.max(0,currentStep)/(steps.length-1)" />
      <p class="kicker"><CircleCheck v-if="job?.status === 'succeeded'" class="inline-icon" /><CloudSun v-else class="inline-icon" />
        {{ job?.type === 'export' ? '行程导出' : job?.type === 'edit' ? '局部调整' : '智能旅行规划' }}
      </p>
      <h1>{{ job?.status === 'running' ? (job.type === 'export' ? '正在制作导出文件' : job.type === 'edit' ? '正在为你调整行程' : '正在为你规划旅程') : job ? labels[job.status] : '任务进度' }}</h1>
      <p v-if="!terminal && elapsedSeconds !== undefined" class="elapsed">已用 {{ elapsedSeconds }} 秒</p>
    </header>
    <TravelPreview v-if="showPreview && job" :id="String(route.params.id)" :code="cityCode" :editing="job.type === 'edit'" />
    <div class="panel">
      <ol v-if="job && (!terminal || job.status === 'succeeded')">
        <li v-for="([key,title],i) in steps" :key="key"
          :class="{ done: terminal || i < currentStep, active: !terminal && i === currentStep }"
          :aria-current="!terminal && i === currentStep ? 'step' : undefined">
          <span><Check v-if="terminal || i < currentStep" :size="17"/><template v-else>{{ i+1 }}</template></span>{{ title }}
        </li>
      </ol>
      <p v-if="requeued && !terminal" class="notice" role="status">任务正在自动重试，无需再次提交。</p>
    <p v-if="!job && !error" role="status">正在读取任务…</p>
    <p v-if="job && !terminal" class="phase-status" role="status"><span class="signal-dot"></span>{{ phaseText }}</p>

    <div v-if="job && !terminal" class="shine"></div>
    <p v-if="waitedWhileQueued && !requeued" class="notice" role="status">任务已排队但尚未开始执行，请确认后台 Worker 已启动。</p>
    <p v-if="job?.error" role="alert" class="error">{{ errorText(new ApiError(0, job.error.code, job.error.message)) }}</p>
    <p v-if="reconnecting" class="notice" role="status">连接暂时中断，正在重新连接原任务…</p>
    <p v-if="error" role="alert" class="error">{{ error }} <button class="secondary" :disabled="cancelling" @click="poll">刷新状态</button></p>
    <p v-if="arriving" role="status" class="arrival"><CircleCheck class="inline-icon"/> 已抵达，正在打开行程。</p>
    <button v-if="job?.status === 'succeeded' && job.result?.export_id" :disabled="downloading" @click="download">{{ downloading ? '正在下载…' : '下载导出文件' }}</button>
    <p v-if="downloadError" role="alert" class="error">{{ downloadError }}</p>
    <button v-if="job && !terminal" class="secondary" :disabled="cancelling" @click="cancel">{{ cancelling ? '处理中…' : '取消任务' }}</button>
    <div v-if="retryInput" class="row">
      <button v-if="job?.error?.code !== 'REPLAN_REQUIRED'" :disabled="retrying" @click="retry">{{ retrying ? '正在提交…' : '重试任务' }}</button>
      <button class="secondary" :disabled="retrying" @click="editInput">{{ job?.type === 'export' ? '返回行程' : '返回编辑' }}</button>
      <button v-if="job?.error?.code === 'REPLAN_REQUIRED'" class="secondary" @click="replan">用当前需求新建行程</button>
    </div>
    <div class="row links"><RouterLink to="/plan/new">返回新建行程</RouterLink><RouterLink to="/history">行程历史</RouterLink></div>
    </div>
    </div>
  </section>
</template>
<style scoped>
:global(main:has(.journey)) {max-width:none;padding:0}
.journey {position:relative;isolation:isolate;overflow:hidden;display:grid;place-items:center;min-height:calc(100svh - var(--bar));padding:4vh 5vw 8vh;background:#075888}
.sky,.sky::after,.journey::before {position:absolute;inset:0;content:"";z-index:-1}
.sky {background:url(/scenery/clouds.webp) center/cover;animation:drift 36s ease-in-out alternate infinite;inset:-5%;z-index:-2}
.sky::before {content:'';position:absolute;inset:-15%;background:radial-gradient(ellipse 19% 10% at 24% 42%,#fff9,transparent),radial-gradient(ellipse 28% 8% at 78% 32%,#fff8,transparent);animation:jet-cloud 12s ease-in-out alternate infinite;z-index:1}
[data-theme=night] .sky::before{opacity:.21}
@keyframes jet-cloud{from{transform:translateX(-16%)}to{transform:translateX(19%)}}
.sky::after {background:url(/scenery/moon.webp) center/cover;opacity:0;transition:opacity .65s}
[data-theme=night] .sky::after {opacity:1}
.horizon {position:absolute;bottom:0;right:0;width:100%;height:64%;object-fit:cover;object-position:50% 72%;
  mask-image:linear-gradient(transparent,#000a 50%,#000);transition:opacity .6s,filter .6s}
[data-theme=night] .horizon {opacity:.5;filter:brightness(.52) saturate(.75)}
[data-theme=night] .porthole img {filter:brightness(.82)}
.journey::before {background:linear-gradient(110deg,#032e58a3,transparent 76%),linear-gradient(0deg,#05396360,transparent)}
.boarding {width:min(100%,clamp(980px,62vw,1370px));min-width:0}
.takeoff {position:relative;padding:3% 3%;margin-bottom:18px;color:white;text-shadow:0 2px 14px #00213f73}
.takeoff h1 {font-size:clamp(32px,3.25vw,66px);margin:18px 0;letter-spacing:.025em;color:white}
.kicker {font-weight:700;letter-spacing:.14em}
.elapsed {font-variant-numeric:tabular-nums;font-size:18px}
.porthole {position:absolute;right:4%;top:0;height:90%;aspect-ratio:.82;border-radius:100px;overflow:hidden;border:6px solid #ecfcffbc;
box-shadow:0 0 0 6px #edf9ff40,0 18px 48px #00254955}
.porthole img {height:100%;width:100%;object-fit:cover}
.porthole div {position:absolute;inset:0;display:flex;flex-direction:column;justify-content:end;align-items:center;padding-bottom:20%;font-size:1.5rem;font-weight:bold;background:linear-gradient(transparent 35%,#021d3dda);box-shadow:inset 0 4px 18px #02244980;border-radius:inherit}
.porthole small {font:500 12px/2 sans-serif;letter-spacing:.06em}
.fly {position:absolute;top:31%;right:28%;width:22%}
.fly:first-child {right:7%;width:36%}
.panel {text-align:center;background:#ffffffed;border:1px solid #ffffffb0;backdrop-filter:blur(24px);padding:clamp(24px,3vw,58px) 4% 30px;border-radius:30px;box-shadow:0 22px 80px #03234547}
[data-theme=night] .journey .panel {background:linear-gradient(120deg,#0b304bd9,#071a33e0);border-color:#b4eeff50}
ol {display:flex;list-style:none;padding:0;margin:0 0 34px}
li {position:relative;flex:1;color:var(--color-muted);font-size:clamp(14px,1vw,18px)}
li span {display:grid;place-items:center;border:1px solid var(--color-secondary-border);background:var(--wash);width:46px;height:46px;border-radius:50%;margin:0 auto 16px}
li:not(:first-child)::before {content:"";position:absolute;right:calc(50% + 23px);width:calc(100% - 46px);top:22px;border-top:2px dashed var(--color-secondary-border)}
li.done,li.active {color:var(--teal);font-weight:bold}
li.done::before,li.active::before {border-color:var(--teal);border-top-style:solid}
.done span,.active span {background:#00827c;border:none;color:white}
.done span {animation:check .42s ease-out}
.active span {background:#0775dd;animation:signal 2s infinite}
.row {justify-content:center;flex-wrap:wrap}
.links {margin-top:24px;gap:28px;font-size:.93rem}
.shine {height:3px;border-radius:10px;width:min(60%,460px);margin:16px auto 24px;background:linear-gradient(90deg,transparent,#16bfcc,transparent) center / 50% 100% no-repeat var(--color-primary-soft);animation:beam 2.6s ease-in-out infinite alternate}
@keyframes signal {0%,100% {box-shadow:0 0 0 5px #199dff29}50% {box-shadow:0 0 0 12px #199dff24,0 0 32px #199dff96}}
@keyframes beam {from {background-position:-90%}to {background-position:190%}}
@keyframes check {from {transform:scale(.65)}60% {transform:scale(1.15)}}
@keyframes drift {from {transform:translateX(-3%)}to {transform:translateX(3%) scale(1.05)}}
@media(max-width:960px){
  .fly {right:33%;width:19%;top:10%}
  .takeoff {padding:36px 0}
  .porthole {height:min(30vw,220px)}
  .takeoff h1 {font-size:4vw}
}
@media(max-width:640px){
  .journey {padding:28px 4vw}
  .takeoff {padding:15px 0 22px}
  .takeoff h1 {font-size:clamp(20px,5.65vw,32px)}
  .porthole {right:1%;height:35vw;border-width:3px}
  .porthole div {font-size:1rem}
  .porthole small {font-size:9px;letter-spacing:0}
  .fly,.fly:first-child {top:0;right:34%;width:20%}
  .panel {padding:24px 16px}
  ol {flex-direction:column;gap:16px;margin:0 auto 18px;width:max-content}
  li {display:flex;align-items:center;gap:18px}
  li span {width:32px;height:32px;margin:0}
  li:not(:first-child)::before {left:15px;top:-16px;height:16px;width:0;border-top:0;border-left:2px solid}
}
/* 分屏旅行体验：左侧电影式风景，右侧真实进度。 */
.atmosphere {position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:-1}
.atmosphere i {position:absolute;left:calc(var(--n)*11%);top:var(--y);width:4px;height:4px;border-radius:50%;background:#d5fbff;box-shadow:0 0 18px 4px #50deff80;animation:mote calc(5s + var(--n)*.5s) ease-in-out infinite alternate;animation-delay:calc(var(--n)*-.7s)}
@keyframes mote {from{opacity:.2;transform:translate(-20px,15px)}to{opacity:.8;transform:translate(42px,-45px)}}
.boarding.has-preview {width:min(100%,1320px);display:grid;grid-template-columns:minmax(0,1.55fr) minmax(300px,.85fr);gap:22px;align-items:stretch}
.has-preview .takeoff {grid-column:1/-1;margin:0;padding:20px 2% 32px;min-height:188px}
.has-preview .panel {min-width:0;padding:26px 24px;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;background:linear-gradient(145deg,#ffffffef,#e6f8ffdc);border-color:#ffffffad}
[data-theme=night] .has-preview .panel {background:linear-gradient(135deg,#0b304be8,#071a33ec);border-color:#b5eeff60}
.has-preview ol {width:100%;flex-direction:column;align-items:flex-start;gap:15px;margin:0 0 14px;padding-left:12px}
.has-preview li {display:flex;align-items:center;gap:12px;text-align:left;position:relative}
.has-preview li span {width:34px;height:34px;margin:0;flex-shrink:0}
.has-preview li:not(:first-child)::before {left:16px;right:auto;top:-15px;height:15px;width:0;border-top:0;border-left:2px dashed var(--color-secondary-border)}
.has-preview li.done::before,.has-preview li.active::before {border-left-style:solid;border-left-color:var(--teal)}
.phase-status {display:flex;gap:8px;align-items:center;font-weight:650}
.signal-dot {width:9px;height:9px;border-radius:50%;background:#13bcae;box-shadow:0 0 10px #21e4d6;animation:signal 2s infinite}
.has-preview .shine {margin:10px auto 16px;width:95%}
.has-preview .links {margin-top:13px;gap:18px}
@media(max-width:1100px){.boarding.has-preview {grid-template-columns:1fr}.has-preview .takeoff {min-height:165px}}
@media(max-width:640px){.boarding.has-preview {gap:12px}.has-preview .takeoff {min-height:136px;padding:12px 0 20px}.has-preview .panel {padding:20px}}
.arrival{color:var(--teal);font-size:1.1rem;font-weight:700;animation:arrive .55s ease-out both}@keyframes arrive{from{opacity:0;transform:translateY(10px) scale(.98)}to{opacity:1;transform:none}}.arriving .boarding{transition:transform .55s,opacity .55s;transform:scale(1.015)}
</style>
