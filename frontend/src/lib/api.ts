export class ApiError extends Error {
  status: number
  code?: string

  constructor(status: number, message: string, code?: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

type Options = {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  signal?: AbortSignal
  raw?: boolean
}

async function request<T>(path: string, options: Options = {}): Promise<T> {
  const { method = 'GET', body, signal } = options
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'

  const response = await fetch(`/api${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: 'include',
    signal,
  })

  if (response.status === 204) return undefined as T

  const text = await response.text()
  let payload: unknown = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = text
    }
  }

  if (!response.ok) {
    const detail =
      payload && typeof payload === 'object' && 'detail' in payload
        ? (payload as { detail: unknown }).detail
        : payload
    const message = typeof detail === 'string' ? detail : JSON.stringify(detail ?? response.statusText)
    const code =
      payload && typeof payload === 'object' && 'code' in payload
        ? String((payload as { code: unknown }).code)
        : undefined
    if (response.status === 401) window.dispatchEvent(new CustomEvent('auth:expired'))
    throw new ApiError(response.status, message, code)
  }

  return payload as T
}

async function putBinary(path: string, body: Blob, headers: Record<string, string>): Promise<unknown> {
  const response = await fetch(`/api${path}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/octet-stream', ...headers },
    body,
    credentials: 'include',
  })
  if (!response.ok) {
    const text = await response.text()
    let message = text || response.statusText
    try {
      const parsed = JSON.parse(text)
      if (parsed && typeof parsed.detail === 'string') message = parsed.detail
    } catch {
      /* 保持纯文本 */
    }
    throw new ApiError(response.status, message)
  }
  const text = await response.text()
  return text ? JSON.parse(text) : null
}

export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal }),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: 'POST', body }),
  put: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PUT', body }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PATCH', body }),
  del: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
  putBinary,
}

export function downloadUrl(artifactId: number): string {
  return `/api/artifacts/${artifactId}/download`
}

export function streamUrl(): string {
  return '/api/jobs/stream'
}