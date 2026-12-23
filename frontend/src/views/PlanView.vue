<script setup lang="ts">
import { getForecast, type Forecast } from '../forecast'
import TravelBackdrop from '../components/TravelBackdrop.vue'
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { CalendarDays, CalendarRange, Check, Compass, Layers, MapPin, Send, Sparkles, Users, Wallet, Gauge, Tickets, Plus } from '@lucide/vue'
import { night, scenery, takeTrip, rememberCityDirectory } from '../journey'
import { useRoute, useRouter } from 'vue-router'
import { api, errorText, submission, type Schema } from '../api/client'
import { planForm, readDraft, saveDraft, saveJobPreview, type PlanDraft } from '../drafts'

const router = useRouter(), submitJob = submission()
const spending = ref(useRoute().query.budget === 'experience' ? '优先提升体验' : '均衡消费')
const alternatives = ref<1 | 2 | 3>(1)
const allocation = computed(() => {
  const weights = alternatives.value === 1 && spending.value === '尽量省钱' ? [16,18,6,5,55] : alternatives.value === 1 && spending.value === '优先提升体验' ? [36,28,8,13,15] : alternatives.value === 1 ? [32,27,9,12,20] : [35,30,15,12,8]
  return ['住宿','餐饮','市内交通','门票体验','机动预留'].map((label,i)=>({label,percent:weights[i]!, color:['#b59656','#e28c50','#3e92c9','#279b83','#a6afbc'][i]}))
})
const cities = ref<Schema['CityView'][]>([])
const destinationSearch = ref('')
const start = useRoute().query.from === 'home' ? takeTrip() : undefined
const saved = start ? undefined : readDraft<PlanDraft>('plan')
const draft = saved?.pending ? saved : undefined
const form = reactive({ ...planForm(), ...draft?.form })
const text = ref(draft?.text ?? ''), busy = ref(false), error = ref(''), hints = ref<string[]>([])
watch([form, text], () => saveDraft('plan', { form, text: text.value, pending: true }), { flush: 'sync' })
if (start) {
  saveDraft('plan', null)
  if (start.city) form.city = start.city
  if (start.people) form.people = start.people
  if (start.date) form.date = start.date
  if (start.text) text.value = start.text
}
const weather=ref<Forecast>()
watch(()=>[form.city,form.date] as const,([code,date],_,cleanup)=>{
  weather.value=undefined
  if(!code || !date)return
  const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
  const offset=(Date.parse(date)-Date.parse(today))/86400000
  if(!(offset>=0 && offset<=3))return
  let active=true
  const timer=setTimeout(async()=>{
    try {
      const result=await getForecast(code)
      if(active)weather.value=result.days.find(d=>d.date===date)
    }catch{ /* 预报不可用时仍可继续生成 */ }
  },350)
  cleanup(()=>{active=false;clearTimeout(timer)})
},{immediate:true})
const options = ['量身定制', '省钱版 · 轻松版', '省钱版 · 轻松版 · 舒适版']
const parsed = ref(false), generating = ref(false)
const step = computed(() => generating.value ? 3 : parsed.value || form.city || form.days ? 2 : 1)
const interests = ['海岛风景', '特色美食', '历史建筑', '自然风光', '城市夜景', '历史文化', '博物馆', '亲子游', '摄影']
const preferences = computed(() => form.preferences.split(/[、，,]/).map(s => s.trim()).filter(Boolean))
const validBudget = computed(() => Number(form.budget) > 0 && Number(form.budget) <= 1000000 && Number.isInteger(Number((Number(form.budget)*100).toFixed(6))))
function inRange(value: string, max: number) {
  return Number.isInteger(Number(value)) && Number(value) >= 1 && Number(value) <= max
}
const pending = computed(() => [
  !selectedCity.value && '目的地', !inRange(form.days,5) && '天数', !inRange(form.people,6) && '人数',
  !validBudget.value && '预算', preferences.value.length > 10 && '偏好最多 10 项',
].filter(Boolean))
const perPerson = computed(() => validBudget.value && inRange(form.people,6)
  ? (Number(form.budget) / Number(form.people)).toLocaleString('zh-CN',{maximumFractionDigits:2}) : '')
