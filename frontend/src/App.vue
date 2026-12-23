<script setup lang="ts">
import PointerTrail from './components/PointerTrail.vue'
import { Menu, Moon, Send, Sun, UserRound, X } from '@lucide/vue'
import { mode, nextMode, systemReduced } from './motion'
import { night, toggleTheme } from './journey'
import { checkSession } from './session'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError, errorText } from './api/client'
import { clearSession, user } from './session'

const route = useRoute(), router = useRouter()
const account = ref(false), busy = ref(false), error = ref('')
const currentPassword = ref(''), newPassword = ref('')
const menu = ref(false), scrolled = ref(false)
const home = computed(() => route.path === '/')
const shared = computed(() => route.path.startsWith('/shared/'))
function scroll() { scrolled.value = window.scrollY > 28 }
function close() {
  menu.value = account.value = false
  currentPassword.value = newPassword.value = ''
}
watch(() => route.path, () => {
  close()
  error.value = ''
  if (home.value && !user.value) void checkSession().catch(() => undefined)
}, { immediate: true })
onMounted(() => { scroll(); window.addEventListener('scroll', scroll, { passive: true }) })
onUnmounted(() => window.removeEventListener('scroll', scroll))
watch(user, (accountUser) => {
  if (accountUser) return
  account.value = false
  currentPassword.value = newPassword.value = ''
  error.value = ''
})
async function leave(changePassword: boolean) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await api(changePassword ? '/auth/password' : '/auth/logout', {
      method: 'POST', csrf: true,
      body: changePassword ? { current_password: currentPassword.value, new_password: newPassword.value } : undefined,
    })
    clearSession()
    account.value = false
    currentPassword.value = newPassword.value = ''
    await router.replace('/login')
  } catch (e) {
    if (e instanceof ApiError && ['AUTH_REQUIRED', 'SESSION_EXPIRED'].includes(e.code)) {
      clearSession()
      await router.replace('/login')
    } else error.value = errorText(e)
  } finally { busy.value = false }
}
</script>

<template>
  <PointerTrail />
  <header v-if="!shared" class="mast" :class="{ glass: home && !scrolled && !menu && !account, overlay: home }" @keydown.esc="close">
    <div class="mast-inner">
      <RouterLink class="brand" to="/" @click="close"><Send :size="30" fill="currentColor" /> 智能旅游助手</RouterLink>
      <nav id="menu" :class="{ open: menu }" aria-label="主导航" @click="menu = false">
        <RouterLink to="/">首页</RouterLink>
        <RouterLink to="/plan/new">新建行程</RouterLink>
        <RouterLink to="/history">行程历史</RouterLink>
        <RouterLink v-if="user" to="/eval">评测</RouterLink>
      </nav>
      <div class="tools">
        <button class="motion-mode" :disabled="systemReduced" :title="systemReduced ? '系统已减少动态效果' : '切换动效等级'" :aria-label="'动效模式：'+mode" @click="nextMode">{{ mode }}</button>
        <button class="icon" :aria-label="night ? '切换日间主题' : '切换夜间主题'" @click="toggleTheme"><Sun v-if="night" /><Moon v-else /></button>
        <button v-if="user" class="login" aria-label="账号设置" :aria-expanded="account" @click="account = !account; menu = false"><UserRound /><span>{{ user.username }}</span></button>
        <RouterLink v-else class="login" to="/login" @click="close"><UserRound />登录</RouterLink>
        <button class="icon fold" aria-controls="menu" aria-label="切换导航" :aria-expanded="menu" @click="menu = !menu; account = false"><X v-if="menu" /><Menu v-else /></button>
      </div>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <form v-if="account && user" class="panel profile" @submit.prevent="leave(true)">
      <div class="row spread"><strong>{{ user.username }}</strong><button type="button" class="secondary" :disabled="busy" @click="leave(false)">退出登录</button></div>
      <h2>修改密码</h2>
      <label>当前密码<input v-model="currentPassword" type="password" autocomplete="current-password" required></label>
      <label>新密码<input v-model="newPassword" type="password" autocomplete="new-password" minlength="8" maxlength="64" required></label>
      <button :disabled="busy">{{ busy ? '处理中…' : '保存并重新登录' }}</button>
    </form>
  </header>
  <button v-else class="secondary shared-theme" aria-label="切换主题" @click="toggleTheme"><Sun v-if="night" /><Moon v-else /></button>
  <main :class="{ wide: home || route.path === '/login' }">
    <RouterView v-slot="{ Component }">
      <Transition name="page" mode="out-in">
        <div :key="route.path"><component :is="Component" /></div>
      </Transition>
    </RouterView>
  </main>
</template>
