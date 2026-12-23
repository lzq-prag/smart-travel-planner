<script setup lang="ts">
import { computed } from 'vue'
import { money } from '../format'

const props = defineProps<{ snapshot?: Record<string, unknown> | null }>()
const labels: Record<string, string> = {
  from: '公开起价参考', historical_from: '历史起价（汇率折算）',
  historical_regular: '历史普通票价参考', platform_average: '平台人均消费参考',
  published_menu: '公开菜单价参考', published_ticket: '官方公示票价参考',
}
const source = computed(() => {
  const data = props.snapshot
  if (!data || typeof data.id !== 'string' || typeof data.amount_fen !== 'number' ||
      typeof data.source_name !== 'string' || typeof data.source_url !== 'string' ||
      !/^https:\/\//i.test(data.source_url)) return undefined
  return data
})
</script>

<template>
  <div v-if="source" class="price-source">
    <span class="label">{{ labels[String(source.quote_kind)] || '价格参考' }}</span>
    <strong>{{ source.name }}</strong>
    <span>{{ money(Number(source.amount_fen)) }} / {{ source.unit === 'room_night' ? '间夜' : '人' }} · {{ source.quantity }}{{ source.unit === 'room_night' ? '间' : '人' }}</span>
    <span v-if="source.original_currency">原页面 {{ source.original_currency }} {{ Number(source.original_amount_minor)/100 }} / 间夜，折算参考日期 {{ source.fx_date }}</span>
    <span>核对日期 {{ source.checked_on }}<template v-if="source.source_date"> · 资料发布 {{ source.source_date }}</template><template v-if="source.source_age_note"> · {{ source.source_age_note }}</template></span>
    <span>{{ source.conditions }}</span>
    <a :href="String(source.source_url)" target="_blank" rel="noopener noreferrer">价格来源 · {{ source.source_name }} ↗</a>
  </div>
</template>

<style scoped>
.price-source {display:grid;gap:4px;text-align:left;font-size:.82rem;line-height:1.5;padding:10px 12px;border:1px solid var(--color-border);border-radius:9px;margin:7px 0 11px;background:var(--wash);overflow-wrap:anywhere}
.price-source .label {color:var(--teal);font-weight:650}
.price-source span {color:var(--color-muted)}
.price-source a {color:var(--color-primary)}
</style>
