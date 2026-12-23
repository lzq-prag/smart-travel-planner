import { ref, type ObjectDirective } from 'vue'
import { api, type Schema } from './api/client'

export const destinations = [
  { code: '350200', name: '厦门', point: [118.09, 24.48] },
  { code: '532900', name: '大理', point: [100.27, 25.61] },
  { code: '510100', name: '成都', point: [104.07, 30.57] },
  { code: '110000', name: '北京', point: [116.41, 39.9] },
  { code: '610100', name: '西安', point: [108.94, 34.34] },
  { code: '350500', name: '泉州', point: [118.68, 24.87] },
  { code: '350100', name: '福州', point: [119.3, 26.08] },
  { code: '460200', name: '三亚', point: [109.51, 18.25] },
]
export const cities = [...destinations,
  { code: '350600', name: '漳州', point: [117.65, 24.51] },
  { code: '350300', name: '莆田', point: [119.01, 25.45] },
  { code: '350800', name: '龙岩', point: [117.02, 25.08] },
  { code: '350400', name: '三明', point: [117.64, 26.26] },
  { code: '350900', name: '宁德', point: [119.55, 26.66] },
  { code: '350700', name: '南平', point: [118.18, 26.64] },
  { code: '360100', name: '南昌', point: [115.86, 28.68] },
  { code: '360700', name: '赣州', point: [114.94, 25.83] },
  { code: '361100', name: '上饶', point: [117.94, 28.45] },
]
const cityDirectory = ref<Record<string, Schema['CityView']>>({})
export function rememberCityDirectory(entries: Schema['CityView'][]) {
  cityDirectory.value = Object.fromEntries(entries.map(city => [city.code, city]))
}
export async function loadCityDirectory() {
  try { rememberCityDirectory(await api<Schema['CityView'][]>('/cities')) }
  catch { /* Existing static destinations remain available. */ }
}
export function cityInfo(code?: string) {
  if (!code) return undefined
  const local = cities.find(city => city.code === code), remote = cityDirectory.value[code]
  if (!remote && !local) return undefined
  return { code, name: remote?.name ?? local!.name, point: remote?.center ?? local?.point }
}
export function scenery(code?: string) {
  return '/scenery/' + (destinations.some(c => c.code === code) ? code : 'coast') + '.webp'
}

// A one-use handoff. User prose never goes in a URL or a public storage key.
type Start = { text: string; city: string; date: string; people: string }
let pending: Start | undefined
export function startTrip(input: Start) {
  pending = input
  return '/plan/new?from=home'
}
export function takeTrip() {
  const input = pending
  pending = undefined
  return input
}
export const night = ref(document.documentElement.dataset.theme === 'night')
export function toggleTheme() {
  night.value = !night.value
  const theme = night.value ? 'night' : 'day'
  document.documentElement.dataset.theme = theme
  try { localStorage.setItem('travel-theme', theme) } catch { /* private browsing */ }
}
export const reduced = () => document.documentElement.dataset.motion === '节能'
const observer = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
  for (const entry of entries) if (entry.isIntersecting) {
    entry.target.classList.remove('waiting')
    observer?.unobserve(entry.target)
  }
}) : null
export const vReveal: ObjectDirective<HTMLElement> = {
  mounted(el) {
    if (reduced() || !observer) return
    el.classList.add('waiting')
    observer.observe(el)
  },
  unmounted(el) { observer?.unobserve(el) },
}
