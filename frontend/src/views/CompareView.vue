<script setup lang="ts">
import FlightLine from '../components/FlightLine.vue'
import TravelBackdrop from '../components/TravelBackdrop.vue'
import { cityInfo, loadCityDirectory } from '../journey'
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError, errorText, type Schema } from '../api/client'
import AmountText from '../components/AmountText.vue'
import PriceSource from '../components/PriceSource.vue'
import { money } from '../format'
import { planForm, readDraft, saveDraft } from '../drafts'

type Variant = Schema['VariantView']
type Option = Variant & { revision: Schema['RevisionView'] }
const kinds = { attraction: '景点', meal: '餐饮', stay: '住宿', free: '自由活动' }
const route = useRoute(), router = useRouter()
const focusDay = ref(0), activeOption = ref(0)
const options = ref<Option[]>([])
const loading = ref(false), choosing = ref(''), error = ref('')
const trip = computed(() => options.value[0]?.revision.request)
const allUnderTarget = computed(() => options.value.length > 0 && options.value.every(item => percent(item) < 70))
const destination = computed(() => cityInfo(trip.value?.city_code))
void loadCityDirectory()
const categories = { transport: '市内交通', stay: '住宿', food: '餐饮', ticket: '门票', other: '其他' }
function percent(item: Option) {
  return item.revision.budget.total_fen / item.revision.request.budget_fen * 100
}
const categoryOrder = ['stay', 'food', 'ticket', 'transport', 'other'] as const
const amount = (item: Option, category: typeof categoryOrder[number]) =>
  item.revision.budget.by_category.find(row => row.category === category)?.amount_fen ?? 0
const maxCategory = (category: typeof categoryOrder[number]) => Math.max(1, ...options.value.map(item => amount(item, category)))
const activities = (item: Option) => item.revision.days.flatMap(day => day.activities)
const targetText = ref('')
const targets = computed(() => [...new Set(targetText.value.split(/[、，,\n]/).map(x => x.trim()).filter(Boolean))])
const fuzhouAliases = [
  ['三坊七巷', '南后街'], ['上下杭', '上杭路', '下杭路'], ['烟台山'],
  ['西湖公园', '福州西湖'], ['闽江夜游', '闽江夜景', '闽江游船'],
  ['福道', '福州城市森林步道'], ['鼓山'],
]
function covers(item: Option, target: string) {
  const aliases = item.revision.request.city_code === '350100'
    ? fuzhouAliases.find(group => group.includes(target)) ?? [target] : [target]
  return activities(item).some(a => a.kind === 'attraction' && aliases.some(alias => a.place?.name.includes(alias)))
}
function special(item: Option) {
  return activities(item).filter(a => a.kind !== 'stay' && !options.value.some(other =>
    other !== item && activities(other).some(b => a.kind === b.kind && (a.poi_id && a.poi_id === b.poi_id || a.title === b.title))))
    .filter((activity,index,list)=>list.findIndex(other=>other.title===activity.title)===index)
}
const pace = { relaxed: '轻松', normal: '适中', intensive: '紧凑' }
function selectOption(index: number) {
  activeOption.value = index
  document.getElementById('variant-' + index)?.scrollIntoView({block:'nearest',inline:'start',behavior:'instant'})
}
watch(trip, request => {
  const text = [...(request?.preferences ?? []), request?.notes ?? ''].join('、')
  const landmarks = request?.city_code === '350100' ? fuzhouAliases : []
  targetText.value = landmarks.flatMap(group => group.find(name => text.includes(name)) ?? []).join('、')
})
let controller: AbortController | undefined

const base = (item: Variant) => '/itineraries/' + encodeURIComponent(item.itinerary_id)
const revisionPath = (item: Variant) => base(item) + '/revisions/' + encodeURIComponent(item.revision_id)
const detail = (item: Variant) => ({ path: base(item), query: { revision: item.revision_id } })

