<script setup lang="ts">
import { computed } from 'vue'
import { LockKeyhole, Plus, Minus, RefreshCw } from '@lucide/vue'
import type { Schema } from '../api/client'
import { money } from '../format'
type Revision = Schema['RevisionView']
type Activity = Schema['ActivityView']
const props = defineProps<{before: Revision; after: Revision; locked: string[]}>()
const day = computed(() => props.after.edit_diff?.day_index)
const original = computed(() => props.before.days.find(d => d.day_index === day.value)?.activities ?? [])
const candidate = computed(() => props.after.days.find(d => d.day_index === day.value)?.activities ?? [])
const changes = computed(() => {
  const before = new Map(original.value.map(a=>[a.activity_key,a]))
  const after = new Map(candidate.value.map(a=>[a.activity_key,a]))
  return [...new Set([...before.keys(), ...after.keys()])].map(key => {
    const previous = before.get(key), next = after.get(key)
    const status = !previous ? 'added' : !next ? 'removed' : props.after.edit_diff?.updated_activity_keys.includes(key) ? 'updated' : 'same'
    return {key,previous,next,status,locked:props.locked.includes(key)}
  })
})
const cost = (revision: Revision, key: string) => revision.budget.items.filter(i=>i.activity_key===key).reduce((sum,i)=>sum+i.amount_fen,0)
const duration = (items: Activity[]) => items.reduce((sum,a)=>sum+a.duration_min,0)
const signed = (n: number) => (n > 0 ? '+' : '') + n
function preserved(row: typeof changes.value[number]) {
  const a = row.previous, b = row.next
  if (!a || !b) return false
  return a.poi_id === b.poi_id && a.place?.name === b.place?.name && a.title === b.title &&
    a.start_time === b.start_time && a.end_time === b.end_time && a.duration_min === b.duration_min &&
    cost(props.before,row.key) === cost(props.after,row.key)
}
</script>

<template>
  <section class="revision-diff" aria-label="版本修改前后对比">
    <header><div><small>第 {{ day }} 天 · 局部修改</small><h2>行程演变</h2></div><span class="state">{{ after.status === 'confirmed' ? '已确认版本' : after.status === 'candidate' ? '候选版本 · 待确认' : '已放弃版本' }}</span></header>
    <div class="delta">
      <div><small>全员已列费用</small><strong>{{ money(before.budget.total_fen) }} → {{ money(after.budget.total_fen) }}</strong><span>{{ after.budget.total_fen>before.budget.total_fen?'+':'' }}{{ money(after.budget.total_fen-before.budget.total_fen) }}</span></div>
      <div><small>当天已列活动时长</small><strong>{{ duration(original) }} → {{ duration(candidate) }} 分钟</strong><span>{{ signed(duration(candidate)-duration(original)) }} 分钟</span></div>
    </div>
    <p v-if="locked.length" class="lock-note"><LockKeyhole class="inline-icon"/> 本次锁定 {{ locked.length }} 项 · {{ changes.filter(row=>row.locked && preserved(row)).length }} 项地点、时间及关联费用一致</p>
    <div class="column-label"><span>原版本 {{ before.revision_no }}</span><span>修改版本 {{ after.revision_no }}</span></div>
    <div v-for="row in changes" :key="row.key" class="change-row" :data-status="row.status">
      <div class="change-label">
        <LockKeyhole v-if="row.locked" class="lock-icon" />
        <Plus v-else-if="row.status==='added'"/><Minus v-else-if="row.status==='removed'"/><RefreshCw v-else-if="row.status==='updated'"/>
        {{ row.locked ? (preserved(row) ? '锁定 · 已保留' : '锁定 · 请核对') : ({added:'新增',removed:'删除',updated:'调整',same:'保留'})[row.status] }}
      </div>
      <div class="change-pair">
        <template v-for="(entry,index) in [row.previous,row.next]" :key="index">
          <div v-if="entry" class="change-cell">
            <strong>{{ entry.title }}</strong>
            <small>{{ entry.start_time || '入住/待定' }}{{ entry.end_time ? ' – '+entry.end_time : '' }} · {{ entry.duration_min }} 分钟</small>
            <small>{{ entry.place?.name || '暂无核验地点' }}</small>
            <b>{{ money(cost(index===0?before:after,row.key)) }} 已列关联费用</b>
          </div>
          <div v-else class="change-cell empty">—</div>
        </template>
      </div>
    </div>
  </section>
</template>

<style scoped>
.revision-diff{margin:20px 0;padding:clamp(14px,3vw,28px);border-radius:20px;background:var(--wash);border:1px solid var(--color-border)}
header,.delta,.column-label,.change-pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px}
header{align-items:center}h2{margin:5px 0 16px}.state{justify-self:end;font-size:.83rem;color:var(--teal);font-weight:700}
.delta>div,.change-cell{display:grid;gap:6px;padding:13px;border-radius:12px;background:var(--surface);border:1px solid var(--color-border);overflow-wrap:anywhere}
.delta strong{font-size:clamp(14px,2vw,22px)}.delta span{color:var(--teal);font-weight:700}
small{color:var(--color-muted)}.column-label{margin:18px 0 10px;font-weight:700}.change-row{margin:12px 0;border-left:4px solid var(--color-border);padding-left:10px}
.change-row[data-status=added]{border-color:#15966d}.change-row[data-status=removed]{border-color:#db5268}.change-row[data-status=updated]{border-color:#258be0}
.change-label{display:flex;align-items:center;gap:6px;font-size:13px;font-weight:700;margin:4px 0}.change-label svg{width:16px;height:16px}.lock-icon,.lock-note{color:#ba8d37}.change-cell b{font-size:.78rem;color:var(--teal)}.empty{place-items:center;color:var(--color-muted);border-style:dashed}
@media(max-width:600px){.revision-diff{padding:10px}.change-cell{padding:8px;font-size:12px}.column-label,.change-pair,.delta{gap:5px}}
</style>