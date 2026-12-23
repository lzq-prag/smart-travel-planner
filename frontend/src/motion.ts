import { computed, ref, watchEffect } from 'vue'

export const modes = ['标准','沉浸','节能'] as const
const index = ref(0)
try {
  const saved = Number(localStorage.getItem('travel-motion'))
  if (saved === 1 || saved === 2) index.value = saved
} catch { /* 隐私模式 */ }
const media = matchMedia('(prefers-reduced-motion: reduce)')
const reduced = ref(media.matches)
const hidden = ref(document.hidden)
media.addEventListener('change', () => { reduced.value = media.matches })
document.addEventListener('visibilitychange', () => { hidden.value = document.hidden })
export const mode = computed(() => reduced.value ? '节能' : modes[index.value]!)
export const playing = computed(() => !hidden.value && mode.value !== '节能')
export function nextMode() {
  index.value = (index.value + 1) % modes.length
  try { localStorage.setItem('travel-motion', String(index.value)) } catch { /* 仅当前页 */ }
}
watchEffect(() => {
  document.documentElement.dataset.motion = mode.value
  document.documentElement.toggleAttribute('data-paused', hidden.value)
})
export { reduced as systemReduced }