function chooseInterest(label: string) {
  const list = preferences.value
  form.preferences = (list.includes(label) ? list.filter(p=>p!==label) : [...list,label]).join('、')
}
const fields: Record<string, string> = { city_code: '目的地', days: '天数', people: '人数', budget_fen: '预算' }
const enabledCities = computed(() => cities.value.filter(city => city.enabled))
const selectedCity = computed(() => enabledCities.value.find(city => city.code === form.city))
async function load() {
  try { cities.value = await api<Schema['CityView'][]>('/cities'); rememberCityDirectory(cities.value) }
  catch (e) { error.value = errorText(e) }
}
async function act(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() } catch (e) { error.value = errorText(e) } finally { busy.value = false }
}
function searchDestination() {
  return act(async () => {
    const matches = await api<Schema['CityView'][]>('/cities/search?name=' + encodeURIComponent(destinationSearch.value.trim()))
    await load()
    const enabled = matches.filter(city => city.enabled)
    cities.value = cities.value.map(city => enabled.find(match => match.code === city.code) ?? city)
    if (enabled.length === 1) form.city = enabled[0]!.code
    else if (enabled.length > 1) hints.value = ['请从目的地下拉列表确认：' + enabled.map(city => city.name + ' (' + city.code + ')').join('、')]
    else hints.value = ['未找到可核验的国内城市，请输入完整行政区名称。']
  })
}
const parsedFields = ref<string[]>([])
function parse() {
  parsedFields.value=[]
  return act(async () => {
    const result = await api<Schema['ParsedRequirements']>('/requirements/parse', { method: 'POST', body: { text: text.value.trim() } })
    const value = result.fields
    if (value.city_code && !cities.value.some(city => city.code === value.city_code)) await load()
    form.city = value.city_code ?? (result.conflicts.some(c => c.field === 'city_code') ? '' : form.city)
    form.days = value.days?.toString() ?? ''
    form.people = value.people?.toString() ?? form.people
    form.budget = value.budget_fen == null ? '' : String(value.budget_fen / 100)
    form.date = value.start_date ?? form.date
    form.pace = value.pace ?? 'normal'
    form.preferences = value.preferences.join('、')
    form.notes = value.notes
    parsedFields.value=Object.entries(value).filter(([,v])=>v!=null && String(v).length).map(([k])=>k)
    parsed.value = true
    const supplied: Record<string, string> = { city_code: form.city, people: form.people, start_date: form.date }
    hints.value = [...result.missing_fields.filter(key => !supplied[key]).map(key => '请补填' + (fields[key] ?? key)), ...result.conflicts.map(conflict => conflict.message)]
  })
}
function generate() {
  return act(async () => {
    if (!form.city || !form.days || !form.people || !form.budget) throw new Error('请填写目的地、天数、人数和预算。')
    if (preferences.value.length > 10) throw new Error('请将旅行偏好精简至 10 项以内。')
    const request: Schema['TripRequest'] = {
      city_code: form.city, days: Number(form.days), people: Number(form.people), budget_fen: Math.round(Number(form.budget) * 100),
      start_date: form.date || null, currency: 'CNY', excluded_costs: ['intercity_transport'],
      pace: form.pace, preferences: preferences.value, notes: form.notes,
    }
    if (alternatives.value === 1 && spending.value !== '均衡消费') {
      request.notes = [request.notes, '预算偏好：' + spending.value].filter(Boolean).join('。')
      if (request.notes.length > 1000) throw new Error('加入预算偏好后补充要求超过 1000 字，请精简。')
    }
    const body: Schema['GenerateRequest'] = { request }
    if (alternatives.value !== 1) body.alternatives = alternatives.value
    generating.value = true
    const id = await submitJob('/itineraries/generate', body)
    saveDraft('plan-job:' + id, text.value)
    saveJobPreview(id, request, {count: body.alternatives ?? 1})
    saveDraft('plan', null)
    await router.push('/jobs/' + id)
  }).finally(() => { generating.value = false })
}
onMounted(load)
</script>

