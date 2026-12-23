import type { Schema } from './api/client'
import { user } from './session'

const prefix = 'travel-draft:'

export function readDraft<T>(key: string): T | undefined {
  if (!user.value) return
  try {
    return JSON.parse(sessionStorage.getItem(prefix + user.value.user_id + ':' + key) ?? 'null') ?? undefined
  } catch { return undefined }
}

export function saveDraft(key: string, value: unknown) {
  if (!user.value) return
  try {
    const storageKey = prefix + user.value.user_id + ':' + key
    if (value == null) sessionStorage.removeItem(storageKey)
    else sessionStorage.setItem(storageKey, JSON.stringify(value))
  } catch { /* 表单仍可使用。 */ }
}

export function planForm(request?: Schema['TripRequest']) {
  return {
    city: request?.city_code ?? '', days: request?.days.toString() ?? '',
    people: request?.people.toString() ?? '',
    budget: request ? String(request.budget_fen / 100) : '', date: request?.start_date ?? '',
    pace: request?.pace ?? 'normal' as const, preferences: request?.preferences.join('、') ?? '',
    notes: request?.notes ?? '',
  }
}

export type JobPreviewTicket = {
  days: number
  people: number
  budget: number
  date: string | null
  count?: number
  editDay?: number
}

export function saveJobPreview(id: string, request: Schema['TripRequest'], options: {count?: number; editDay?: number}) {
  saveDraft('destination:' + id, request.city_code)
  saveDraft('ticket:' + id, {
    days: request.days, people: request.people, budget: request.budget_fen,
    date: request.start_date ?? null, ...options,
  } satisfies JobPreviewTicket)
}

export type PlanDraft = { form: ReturnType<typeof planForm>; text: string; pending: true }
export type EditDraft = { revision: string; day: number; instruction: string; lockedKeys?: string[] }

export function saveEditDraft(itinerary: string, draft: EditDraft) {
  saveDraft('edit:' + itinerary, draft)
  saveDraft('edit:' + itinerary + ':' + draft.revision + ':' + draft.day, draft)
}