async function load() {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  focusDay.value = activeOption.value = 0
  options.value = []
  error.value = ''
  loading.value = true
  try {
    const job = await api<Schema['JobView']>('/jobs/' + encodeURIComponent(String(route.params.jobId)), { signal })
    const variants = job.result?.variants
    if (signal.aborted) return
    if (job.status !== 'succeeded' || !variants || variants.length < 2) {
      error.value = job.status === 'failed' ? '生成失败，暂无可对比的方案。'
        : job.status === 'cancelled' ? '任务已取消。'
        : job.status === 'succeeded' ? '这次生成没有多套可对比的方案。' : '方案还在生成，请稍后重新加载。'
      return
    }
    const results = await Promise.all(variants.map(async item => {
      try {
        return { ...item, revision: await api<Schema['RevisionView']>(revisionPath(item), { signal }) }
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null
        throw e
      }
    }))
    if (signal.aborted) return
    const items = results.filter((item): item is Option => item !== null)
    const confirmed = items.filter(item => item.revision.status === 'confirmed')
    if (confirmed.length === 1 || items.length === 1) {
      // 已采用的版本可能又被编辑过，优先打开该行程的当前版本。
      await router.replace(base(confirmed[0] ?? items[0]!))
    } else if (items.length < 2) {
      error.value = '这些方案已被清理，请在行程历史中查看已采用的行程。'
    } else {
      options.value = items
    }
  } catch (e) {
    if (!signal.aborted) error.value = errorText(e)
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch(() => route.params.jobId, load, { immediate: true })
onUnmounted(() => controller?.abort())

function planHigherExperience() {
  if (!trip.value || choosing.value) return
  const text = readDraft<string>('plan-job:' + String(route.params.jobId)) ?? ''
  saveDraft('plan', { pending: true, form: planForm(trip.value), text })
  router.push({path:'/plan/new',query:{budget:'experience'}})
}

async function choose(item: Option) {
  if (choosing.value) return
  choosing.value = item.itinerary_id
  error.value = ''
  const others = options.value.filter(other => other.itinerary_id !== item.itinerary_id)
  const signal = controller?.signal
  try {
    await api(revisionPath(item) + '/confirm', {
      method: 'POST', csrf: true, body: { expected_current_revision_id: null },
    })
    for (const other of others) {
      if (other.revision.status === 'candidate') {
        await api(base(other) + '?draft_only=true', { method: 'DELETE', csrf: true }).catch(() => undefined)
      }
    }
    if (!signal?.aborted) await router.replace(detail(item))
  } catch (e) {
    if (!signal?.aborted) error.value = errorText(e)
  } finally {
    choosing.value = ''
  }
}
</script>

<template>
  <section class="compare-page">
    <TravelBackdrop journey :city-code="trip?.city_code" />
    <header class="heading">
      <div>
        <div v-if="trip" class="location">{{ destination?.name || '目的地' }} / {{ trip.days }} 天 · {{ trip.people }} 人 / {{ trip.start_date || '日期未定' }}</div>
        <h1>行程方案对比</h1>
        <p v-if="trip">全员预算上限 {{ money(trip.budget_fen) }}<span v-if="trip.excluded_costs?.includes('intercity_transport')"> · 不含往返目的地的大交通</span></p>
      </div>
      <FlightLine class="route-art" />
    </header>
    <div v-if="allUnderTarget" class="panel budget-upgrade">
      <div>
        <strong>想在预算内提升旅行体验？</strong>
        <p class="muted">目前所有方案的已列费用都低于预算的70%。可以保留原需求，优先选择品质住宿、特色餐饮和付费体验，再生成一套方案。</p>
      </div>
      <button class="secondary" :disabled="!!choosing" @click="planHigherExperience">按更高体验重新规划</button>
    </div>
    <p v-if="loading" class="skeleton" role="status">正在加载每日安排与费用…</p>
    <div v-if="error" class="panel" role="alert">
      <p class="error">{{ error }}</p>
      <div class="row">
        <button class="secondary" :disabled="!!choosing" @click="load">重新加载</button>
        <RouterLink to="/plan/new">返回新建行程</RouterLink>
      </div>
    </div>
    <template v-if="options.length">

      <p class="adopt">采用后保留所选行程，其余草稿将被清理。</p>
      <div class="switches no-print">
        <div class="row"><button v-for="n in (trip?.days || 0)+1" :key="n" :aria-pressed="focusDay===n-1" @click="focusDay=n-1">{{ n===1?'全部日期':'第 '+(n-1)+' 天' }}</button></div>
        <div class="row styles"><button v-for="(o,i) in options" :key="o.itinerary_id" :aria-pressed="activeOption===i" @click="selectOption(i)">{{ o.label }}</button></div>
      </div>
      <section class="panel decision-matrix">
        <h2>旅行决策概览</h2>
        <p class="muted">费用均为全员已列估算。未列项目以零长度显示，请结合各方案警告核对。</p>
        <div class="cost-chart">
          <div v-for="category in categoryOrder" :key="category" class="chart-group">
            <strong>{{ categories[category] }}</strong>
            <div v-for="item in options" :key="item.itinerary_id" class="chart-line" :data-label="item.label">
              <small>{{ item.label }}</small><div class="chart-track"><i :style="{width: amount(item,category)/maxCategory(category)*100+'%'}"></i></div><b>{{ money(amount(item,category)) }}</b>
            </div>
          </div>
        </div>
        <label>指定景点覆盖（填写需要核对的地点名称）
          <input v-model="targetText" placeholder="例如：三坊七巷、烟台山">
        </label>
        <p class="muted">根据景点活动的核验地点名称匹配，福州常用别名自动识别。未匹配时请查看方案提示。</p>
        <div v-if="targets.length" class="coverage-scroll"><table>
          <thead><tr><th>地点</th><th v-for="item in options" :key="item.itinerary_id">{{ item.label }}</th></tr></thead>
          <tbody><tr v-for="target in targets" :key="target"><th>{{ target }}</th><td v-for="item in options" :key="item.itinerary_id" :class="{covered:covers(item,target)}">{{ covers(item,target) ? '✓ 已匹配' : '待核对' }}</td></tr></tbody>
        </table></div>
      </section>
      <div class="sticky-choices no-print" :style="{'--cols':options.length}">
        <div v-for="item in options" :key="item.itinerary_id" :data-label="item.label">
          <strong>{{ item.label }} · {{ money(item.revision.budget.total_fen) }}</strong>
          <div class="row"><button class="secondary" :disabled="!!choosing" @click="router.push(detail(item))">明细</button><button :disabled="!!choosing || item.revision.status !== 'candidate'" @click="choose(item)">采用</button></div>
        </div>
      </div>
      <div class="comparison" :style="{'--rows':(focusDay?1:trip?.days || 1)+2,'--cols':options.length}">
        <article v-for="(item,i) in options" :key="item.itinerary_id" :id="'variant-'+i" class="panel appear" :data-label="item.label" :style="{ '--i': i*2 }">
          <div><h2>{{ item.label }}</h2>
          <p>人均 {{ money(Math.round(item.revision.budget.total_fen/item.revision.request.people)) }} · {{ item.revision.days.flatMap(d=>d.activities).filter(a=>a.kind==='attraction').length }} 处景点安排</p>

          <p class="cost"><strong><AmountText :fen="item.revision.budget.total_fen" /></strong>
            <span class="muted">全员估算 · 占预算 {{ +percent(item).toFixed(1) }}%</span>
          </p>
          <div class="budget-visual">
            <svg viewBox="0 0 120 120" role="img" :aria-label="'预算使用 '+percent(item).toFixed(1)+'%'">
              <circle cx="60" cy="60" r="49" class="ring-track"/>
              <circle cx="60" cy="60" r="49" class="ring-fill" pathLength="100" :stroke-dasharray="Math.min(100,percent(item))+' 100'"/>
              <text x="60" y="64" text-anchor="middle">{{ +percent(item).toFixed(1) }}%</text>
            </svg>
            <div><b>{{ activities(item).length }} 项活动</b><p class="muted">需求节奏 · {{ pace[item.revision.request.pace] }}</p><p>{{ activities(item).reduce((n,a)=>n+(a.kind==='stay'?0:a.duration_min),0) }} 分钟日间活动</p><p>日均 {{ +(activities(item).length/item.revision.days.length).toFixed(1) }} 项安排</p></div>
          </div>
          <div v-if="special(item).length" class="special"><strong>特色独有活动</strong><p>{{ special(item).map(a=>a.title).join('、') }}</p></div>
          <div class="breakdown">
            <span v-for="part in item.revision.budget.by_category" :key="part.category">
              {{ categories[part.category] }} <b>{{ money(part.amount_fen) }}</b>
            </span>
          </div>
          <p class="difference">
            {{ item.revision.budget.total_fen > item.revision.request.budget_fen ? '超出预算' : '预算剩余' }}
            {{ money(Math.abs(item.revision.budget.total_fen - item.revision.request.budget_fen)) }}
          </p>
          <details v-if="item.revision.budget.items.length">
            <summary>查看估价依据</summary>
            <div v-for="cost in item.revision.budget.items" :key="cost.id" class="muted">
              第{{ cost.day_index }}天 · {{ categories[cost.category] }} {{ money(cost.amount_fen) }} · {{ cost.basis || '依据待核实' }}
              <PriceSource :snapshot="cost.source_snapshot" />
            </div>
          </details>
          <p class="scope muted">仅统计已列费用 · {{ item.revision.days.flatMap(day => day.activities).filter(a => a.kind === 'meal').length }} 餐 · {{ item.revision.days.flatMap(day => day.activities).filter(a => a.kind === 'stay').length }} 次住宿安排</p>
          <div class="row">
            <button class="secondary" :disabled="!!choosing" @click="router.push(detail(item))">查看明细</button>
            <button :aria-busy="choosing === item.itinerary_id" :disabled="!!choosing || item.revision.status !== 'candidate'" @click="choose(item)">
              {{ choosing === item.itinerary_id ? '采用中…' : item.revision.status === 'confirmed' ? '已确认' : '采用此方案' }}
            </button>
          </div>
          </div>
          <section v-show="!focusDay||focusDay===day.day_index" v-for="day in item.revision.days" :key="day.day_index" class="day">
            <h3>第 {{ day.day_index }} 天 <small class="muted">{{ day.date }} · {{ day.activities.length }} 项安排</small></h3>
            <div v-for="activity in day.activities" :key="activity.id" class="activity">
              <small>{{ activity.start_time && activity.end_time ? activity.start_time + ' – ' + activity.end_time : '全天' }} · {{ kinds[activity.kind] }}</small>
              <div>{{ activity.title }}</div>
            </div>
          </section>
          <details v-if="item.revision.warnings.length" class="warning-list"><summary>全部警告（{{ item.revision.warnings.length }}）</summary><p v-for="(warning, index) in item.revision.warnings" :key="index" class="notice">
            {{ typeof warning === 'string' ? warning : warning.message }}
          </p></details>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
:global(main:has(.compare-page)) {max-width:none;padding:0}
.compare-page {position:relative;isolation:isolate;min-height:100svh;padding:0 max(4vw,calc((100vw - 1510px)/2)) 64px;background:var(--wash)}
.heading {display:flex;align-items:center;justify-content:space-between;padding:clamp(42px,6vh,84px) 0 22px;color:white;text-shadow:0 2px 12px #0023478c}
.heading h1 {font-size:clamp(32px,3vw,56px);margin:10px 0;color:white;letter-spacing:.04em}
.heading p {margin:0;font-size:1.05rem}
.location {font-weight:600;letter-spacing:.07em}
.route-art {width:30%;margin-right:5%}
.adopt {color:#fff;font-size:.92rem;margin:0 0 20px;text-shadow:0 1px 6px #00203b}
.meter {height:7px;background:var(--color-border);border-radius:10px;overflow:hidden}
.meter div {background:linear-gradient(90deg,var(--accent),color-mix(in srgb,var(--accent),#63e8ff 45%));height:100%;border-radius:10px;transform-origin:left;animation:fill .9s ease-out}
.breakdown {display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:16px;font-size:.9rem;color:var(--color-muted)}
.breakdown b {color:var(--color-text);font-weight:600}
.scope {font-size:.875rem;margin:6px 0 18px}
@keyframes fill {from {transform:scaleX(0)}}
@media(max-width:720px){.route-art{display:none}.heading p{font-size:.93rem}}
.comparison { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr)); gap: 1rem; }
.panel { padding: clamp(18px,2vw,34px); margin: 0;box-shadow:0 16px 46px #0527451a; }
h2 { margin: 0; }
.cost { display: flex; align-items: baseline; flex-wrap: wrap; gap: .5rem; font-variant-numeric: tabular-nums; }
.cost strong { font-size: 1.95rem; color: var(--color-primary); }
.day { margin-top: 1.25rem; border-top: 1px solid var(--color-border); }
.activity { margin-top: .85rem; padding-left: .75rem; border-left: 2px solid var(--color-border); }
.activity small { color: var(--color-primary); font-variant-numeric: tabular-nums; }
article {--accent:#087ef5;border-top:5px solid var(--accent);background:linear-gradient(color-mix(in srgb,var(--accent) 10%,transparent),transparent 210px),var(--surface);transition:box-shadow .25s,translate .25s}
article[data-label="省钱版"] {--accent:#00856f}
article[data-label="舒适版"] {--accent:#ba7410}
article .activity {border-color:var(--accent)}
article :is(h2,.cost strong,.activity small,.difference) {color:color-mix(in srgb,var(--accent) 62%,var(--color-text))}
article button:not(.secondary) {background:color-mix(in srgb,var(--accent) 85%,#002539)}
.difference {margin-bottom:0;font-size:14px}
@media(hover:hover){article:hover {translate:0 -3px;box-shadow:0 14px 40px #022e541a}}
.switches {display:grid;gap:8px;margin:16px 0;padding:10px;border-radius:18px;background:var(--surface)}
.switches button {padding:9px 14px}
.switches button[aria-pressed=false]{background:transparent;color:var(--color-text)}
.styles{display:none}
@media (min-width:1001px) and (hover:hover){article:hover{rotate:x 0.4deg;box-shadow:0 18px 45px #04274266}}
@media print{.comparison{display:block}article{break-before:page}}
@media screen and (max-width:1000px){.styles{display:flex}.inactive{display:none}.switches button{padding:8px}}
@media(min-width:1001px){
.comparison{grid-template-columns:repeat(var(--cols),minmax(0,1fr))}
article{display:grid;grid-row:span var(--rows);grid-template-rows:subgrid;row-gap:0}
}
 .budget-upgrade {display:flex;align-items:center;justify-content:space-between;gap:16px;padding:18px 22px;margin-bottom:16px}
.budget-upgrade p {margin:6px 0 0}
.budget-upgrade button {flex-shrink:0}
@media(max-width:700px){.budget-upgrade{flex-direction:column;align-items:stretch}}
.decision-matrix{margin-bottom:18px;padding:24px}
.cost-chart{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:18px;margin:20px 0}
.chart-group{padding:14px;border:1px solid var(--color-border);border-radius:14px}
.chart-line{display:grid;grid-template-columns:58px minmax(30px,1fr) auto;align-items:center;gap:8px;margin:10px 0;font-size:12px}
.chart-track{height:8px;border-radius:10px;background:var(--wash);overflow:hidden}
.chart-track i{display:block;height:100%;background:var(--accent,#087ef5);border-radius:10px;animation:fill .8s ease-out;transform-origin:left}
[data-label="省钱版"]{--accent:#00856f}[data-label="舒适版"]{--accent:#b9914a}[data-label="轻松版"]{--accent:#087ef5}
.coverage-scroll{overflow:auto}.coverage-scroll table{width:100%}.coverage-scroll th,.coverage-scroll td{padding:12px;text-align:center;white-space:nowrap}.coverage-scroll .covered{color:var(--teal);font-weight:700}
.sticky-choices{position:sticky;top:calc(var(--bar) + 6px);z-index:5;display:grid;grid-template-columns:repeat(var(--cols),minmax(0,1fr));gap:8px;background:var(--surface);padding:10px;border-radius:16px;box-shadow:0 8px 25px #05274522;margin-bottom:12px}
.sticky-choices>div{border-top:3px solid var(--accent,#087ef5);padding:8px}.sticky-choices button{padding:6px 12px;font-size:13px;min-height:34px}
.budget-visual{display:flex;align-items:center;gap:14px;padding:12px 0}.budget-visual svg{width:105px;flex:none}.budget-visual p{margin:5px 0;font-size:.85rem}.budget-visual circle{fill:none;stroke-width:10}.ring-track{stroke:var(--color-border)}.ring-fill{stroke:var(--accent);stroke-linecap:round;transform:rotate(-90deg);transform-origin:center;animation:ring-reveal .9s ease-out}.budget-visual text{font-size:17px;font-weight:700;fill:var(--color-text)}@keyframes ring-reveal{from{stroke-dasharray:0 100}}
.special{border-left:3px solid var(--accent);padding:10px 12px;background:var(--wash);border-radius:8px}.special p{font-size:.9rem;margin:6px 0}.warning-list{margin-top:18px}
@media(max-width:1000px){.comparison{display:grid;grid-template-columns:none;grid-auto-flow:column;grid-auto-columns:minmax(280px,85vw);overflow-x:auto;scroll-snap-type:x mandatory;padding:0 0 12px;align-items:start}.comparison article{scroll-snap-align:start}.sticky-choices{gap:4px;padding:6px;overflow-x:auto;grid-template-columns:repeat(var(--cols),minmax(115px,1fr))}.sticky-choices>div{padding:4px;font-size:11px}.sticky-choices button{padding:5px 7px;min-height:32px}.sticky-choices .row{gap:3px;flex-wrap:wrap}}
.sticky-choices>div button:not(.secondary){background:color-mix(in srgb,var(--accent,#087ef5) 85%,#002539)}.comparison article[data-label="舒适版"]{--accent:#b9914a}.comparison article[data-label="舒适版"] button:not(.secondary){background:#936b24}
</style>