<template>
  <div class="planner">
    <TravelBackdrop :weather="weather?.day_weather" :city-code="form.city" />
    <header class="cover">
      <img :src="night ? '/scenery/moon.webp' : '/scenery/clouds.webp'" alt="">
      <p class="kicker"><Compass class="inline-icon" /> 新建行程</p><h1>{{ selectedCity ? '出发，去' + selectedCity.name : '下一站，想去哪里？' }}</h1>
      <ol>
        <li v-for="(label,i) in ['描述旅行需求','确认需求','生成个性化行程']" :key="label" :class="{active:i < step}" :aria-current="step===i+1 ? 'step' : undefined">
          <span>{{ i+1 }}</span>{{ label }}
        </li>
      </ol>
    </header>
    <div class="desk">
    <div class="editor">
  <section class="panel appear idea" :aria-busy="busy && !generating">
    <label for="trip-text"><Sparkles class="inline-icon" /> 描述你的旅行想法</label>
    <textarea id="trip-text" v-model="text" rows="3" maxlength="2000" placeholder="两个人去福州玩三天，预算 3000 元，喜欢历史街区和当地美食。"></textarea>
    <button :aria-busy="busy && !generating" :disabled="busy || !text.trim()" @click="parse">{{ busy && !generating ? '处理中…' : '解析需求' }}</button>
    <ul v-if="hints.length" role="status" class="notice"><li v-for="(hint, index) in hints" :key="index">{{ hint }}</li></ul>
  </section>
    <form class="panel appear" style="--i:2" @submit.prevent="generate">
      <h2>确认旅行需求</h2>
      <div class="grid">
        <label :class="{identified:parsedFields.includes('city_code')}"><MapPin class="inline-icon" /> 目的地
          <div class="destination-search"><input aria-label="搜索国内城市" v-model="destinationSearch" placeholder="搜索其他国内城市或县级市" @keydown.enter.prevent="searchDestination"><button type="button" :disabled="busy || !destinationSearch.trim()" @click="searchDestination">搜索</button></div>
          <select v-model="form.city" required :aria-describedby="selectedCity?.has_local_guides === false ? 'city-guide-hint' : undefined">
            <option value="">请选择城市</option>
            <option v-for="city in enabledCities" :key="city.code" :value="city.code">
              {{ city.name }}（{{ city.code }} · {{ city.has_local_guides ? '有攻略' : '联网检索' }}）
            </option>
          </select>
        </label>
        <label :class="{identified:parsedFields.includes('days')}"><CalendarRange class="inline-icon" /> 天数<input v-model="form.days" required type="number" min="1" max="5"></label>
        <label :class="{identified:parsedFields.includes('people')}"><Users class="inline-icon" /> 人数<input v-model="form.people" required type="number" min="1" max="6"></label>
        <label :class="{identified:parsedFields.includes('budget_fen')}"><Wallet class="inline-icon" /> 全体预算（元）<input v-model="form.budget" required type="number" min="0.01" max="1000000" step="0.01"></label>
        <label :class="{identified:parsedFields.includes('start_date')}"><CalendarDays class="inline-icon" /> 出发日期（可选）<input v-model="form.date" type="date"></label>
        <label :class="{identified:parsedFields.includes('pace')}"><Gauge class="inline-icon" /> 节奏<select v-model="form.pace"><option value="relaxed">轻松</option><option value="normal">适中</option><option value="intensive">紧凑</option></select></label>
      </div>
      <fieldset v-if="alternatives===1">
        <legend>预算使用偏好</legend>
        <div class="spending-options">
          <button v-for="(mode,i) in ['尽量省钱','均衡消费','优先提升体验']" :key="mode" type="button" class="secondary" :aria-pressed="spending===mode" :data-tone="i" @click="spending=mode"><strong>{{ mode }}</strong><small>{{ ['实用节约','合理分配','品质旅程'][i] }}</small></button>
        </div>
      </fieldset>
      <section v-if="validBudget" class="allocation">
        <h3>预算分配参考</h3>
        <p class="muted">仅为规划比例示意，实际估价由生成结果提供。</p>
        <div class="allocation-track" aria-hidden="true"><i v-for="row in allocation" :key="row.label" :style="{width:row.percent+'%',background:row.color}"></i></div>
        <div v-for="row in allocation" :key="row.label" class="allocation-row"><span><i :style="{background:row.color}"></i>{{ row.label }}</span><small>{{ row.percent }}%</small><strong>¥{{ (Number(form.budget)*row.percent/100).toLocaleString('zh-CN',{maximumFractionDigits:2}) }}</strong></div>
      </section>
      <fieldset>
        <legend>方案数量</legend>
        <div class="choices">
          <label v-for="n in ([1,2,3] as const)" :key="n" :class="{selected:alternatives===n}">
            <input v-model="alternatives" name="alternatives" type="radio" :value="n">
            <span class="tickets" aria-hidden="true"><i v-for="k in n" :key="k" :style="{ '--angle': (k-(n+1)/2)*18+'deg' }"></i></span>
            <component :is="[Send,Layers,Tickets][n-1]" class="choice-icon" />{{ n }} 套{{ n===1 ? '（推荐）' : '对比' }} <Check v-if="alternatives===n" class="inline-icon" />
            <small>{{ options[n-1] }}</small>
          </label>
        </div>
      </fieldset>
      <p v-if="alternatives > 1" class="muted">
        省钱版、轻松版{{ alternatives === 3 ? '、舒适版' : '' }}将同时生成，可先对比再采用。
      </p>
      <label for="interests">旅行偏好</label>
      <div class="interests">
        <button v-for="label in interests" :key="label" type="button" class="secondary"
          :aria-pressed="preferences.includes(label)" :disabled="preferences.length>=10 && !preferences.includes(label)" @click="chooseInterest(label)">
          <Check v-if="preferences.includes(label)" /><Plus v-else />{{ label }}
        </button>
      </div>
      <input id="interests" v-model="form.preferences" placeholder="也可以输入自己的偏好，用顿号分隔">
      <label>补充要求<textarea v-model="form.notes" rows="2" maxlength="1000"></textarea></label>
      <p v-if="error" role="alert" class="error">{{ error }} <button v-if="!cities.length" type="button" class="secondary" @click="load">重试加载城市</button></p>
      <p v-if="selectedCity?.has_local_guides === false" id="city-guide-hint" class="muted">该城市暂无本地攻略，将联网检索资料并核验地图地点。</p>
      <button class="submit" :aria-busy="generating" :disabled="busy || !enabledCities.length">{{ generating ? '处理中…' : '生成行程' }}</button>
    </form>
    </div>
    <aside class="panel preview">
      <div class="portrait">
        <Transition name="destination">
          <img :key="form.city" :src="scenery(form.city)" alt="">
        </Transition>
        <div><MapPin class="inline-icon" /> {{ selectedCity?.name || '目的地待选' }}</div>
      </div>
      <div class="recap">
        <h2>本次旅行概览</h2>
        <p v-if="weather" class="badge">出发日 · {{ weather.day_weather }} · {{ weather.night_temp_c }}–{{ weather.day_temp_c }} ℃</p>
        <dl>
          <div><dt><CalendarDays />出发日期</dt><dd>{{ form.date || '待定' }}</dd></div>
          <div><dt><CalendarRange />旅行天数</dt><dd>{{ inRange(form.days,5) ? form.days+' 天' : '待定' }}</dd></div>
          <div><dt><Users />同行人数</dt><dd>{{ inRange(form.people,6) ? form.people+' 人' : '待定' }}</dd></div>
          <div><dt><Layers />生成方案</dt><dd>{{ alternatives }} 套</dd></div>
        </dl>
        <div class="allowance">
          全体预算
          <strong>{{ validBudget ? '¥'+Number(form.budget).toLocaleString('zh-CN') : '待定' }}</strong>
          <span v-if="perPerson">人均 ¥{{ perPerson }}</span>
        </div>
        <div class="live-summary"><strong>实时需求摘要</strong><p>{{ selectedCity?.name || '目的地待选' }} · {{ form.days || '—' }} 天 · {{ form.people || '—' }} 人 · {{ ({relaxed:'轻松',normal:'适中',intensive:'紧凑'})[form.pace] }}</p><p v-if="preferences.length">{{ preferences.join(' · ') }}</p><p v-if="form.notes">{{ form.notes }}</p></div>
        <p v-if="parsed" class="parse-success" role="status"><Check class="inline-icon"/> 已解析旅行需求，请核对后生成</p>
        <p role="status" class="ready"><Check v-if="!pending.length" class="inline-icon" />
          {{ pending.length ? '请确认'+pending.join('、') : '基本信息已齐全' }}
        </p>
      </div>
    </aside>
    </div>
  </div>
