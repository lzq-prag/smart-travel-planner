import { shallowRef } from 'vue'
import { api, ApiError, refreshCsrf, resetCsrf, type Schema } from './api/client'

export const user = shallowRef<Schema['UserView'] | null>(null)
export async function checkSession() {
  try { user.value = await api<Schema['UserView']>('/auth/me') }
  catch (error) {
    if (error instanceof ApiError && error.status === 401) clearSession()
    else throw error
  }
}
export function clearSession() { user.value = null; resetCsrf() }
export async function registerAccount(username: string, password: string) {
  const account = await api<Schema['UserView']>('/auth/register', { method: 'POST', csrf: true, body: { username, password } })
  clearSession()
  return account
}
export async function signIn(username: string, password: string) {
  user.value = await api<Schema['UserView']>('/auth/login', { method: 'POST', csrf: true, body: { username, password } })
  resetCsrf()
  await refreshCsrf()
}
