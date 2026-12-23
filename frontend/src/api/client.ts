import type { components } from './generated/schema'

export type Schema = components['schemas']
export class ApiError extends Error {
  status: number
  code: string
  requestId?: string
  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message)
    this.status = status
    this.code = code
    this.requestId = requestId
  }
}
const serviceUnavailable = '服务暂时不可用，请稍后重试'
const messages: Readonly<Record<string, string>> = {
  AUTH_REQUIRED: '请先登录后再继续', SESSION_EXPIRED: '登录已失效，请重新登录',
  AUTH_FAILED: '用户名或密码不正确', USERNAME_TAKEN: '该用户名已被使用',
  WEAK_PASSWORD: '密码须为 8–64 位', RATE_LIMITED: '操作过于频繁，请稍后再试',
  CSRF_REJECTED: '安全凭证已失效，请重试', VERSION_CONFLICT: '版本已变化，请刷新后重试',
  RESOURCE_NOT_FOUND: '该记录不存在或已删除', JOB_ALREADY_RUNNING: '已有行程任务正在运行',
  MODEL_TIMEOUT: '任务超时，请重试', INSUFFICIENT_POIS: '可核验的地点不足，请调整需求',
  REPLAN_REQUIRED: '目的地、人数或总天数有变，请新建行程。',
  INVALID_PLAN: '生成结果未通过校验，请重试', WORKER_INTERRUPTED: '任务执行中断，请重试',
  VALIDATION_ERROR: '请检查填写内容是否完整、格式是否正确',
  IDEMPOTENCY_CONFLICT: '该请求与先前提交的内容冲突，请刷新任务状态后再试',
  FORMAT_NOT_ENABLED: '不支持的导出格式',
  EXPORT_NOT_READY: '导出文件尚未就绪，请稍后重试。',
  EXPORT_EXPIRED: '导出文件已过期，请返回行程详情重新导出。',
  INVALID_MODEL_OUTPUT: '模型返回的行程格式有误，请重试',
  MAP_UNAVAILABLE: '地图服务暂时不可用，请稍后重试',
  DEPENDENCY_UNAVAILABLE: serviceUnavailable,
  INTERNAL_ERROR: serviceUnavailable,
}
export function errorText(error: unknown) {
  return error instanceof ApiError
    ? (Object.hasOwn(messages, error.code) ? messages[error.code] : serviceUnavailable) + (error.requestId ? '（请求编号 ' + error.requestId + '）' : '')
    : error instanceof Error && !(error instanceof TypeError) ? error.message : serviceUnavailable
}

let token: string | undefined
let csrfFlight: Promise<void> | undefined
let csrfGeneration = 0
let sessionGeneration = 0
let sessionExpired = () => {}
export function onSessionExpired(handler: () => void) { sessionExpired = handler }
export function resetCsrf() {
  token = undefined
  csrfGeneration++
  csrfFlight = undefined
}
export function refreshCsrf() {
  if (!csrfFlight) {
    const generation = csrfGeneration
    csrfFlight = api<{ csrf_token: string }>('/auth/csrf').then(value => {
      if (generation === csrfGeneration) token = value.csrf_token
    }).finally(() => {
      if (generation === csrfGeneration) csrfFlight = undefined
    })
  }
  return csrfFlight
}
function handleUnauthorized(status: number, code: string, generation: number) {
  if (status !== 401 || !['AUTH_REQUIRED', 'SESSION_EXPIRED'].includes(code)
      || generation !== sessionGeneration) return
  sessionGeneration++
  resetCsrf()
  sessionExpired()
}
export async function api<T>(path: string, options: { method?: string; body?: unknown; key?: string; csrf?: boolean; signal?: AbortSignal; public?: boolean; responseHeaders?: (headers: Headers) => void } = {}): Promise<T> {
  const generation = sessionGeneration
  const headers = new Headers()
  if (options.csrf) {
    if (!token) await refreshCsrf()
    if (generation !== sessionGeneration || !token) throw new Error('登录已失效，请重新登录。')
    headers.set('X-CSRF-Token', token)
  }
  if (options.key) headers.set('Idempotency-Key', options.key)
  if (options.body !== undefined) headers.set('Content-Type', 'application/json')
  const response = await fetch('/api/v1' + path, {
    credentials: options.public ? 'omit' : 'same-origin', method: options.method, headers,
    referrerPolicy: options.public ? 'no-referrer' : undefined,
    body: options.body === undefined ? undefined : JSON.stringify(options.body), signal: options.signal,
  })
  if (response.status === 204) return undefined as T
  const envelope = await response.json().catch(() => null)
  if (!response.ok) {
    if (!options.public) {
      handleUnauthorized(response.status, envelope?.error?.code ?? '', generation)
      if (response.status === 403) resetCsrf()
    }
    throw new ApiError(response.status, envelope?.error?.code ?? '', envelope?.error?.message ?? '服务暂时不可用', envelope?.request_id)
  }
  if (!envelope || !('data' in envelope)) throw new Error('服务返回了无法读取的数据')
  options.responseHeaders?.(response.headers)
  return envelope.data as T
}

export async function downloadExport(exportId: string, format?: Schema['ExportView']['format']) {
  const generation = sessionGeneration
  const response = await fetch('/api/v1/exports/' + encodeURIComponent(exportId) + '/download', {
    credentials: 'same-origin',
  })
  if (!response.ok) {
    const envelope = await response.json().catch(() => null)
    const code = response.status === 409 ? 'EXPORT_NOT_READY' : response.status === 410 ? 'EXPORT_EXPIRED' : envelope?.error?.code ?? ''
    handleUnauthorized(response.status, code, generation)
    throw new ApiError(response.status, code, serviceUnavailable, envelope?.request_id)
  }
  const file = await response.blob()
  if (generation !== sessionGeneration) return
  const contentType = response.headers.get('content-type') ?? ''
  const detectedFormat = contentType.includes('application/pdf') ? 'pdf' : contentType.includes('text/calendar') ? 'ics' : 'markdown'
  const extension = { markdown: '.md', pdf: '.pdf', ics: '.ics' }[format ?? detectedFormat]
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = 'itinerary-' + exportId + extension
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function submission() {
  let pending: { fingerprint: string; key: string } | undefined
  return async (path: string, body: unknown) => {
    const fingerprint = JSON.stringify([path, body])
    if (pending?.fingerprint !== fingerprint) pending = { fingerprint, key: crypto.randomUUID() }
    const result = await api<{ job_id: string }>(path, { method: 'POST', body, key: pending.key, csrf: true })
    pending = undefined
    return result.job_id
  }
}