</template>
<style scoped>
.destination-search{display:flex;gap:8px;align-items:center;margin:6px 0}.destination-search input{min-width:0;flex:1}.destination-search button{flex-shrink:0}
:global(main:has(.planner)) {
  max-width:none;
  padding:0 0 56px;
  background:radial-gradient(ellipse at 15% 20%,#00c9d421,transparent 55%),radial-gradient(ellipse at 90% 65%,#3d94ff17,transparent 55%)
}
.planner {isolation:isolate}
.planner .cover {border:1px solid #ffffff5c;background:#002a4e42;backdrop-filter:blur(5px)}
.planner .cover img {display:none}
.idea[aria-busy=true] {background-image:linear-gradient(100deg,transparent 25%,#20cbd932,transparent 75%);background-size:200% 100%;animation:sweep 1.2s infinite}
.tickets {pointer-events:none;position:relative;display:block;height:36px}
.tickets i {position:absolute;left:7px;top:2px;width:26px;height:20px;border-radius:4px;background:var(--surface);border:2px solid var(--tone);transform-origin:50% 160%;transform:rotate(var(--angle));transition:transform .3s}
.tickets i::after {content:'';position:absolute;top:4px;bottom:4px;right:6px;border-right:1px dashed var(--tone)}
.selected .tickets i {background:color-mix(in srgb,var(--tone) 20%,var(--surface));transform:rotate(calc(var(--angle)*1.4)) translateY(-3px)}
.planner {width:min(82%,1720px);margin:auto;padding-top:clamp(20px,2vw,42px)}
.cover {padding:clamp(30px,3vw,56px);margin-bottom:26px}
.cover img {object-position:50% 59%}
.cover::before {background:linear-gradient(90deg,#012d59ca,transparent 92%)}
.desk {display:grid;grid-template-columns:minmax(0,1.88fr) minmax(325px,1fr);gap:clamp(22px,2vw,42px);align-items:start}
.panel {padding:clamp(22px,2vw,40px)}
.editor {min-width:0}
.idea {display:grid;grid-template-columns:1fr auto;gap:14px;align-items:center}
.idea textarea {grid-column:1/-1;grid-row:2;margin:0}
.idea label {margin:0;font-size:1.2rem}
.idea button {grid-column:2;grid-row:1}
.idea ul {grid-column:1/-1;margin:0}
.inline-icon,.recap svg {color:var(--teal);margin-right:5px}
.cover svg {color:#91fff4}
ol,li,.choices {display:flex;align-items:center;gap:12px}
ol {padding:0;margin:24px 0 0;gap:28px}
li {font-weight:550;text-shadow:0 2px 4px #003d68}
li span {width:28px;height:28px;flex:none;border:1px solid #fffa;border-radius:50%;display:grid;place-items:center;transition:color .4s,background .4s,box-shadow .4s}
.active span {color:#08568c;background:white;text-shadow:none}
li[aria-current] span {box-shadow:0 0 0 5px #7dffff59;color:#04424c;background:#84fff0}
h2 {margin-top:0}
.grid {grid-template-columns:repeat(3,minmax(0,1fr));gap:4px 18px}
label input,label select,label textarea {margin-top:8px}
fieldset {padding:0;border:none;margin:16px 0;min-width:0}
legend {font-weight:600}
.choices {align-items:stretch}
.choices label {
  --tone:#087ef5;
  position:relative;padding:15px;flex:1;border:1px solid var(--color-border);border-radius:15px;
  transition:background .2s,transform .2s,border .2s;cursor:pointer
}
.choices label:nth-child(2){--tone:#00aa8d}
.choices label:nth-child(3){--tone:#e59021}
.choice-icon {display:block;color:var(--tone);margin-bottom:12px}
.choices .inline-icon {position:absolute;right:12px;top:16px;margin:0;color:var(--tone)}
.choices label:has(:focus-visible) {outline:3px solid #ff9254}
.choices label:hover {transform:translateY(-3px);border-color:var(--tone)}
.choices input {position:absolute;opacity:0}
.choices small {display:block;color:var(--color-muted);margin-top:6px}
.choices .selected {border-color:var(--tone);background:color-mix(in srgb,var(--tone) 11%,transparent);box-shadow:inset 0 0 0 1px var(--tone)}
.interests {display:flex;flex-wrap:wrap;gap:7px;margin-bottom:10px}
.interests button {font-size:14px;padding:5px 12px;min-height:36px;border-radius:40px;background:var(--wash);color:var(--color-muted)}
.interests button[aria-pressed=true] {background:var(--color-primary-soft);color:var(--color-primary);border-color:currentColor}
.submit {width:100%;min-height:52px;background:linear-gradient(110deg,#056acf,#00837f)}
.preview {padding:0;position:sticky;top:calc(var(--bar) + 16px);overflow:hidden}
.portrait {position:relative;aspect-ratio:1.75;background:var(--color-primary-soft);overflow:hidden}
.portrait img {position:absolute;width:100%;height:100%;object-fit:cover;animation:zoom 16s infinite alternate ease-in-out}
.destination-enter-active,.destination-leave-active {transition:opacity .5s}
.destination-enter-from,.destination-leave-to {opacity:0}
.portrait div {position:absolute;inset:auto 0 0;padding:42px 6% 5%;font-size:clamp(22px,2vw,33px);color:white;font-weight:700;background:linear-gradient(transparent,#001934c9)}
.portrait svg {color:white;width:24px}
.recap {padding:clamp(20px,2vw,34px)}
dl div,dt {display:flex;align-items:center;gap:8px}
dt {color:var(--color-muted)}
.recap svg {width:20px}
dl div {justify-content:space-between;padding:12px 0;border-bottom:1px solid var(--color-border-subtle)}
dd {font-weight:650;margin:0}
.allowance {display:grid;gap:4px;padding:18px;background:linear-gradient(120deg,var(--color-primary-soft),#00c9b418);border-radius:16px}
.allowance strong {font-size:28px;color:var(--color-primary)}
.allowance span {font-size:14px;color:var(--color-muted)}
.ready {margin:19px 0 0;color:var(--teal)}
@media(max-width:1250px){.planner{width:94%}}
@media(max-width:1020px) {
  .desk {grid-template-columns:1fr;gap:6px}
  .preview {position:static}
  .portrait {aspect-ratio:2.6}
}
@media(max-width:720px) {
  .planner {width:92%}
  .cover,.panel:not(.preview) {padding:18px}
  .idea {display:block}
  .idea textarea,.idea button {margin-top:12px}
  ol {gap:8px;align-items:flex-start}
  li {font-size:13px;flex-direction:column;flex:1;gap:5px;text-align:center}
  .grid {grid-template-columns:repeat(2,minmax(0,1fr));gap:0 10px}
  .grid label {font-size:14px}
  .grid label:has(input[type=date]) {grid-column:1/-1}
  .choices {display:grid;gap:8px}
  .choices label {margin:0;padding:10px 12px 10px 50px}
  .choice-icon {position:absolute;left:14px;top:21px}
  small {font-size:13px}
}
.identified{animation:recognize 1.45s ease-out}
.identified:nth-child(3n){animation-delay:.18s}
.identified:nth-child(3n+2){animation-delay:.09s}
@keyframes recognize{25%{color:var(--teal);translate:0 -2px;text-shadow:0 0 12px #18cbbc66}}
#trip-text:has(+ button[aria-busy=true]){background-image:linear-gradient(110deg,transparent 36%,#26d8d740,transparent 64%);background-size:270% 100%;animation:scan-light 1.4s linear infinite}
@keyframes scan-light{from{background-position:100% 0}to{background-position:0 0}}
.spending-options{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px}.spending-options button{display:grid;gap:5px;padding:12px 6px;white-space:normal;font-size:13px;border-top:4px solid var(--tone)}.spending-options small{font-size:11px;color:var(--color-muted)}.spending-options [data-tone="0"]{--tone:#00856f}.spending-options [data-tone="1"]{--tone:#1284d4}.spending-options [data-tone="2"]{--tone:#b9914a}.spending-options [aria-pressed=true]{color:var(--color-text);background:color-mix(in srgb,var(--tone) 20%,var(--surface));border-color:var(--tone)}
.allocation{margin:14px 0;padding:16px;border:1px solid var(--color-border);border-radius:16px;background:var(--wash)}.allocation h3{margin:0}.allocation p{font-size:12px}.allocation-track{display:flex;height:12px;border-radius:10px;overflow:hidden;margin:15px 0}.allocation-track i{transition:width .35s}.allocation-row{display:grid;grid-template-columns:1fr 50px 1fr;gap:8px;margin:7px 0;align-items:center;font-size:13px}.allocation-row strong{text-align:right}.allocation-row span i{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:7px}.live-summary{border-top:1px solid var(--color-border);padding:12px 0;overflow-wrap:anywhere;font-size:13px}.live-summary p{margin:6px 0}.parse-success{color:var(--teal);font-weight:700;animation:parse-in .4s ease-out}@keyframes parse-in{from{opacity:0;transform:translateY(6px)}}
</style>
