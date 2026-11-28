/// <reference types="vite/client" />

export type Language = 'en' | 'hi' | 'mr'
export type Agent = 'payment' | 'travel' | 'merchant' | 'support'
export type Fields = Record<string, string | number | boolean | null>
export type Quote = {
  trip_id: string
  date: string
  fare_paise: number
  operator: string
  boarding: string
  passenger: 'sandbox-self'
}

export type Receipt = { reference: string; status: string; evidence: Fields; verified: boolean }
export type Settlement = {
  date: string
  payments_paise: number
  batches_paise: number
  discrepancy_paise: number
  records: { id: string; kind: string; amount_paise: number }[]
}
export type Task = {
  id: string
  agent: Agent | 'unclassified'
  state: 'queued' | 'needs_input' | 'awaiting_approval' | 'paused' | 'blocked' | 'verified' | 'pending' | 'failed' | 'cancelled' | 'handoff'
  plan: string[]
  intent: { amount_paise?: number; route?: string; budget_paise?: number; date?: string; reference_provided?: boolean }
  step: number
  message: string
  result: { case?: Receipt; handoff?: Receipt; booking?: Receipt; settlement?: Settlement; payment?: Fields }
  updated: string
  quote: Quote | null
  options: { quote: Quote; departure: string; arrival: string }[]
  approval_expires: string | null
}

export type Activity = {
  id: number
  task_id: string | null
  kind: string
  summary: string
  data: Record<string, unknown>
  timestamp: string
}

export type Session = { account: string; role: 'consumer' | 'merchant'; token: string; expires: string }
export type Permission = { agent: Agent; scope: string; label: string; expires: string | null }
export type Privacy = { paused: boolean; permissions: Permission[] }
export type DemoTransaction = { id: number; reference: string; amount_paise: number; merchant: string; status: string }
export type Goal = { text: string; language: Language; evidence_id: string | null; transaction_id: number | null }
export type Control = 'pause' | 'resume' | 'cancel' | 'decline'
type ActivityPage = { events: Activity[]; next_cursor: number }

const root = (import.meta.env.VITE_SANDBOX_API_URL || '').replace(/\/$/, '')
const prefix = '/api/v1/sandbox'

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

async function request<T>(path: string, token?: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${root}${prefix}${path}`, {
      method, headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(body && !(body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body instanceof FormData ? body : body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store', credentials: 'omit', signal: AbortSignal.timeout(9000),
    })
  } catch {
    throw new ApiError('Could not reach the sandbox. Check your connection and try again.', 0)
  }
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    throw new ApiError(typeof data?.detail === 'string' ? data.detail : 'The sandbox could not complete this request.', response.status)
  }
  return data as T
}

export function signIn(account: string, code: string) {
  return request<Session>('/session', undefined, 'POST', { account, code })
}

export function client(token: string) {
  return {
    logout: () => request('/logout', token, 'POST'),
    privacy: () => request<Privacy>('/permissions', token),
    permission: (permission: Permission, granted: boolean) => request('/permissions', token, 'PUT', {
      agent: permission.agent, scope: permission.scope, granted,
    }),
    pause: (paused: boolean) => request('/pause', token, 'PUT', { paused }),
    task: (id: string) => request<Task>(`/tasks/${id}`, token),
    tasks: () => request<Task[]>('/tasks', token),
    create: (goal: Goal, requestKey: string) => request<Task>('/tasks', token, 'POST', { ...goal, request_key: requestKey }),
    clarify: (id: string, goal: Goal) => request<Task>(`/tasks/${id}/clarification`, token, 'POST', goal),
    control: (id: string, action: Control) => request<Task>(`/tasks/${id}/control`, token, 'POST', { action }),
    approve: async (id: string, quote: Quote) => {
      const challenge = await request<{ token: string }>(`/tasks/${id}/approval-token`, token, 'POST', quote)
      return request<Task>(`/tasks/${id}/approve`, token, 'POST', { quote, token: challenge.token })
    },
    activity: (cursor = 0, taskId?: string) => request<ActivityPage>(
      `/activity?after=${cursor}${taskId ? `&task_id=${taskId}` : ''}`, token,
    ),
    transactions: () => request<DemoTransaction[]>('/transactions', token),
    voice: (fixture: string) => request<{ transcript: string; language: Language }>('/voice', token, 'POST', { fixture }),
    evidence: (file: File) => {
      const form = new FormData()
      form.append('file', file, 'sandbox-evidence')
      return request<{ id: string }>('/evidence', token, 'POST', form)
    },
  }
}

export type Client = ReturnType<typeof client>

export const rupees = (value: number) => new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR', maximumFractionDigits: value % 100 === 0 ? 0 : 2,
  minimumFractionDigits: value % 100 === 0 ? 0 : 2,
}).format(value / 100)
