<script setup lang="ts">
import { money } from '../format'
defineProps<{ fen: number }>()
</script>

<template>
  <span class="amount">{{ money(fen) }}</span>
</template>
<style scoped>
.amount {font-variant-numeric:tabular-nums}
</style>
