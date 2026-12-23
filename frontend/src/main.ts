import { createApp } from 'vue'
import './travel.css'
import './ocean.css'
import App from './App.vue'
import { router } from './router'

// Resolve deep links before the shell decides whether to load account data.
const app = createApp(App).use(router)
void router.isReady().then(() => app.mount('#app'))
