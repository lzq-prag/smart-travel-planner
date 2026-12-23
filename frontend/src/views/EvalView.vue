<script setup lang="ts">
import { planningEval, retrievalEval } from '../data/eval'

const percentage = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 2 })
const baseline = retrievalEval.modes.find(mode => mode.id === 'vector')
const rewrite = retrievalEval.modes.find(mode => mode.id === 'rewrite')
const rerank = retrievalEval.modes.find(mode => mode.id === 'rerank')
</script>

<template>
  <section class="panel lab">
    <h1>评测</h1>
    <h2 id="retrieval-heading">检索方案对比</h2>
    <div class="table-scroll" tabindex="0" role="region" aria-labelledby="retrieval-heading">
      <table aria-labelledby="retrieval-heading">
        <thead><tr>
          <th scope="col">方案</th><th scope="col">计分查询</th>
          <th scope="col">Recall@1</th><th scope="col">Recall@3</th><th scope="col">Recall@5</th>
          <th scope="col">Hit@1</th><th scope="col">Hit@5</th>
        </tr></thead>
        <tbody>
          <tr v-for="mode in retrievalEval.modes" :key="mode.id">
            <th scope="row">{{ mode.label }}</th><td>{{ mode.evaluated }}</td>
            <td>{{ percentage.format(mode.recall1) }}</td>
            <td>{{ percentage.format(mode.recall3) }}</td>
            <td>{{ percentage.format(mode.recall5) }}</td>
            <td>{{ percentage.format(mode.hit1) }}</td>
            <td>{{ percentage.format(mode.hit5) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <h2>规划样例通过率</h2>
    <dl class="rates">
      <div v-for="item in planningEval" :key="item.id">
        <dt>{{ item.label }}</dt>
        <dd><progress v-if="item.total" :aria-label="item.id" :value="item.passed" :max="item.total"></progress><strong>{{ percentage.format(item.passed / item.total) }}</strong> <span class="muted">{{ item.passed }} / {{ item.total }} 条</span></dd>
      </div>
    </dl>

    <p v-if="baseline && rewrite && rerank" class="notice">
      本轮共 {{ retrievalEval.queries }} 条查询，查询改写的 Recall@1 由向量召回的
      {{ percentage.format(baseline.recall1) }} 变为 {{ percentage.format(rewrite.recall1) }}。
      词面重排的 Hit@5 为 {{ percentage.format(rerank.hit5) }}，Recall@1 为
      {{ percentage.format(rerank.recall1) }}，在本项目中用于评测对照。
    </p>
  </section>
</template>

<style scoped>
.table-scroll { max-width: 100%; overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: .65rem .75rem; border-bottom: 1px solid var(--color-border); text-align: right; white-space: nowrap; }
th:first-child { text-align: left; }
thead { background: var(--color-primary-soft); }
.rates { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: .75rem; margin: 0 0 1rem; }
.rates > div { padding: .75rem; border: 1px solid var(--color-border); border-radius: var(--radius-sm); background:var(--wash); }
dd { margin: .2rem 0 0; }
dd strong { font-size: 1.25rem; margin-right: .35rem; }
:global(main:has(.lab)){isolation:isolate;overflow:clip}
.lab:before{content:'';position:fixed;inset:-15%;z-index:-1;pointer-events:none;background:repeating-radial-gradient(ellipse at 12% 5%,#258cb21a 0 1px,transparent 2px 23px),linear-gradient(130deg,#0a2745,#0c5372);animation:tide 30s alternate infinite ease-in-out}
.lab{position:relative}
progress{display:block;width:100%;accent-color:var(--teal);margin:8px 0;animation:draw-rate .75s ease-out}
@keyframes draw-rate{from{clip-path:inset(0 100% 0 0)}to{clip-path:inset(0)}}
@keyframes tide{to{transform:translateX(6%)}}
@media print{.lab:before{display:none}}
</style>
