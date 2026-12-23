<script setup lang="ts">
import TravelBackdrop from '../components/TravelBackdrop.vue'
import FlightLine from '../components/FlightLine.vue'
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { registerAccount, signIn } from '../session'
import { errorText } from '../api/client'

const route = useRoute(), router = useRouter()
const mode = ref<'login' | 'register'>('login')
const username = ref(''), password = ref(''), busy = ref(false)
const error = ref(route.query.expired ? '登录已失效，请重新登录。'
  : route.query.unavailable ? '暂时无法连接服务，请稍后登录。' : '')
const message = ref('')
async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    if (mode.value === 'register') {
      const account = await registerAccount(username.value, password.value)
      username.value = account.username
      password.value = ''
      mode.value = 'login'
      message.value = '注册成功，请重新输入密码登录。'
      return
    }
    await signIn(username.value, password.value)
    const next = route.query.next
    await router.replace(typeof next === 'string' && next.startsWith('/') && !next.startsWith('//') ? next : '/plan/new')
  } catch (e) { error.value = errorText(e) }
  finally { busy.value = false }
}
</script>

<template>
  <div class="passport">
    <TravelBackdrop city-code="532900" />
    <section class="cover">
      <FlightLine class="welcome" />
      <p class="kicker">大理 · 洱海</p><strong>下一站，去看世界。</strong>
    </section>
    <section class="panel">
    <p class="kicker">智能旅游助手</p>
    <h1>{{ mode === 'login' ? '登录' : '注册账号' }}</h1>
    <form :key="mode" class="appear" @submit.prevent="submit">
      <label>用户名<input v-model.trim="username" required autocomplete="username" maxlength="32"></label>
      <label>密码<input v-model="password" required type="password" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'" maxlength="64"></label>
      <p v-if="mode === 'register'" class="muted">用户名使用 3–32 位字母、数字或下划线。密码须为 8–64 位。</p>
      <p v-if="message" role="status" class="notice">{{ message }}</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <button :aria-busy="busy" :disabled="busy">{{ busy ? '处理中…' : mode === 'login' ? '登录' : '注册' }}</button>
      <button type="button" class="secondary" :disabled="busy" @click="mode = mode === 'login' ? 'register' : 'login'; error = ''; message = ''">
        {{ mode === 'login' ? '创建账号' : '返回登录' }}
      </button>
    </form>
  </section>
  </div>
</template>
<style scoped>
.welcome {width:min(62%,400px);margin-bottom:32px}
.passport {isolation:isolate;min-height:calc(100svh - var(--bar));display:grid;align-items:center;grid-template-columns:54% 46%;background:radial-gradient(circle at 70% 50%,#00c6ca1f,transparent 70%)}
.cover {background:transparent;height:100%;margin:0;border-radius:0;display:flex;flex-direction:column;justify-content:flex-end}
.cover::before {background:linear-gradient(0deg,#012956ba,transparent 55%)}
strong {font-size:clamp(28px,3.4vw,54px)}
.panel {width:min(84%,430px);margin:auto;background:var(--glass);backdrop-filter:blur(20px);padding:clamp(24px,4vw,40px)}
.panel .kicker {color:var(--teal)}
label {margin-top:20px}
button {width:100%;margin-top:14px}
@media(max-width:760px){
  .passport {display:block;padding-bottom:40px}
  .welcome{position:absolute;right:5%;top:12%;width:28%}
  .cover {height:255px;padding-bottom:75px}
  .panel {position:relative;margin-top:-50px;width:min(92%,440px)}
}
</style>
