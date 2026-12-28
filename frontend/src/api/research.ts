import type {
  ApiEnvelope,
  ArchiveDetail,
  ArchiveRow,
  ConfigHealthReport,
  ConfigModelsPayload,
  ConfigSummary,
  ConfigTestRequest,
  ConfigTestResult,
  ResearchMeta,
  ResearchTask,
  ResearchTaskRequest,
} from '../types'

const API_BASE = (import.meta.env.VITE_API_BASE || '/api/research').replace(/\/$/, '')
const CONFIG_API_BASE = '/api/config'

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

function authHeaders(): Record<string, string> {
  const key = localStorage.getItem('research_api_key') || ''
  return key ? { 'X-API-Key': key } : {}
}

function queryString(params: Record<string, unknown>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

async function requestFrom<T>(base: string, path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${base}${path}`, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...authHeaders(),
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers || {}),
    },
  })
  const payload = await response.json().catch(() => null)
  if (!response.ok) {
    const message = payload?.detail || payload?.message || `请求失败（${response.status}）`
    throw new ApiError(typeof message === 'string' ? message : JSON.stringify(message), response.status)
  }
  return (payload as ApiEnvelope<T>).data
}

function request<T>(path: string, init?: RequestInit): Promise<T> {
  return requestFrom<T>(API_BASE, path, init)
}

export function configRequest<T>(path: string, init?: RequestInit): Promise<T> {
  return requestFrom<T>(CONFIG_API_BASE, path, init)
}

function filenameFromDisposition(value: string | null, fallback: string): string {
  if (!value) return fallback
  const utf8 = value.match(/filename\*=UTF-8''([^;]+)/i)
  if (utf8) return decodeURIComponent(utf8[1])
  const plain = value.match(/filename="?([^";]+)"?/i)
  return plain?.[1] || fallback
}

async function download(path: string, fallbackName: string): Promise<void> {
  const response = await fetch(`${API_BASE}${path}`, { headers: authHeaders() })
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    throw new ApiError(payload?.detail || `下载失败（${response.status}）`, response.status)
  }
  const blob = await response.blob()
  const objectUrl = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = objectUrl
  anchor.download = filenameFromDisposition(response.headers.get('content-disposition'), fallbackName)
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(objectUrl)
}

export const researchApi = {
  meta: () => request<ResearchMeta>('/meta'),
  submit: (payload: ResearchTaskRequest) => request<{ task_id: string; status: string }>('/tasks', {
    method: 'POST',
    body: JSON.stringify(payload),
  }),
  task: (taskId: string) => request<ResearchTask>(`/tasks/${encodeURIComponent(taskId)}`),
  archives: (params: Record<string, unknown>) => request<{ total: number; items: ArchiveRow[] }>(
    `/reports${queryString(params)}`,
  ),
  archive: (taskId: string) => request<ArchiveDetail>(`/reports/${encodeURIComponent(taskId)}`),
  downloadArchive: (taskId: string) => download(
    `/reports/${encodeURIComponent(taskId)}?download=true`, `research-${taskId}.md`,
  ),
  downloadDecision: (taskId: string) => download(
    `/tasks/${encodeURIComponent(taskId)}/reports/investment_plan/download`,
    `research-decision-${taskId}.md`,
  ),
  downloadFinalBrief: (taskId: string) => download(
    `/tasks/${encodeURIComponent(taskId)}/reports/final_brief/download`,
    `final-brief-${taskId}.md`,
  ),
  downloadReport: (taskId: string, reportKey: string) => download(
    `/tasks/${encodeURIComponent(taskId)}/reports/${encodeURIComponent(reportKey)}/download`,
    `${reportKey.replace(/_/g, '-')}-${taskId}.md`,
  ),
  downloadResearcherReport: (taskId: string, reportKey: 'bull_report' | 'bear_report') => download(
    `/tasks/${encodeURIComponent(taskId)}/discussion?report_key=${reportKey}`,
    `${reportKey.replace(/_/g, '-')}-${taskId}.md`,
  ),
}

export const configApi = {
  summary: () => configRequest<ConfigSummary>('/summary'),
  health: () => configRequest<ConfigHealthReport>('/health'),
  models: () => configRequest<ConfigModelsPayload>('/models'),
  test: (payload: ConfigTestRequest) => configRequest<ConfigTestResult>('/test', {
    method: 'POST',
    body: JSON.stringify(payload),
  }),
}
