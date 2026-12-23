<script setup lang="ts">
import TravelBackdrop from '../components/TravelBackdrop.vue'
import FlightLine from '../components/FlightLine.vue'
</script>
<template>
  <TravelBackdrop />
  <section class="cover">
    <FlightLine class="lost" />
    <p class="kicker">404 · 航线偏离</p>
    <h1>页面不存在</h1>
    <div class="row">
      <RouterLink class="button secondary" to="/">首页</RouterLink>
      <RouterLink class="button" to="/plan/new">返回新建行程</RouterLink>
      <RouterLink class="button secondary" to="/history">返回历史</RouterLink>
    </div>
  </section>
</template>
<style scoped>
.cover{background:#04245080;margin:14vh auto;max-width:920px;border:1px solid #ffffff77;backdrop-filter:blur(12px)}
.lost{width:min(390px,100%);margin-left:auto}
</style>
