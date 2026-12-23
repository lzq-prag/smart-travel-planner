import { createRouter, createWebHistory } from 'vue-router'
import { checkSession, clearSession, user } from './session'
import { onSessionExpired } from './api/client'

export const router = createRouter({
  history: createWebHistory(),
  scrollBehavior(to, from, saved) { return saved ?? (to.path !== from.path ? { top: 0 } : false) },
  routes: [
    { path: '/', component: () => import('./views/HomeView.vue'), meta: { public: true } },
    { path: '/login', component: () => import('./views/LoginView.vue') },
    { path: '/history', component: () => import('./views/HistoryView.vue') },
    { path: '/eval', component: () => import('./views/EvalView.vue') },
    { path: '/plan/new', component: () => import('./views/PlanView.vue') },
    { path: '/compare/:jobId', component: () => import('./views/CompareView.vue') },
    { path: '/jobs/:id', component: () => import('./views/JobView.vue') },
    { path: '/itineraries/:id', component: () => import('./views/ItineraryView.vue') },
    { path: '/shared/:token', component: () => import('./views/SharedView.vue'), meta: { public: true } },
    { path: '/:pathMatch(.*)*', component: () => import('./views/NotFoundView.vue'), meta: { public: true } },
  ],
})
onSessionExpired(() => {
  const active = router.currentRoute.value
  clearSession()
  if (!active.meta.public && active.path !== '/' && active.path !== '/login') {
    void router.replace({ path: '/login', query: { expired: '1', next: active.fullPath } })
  }
})
router.beforeEach(async (to) => {
  if (to.path === '/login' || to.meta.public) return true
  if (!user.value) {
    try { await checkSession() }
    catch { return { path: '/login', query: { next: to.fullPath, unavailable: '1' } } }
  }
  if (!user.value) return { path: '/login', query: { next: to.fullPath } }
})
