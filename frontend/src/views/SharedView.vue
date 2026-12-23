<script setup lang="ts">
import TravelBackdrop from '../components/TravelBackdrop.vue'
import { scenery, cities } from '../journey'
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, ApiError, errorText, type Schema } from '../api/client'
import { dateTime, money } from '../format'

const route = useRoute()
const revision = ref<Schema['RevisionView']>()
const expiresAt = ref(''), cityName = ref(''), loading = ref(true), error = ref('')
const selectedDay = ref(0)
function fallback(event: Event) {
  const img = event.target as HTMLImageElement
  if (revision.value && !img.src.endsWith(scenery(revision.value.request.city_code))) {
    img.src = scenery(revision.value.request.city_code)
    img.alt = '目的地示意图'
  }
}
const kinds = { attraction: '景点', meal: '餐饮', stay: '住宿', free: '自由活动' }
const categories = { transport: '交通', stay: '住宿', food: '餐饮', ticket: '门票', other: '其他' }

watch(() => route.params.token, async (token, _previous, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loading.value = true
  selectedDay.value = 0
  error.value = expiresAt.value = cityName.value = ''
  revision.value = undefined
  try {
    const view = await api<Schema['RevisionView']>('/shared/' + encodeURIComponent(String(token)), {
      public: true,
      signal: controller.signal,
      responseHeaders(headers) {
        if (controller.signal.aborted) return
        expiresAt.value = headers.get('X-Share-Expires-At') ?? ''
        try { cityName.value = decodeURIComponent(headers.get('X-Share-City-Name') ?? '') }
        catch { cityName.value = '' }
      },
    })
    if (!controller.signal.aborted) revision.value = view
  } catch (e) {
    if (controller.signal.aborted) return
    error.value = e instanceof ApiError && e.status === 404 ? '链接不存在或已失效' : errorText(e)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <div class="shared-itinerary">
    <TravelBackdrop journey :city-code="revision?.request.city_code" />
    <p v-if="loading" class="skeleton" role="status">正在加载分享行程…</p>
    <section v-else-if="error" class="panel" role="alert">
      <h1>{{ error }}</h1>
      <p class="muted">请联系行程创建者获取可用链接。</p><RouterLink to="/">返回首页</RouterLink>
    </section>
    <template v-else-if="revision">
      <header class="cover">
        <img :src="scenery(revision.request.city_code)" alt="旅行封面">
        <p class="kicker">同行邀请函 · 智能旅游助手</p>
        <p class="muted">只读分享页<template v-if="expiresAt"> · 有效期至 {{ dateTime(expiresAt) }}</template></p>
        <h1>{{ cityName || cities.find(c=>c.code===revision?.request.city_code)?.name || `城市 ${revision.request.city_code}` }} {{ revision.request.days }} 天行程</h1>
      </header>
      <section class="panel">
        <div class="grid">
          <p>人数 {{ revision.request.people }} 人</p>
          <p>出发日期 {{ revision.request.start_date || '未指定' }}</p>
          <p>预算 {{ money(revision.request.budget_fen) }}</p>
          <p>预计费用 {{ money(revision.budget.total_fen) }}</p>
        </div>
        <p v-if="revision.request.preferences?.length">偏好 {{ revision.request.preferences.join('、') }}</p>
        <p v-if="revision.request.notes">{{ revision.request.notes }}</p>
        <p v-if="revision.summary">{{ revision.summary }}</p>
      </section>
      <nav class="day-book panel no-print" aria-label="旅行手册日期">
        <button class="secondary" :aria-pressed="selectedDay===0" @click="selectedDay=0">全部日期</button>
        <button v-for="day in revision.days" :key="day.day_index" class="secondary" :aria-pressed="selectedDay===day.day_index" @click="selectedDay=day.day_index">第 {{ day.day_index }} 天</button>
      </nav>
      <section v-for="day in revision.days" v-show="!selectedDay || selectedDay===day.day_index" :key="day.day_index" class="panel">
        <h2>第 {{ day.day_index }} 天<template v-if="day.date"> · {{ day.date }}</template></h2>
        <div class="timeline">
          <div v-for="activity in day.activities" :key="activity.id" class="timeline-row appear">
            <div class="timeline-time">{{ activity.start_time || '全天' }}</div>
            <article class="timeline-card">
              <div class="row spread">
                <strong>{{ activity.title }}</strong>
                <span class="badge">{{ kinds[activity.kind] }}</span>
              </div>
              <p class="muted"><template v-if="activity.start_time && activity.end_time">{{ activity.start_time }}–{{ activity.end_time }} · </template>{{ activity.duration_min }} 分钟</p>
              <p v-if="activity.place">{{ activity.place.name }}<template v-if="activity.place.address"> · {{ activity.place.address }}</template></p>
              <div v-if="activity.place?.photos?.length" class="film">
                <img v-for="pic in activity.place.photos" :key="pic.url" :src="pic.url" loading="lazy" referrerpolicy="no-referrer" :alt="pic.title || activity.title" @error="fallback">
              </div>
              <p v-if="activity.transport_note" class="muted">{{ activity.transport_note }}</p>
            </article>
          </div>
        </div>
      </section>
      <section class="panel">
        <div class="row spread"><h2>费用明细</h2><strong>{{ money(revision.budget.total_fen) }}</strong></div>
        <div class="grid">
          <p v-for="item in revision.budget.by_category" :key="item.category">{{ categories[item.category] }} {{ money(item.amount_fen) }}</p>
        </div>
        <ul v-if="revision.budget.items.length" class="records">
          <li v-for="item in revision.budget.items" :key="item.id">
            <div class="row spread"><span>第 {{ item.day_index }} 天 · {{ categories[item.category] }}</span><strong>{{ money(item.amount_fen) }}</strong></div>
            <p class="muted">{{ item.basis }}</p>
          </li>
        </ul>
        <p v-else class="muted">暂无费用明细。</p>
      </section>
      <section v-if="revision.evidence.length" class="panel">
        <h2>行程资料来源</h2>
        <ul class="records"><li v-for="item in revision.evidence" :key="item.id">
          <strong>{{ item.source_type === 'web' ? '联网检索' : item.source_type === 'guide' ? '本地攻略' : item.source_type === 'map' ? '地图核验' : '费用参考' }} · {{ item.title }}</strong>
          <p>{{ item.snippet }}</p>
          <a v-if="item.source_url && /^https?:\/\//i.test(item.source_url)" :href="item.source_url" target="_blank" rel="noopener noreferrer">查看来源</a>
        </li></ul>
      </section>
      <section v-if="revision.warnings.length" class="panel">
        <h2>行程提示</h2>
        <p v-for="(warning, index) in revision.warnings" :key="index" class="notice">{{ typeof warning === 'string' ? warning : warning.message }}</p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.shared-itinerary {max-width:950px;margin:30px auto 0}
h2 {margin-top:0}
.grid {color:var(--teal);font-weight:600}
@media(max-width:560px){.grid {grid-template-columns:repeat(2,minmax(0,1fr));font-size:14px}}
.film{display:flex;gap:8px;overflow:auto;scroll-snap-type:x proximity}
.film img{width:clamp(125px,40%,240px);aspect-ratio:1.55;object-fit:cover;border-radius:16px;scroll-snap-align:start;transition:transform .5s}
.film img:hover{transform:scale(1.05)}
.timeline-card{min-width:0}
.cover{border:5px solid #ffffffa8;box-shadow:0 24px 48px #00356844}
.day-book{position:sticky;top:calc(var(--bar) + 6px);z-index:8;display:flex;gap:8px;overflow-x:auto;padding:12px}.day-book button{flex:none}.day-book button[aria-pressed=true]{background:var(--color-primary);color:white}.shared-itinerary .cover{min-height:300px;display:flex;flex-direction:column;justify-content:end}.shared-itinerary .cover h1{font-size:clamp(30px,4vw,54px)}
</style>
