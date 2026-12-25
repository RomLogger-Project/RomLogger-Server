// Client for management features (W3/W4). Calls the Web backend's /api/admin/* proxy,
// which forwards to the internal admin API (shared contract §4). Mutations send JSON
// and the session's CSRF token (web_auth_v1 §4.3); the browser never talks to the admin
// API directly. A 401 means the login session expired (-> /login?expired=1).
import { tx } from '@/shared/i18n'
import { serverMessage } from '@/shared/serverMessage'
import { noteResponse, postHeaders, sessionExpired } from '@/shared/auth'

export class AdminError extends Error {
  constructor(public status: number, public code: string, message: string,
              public details?: Record<string, unknown>) { super(message) }
}

const TIMEOUT_MS = 15_000

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown, timeoutMs = TIMEOUT_MS): Promise<T> {
  if (!/^[a-z0-9-]+(\/[A-Za-z0-9-]+)*(\?[^#]*)?$/.test(path)) throw new AdminError(0, 'bad_path', tx('common.thePathIsInvalid'))
  const url = `/api/admin/${path}`
  const postH = method === 'POST' ? postHeaders(url, body) : null
  if (method === 'POST' && !postH) { sessionExpired(); throw new AdminError(401, 'unauthenticated', tx('common.pleaseLogIn')) }
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), timeoutMs)
  let r: Response
  try {
    r = await fetch(url, {
      method, signal: ctl.signal, credentials: 'same-origin', cache: 'no-store',
      headers: postH ?? { Accept: 'application/json' },
      body: method === 'POST' ? JSON.stringify(body ?? {}) : undefined,
    })
  } catch (e) {
    throw new AdminError(0, (e as Error).name === 'AbortError' ? 'timeout' : 'network',
      (e as Error).name === 'AbortError' ? tx('common.theManagementServerIsNot') : tx('common.cannotConnectToTheManagement'))
  } finally {
    clearTimeout(timer)
  }
  let data: unknown = null
  try { data = await r.json() } catch { /* non-JSON */ }
  if (!r.ok) {
    const err = (data as { error?: { code?: string; message?: string; details?: Record<string, unknown> } } | null)?.error
    noteResponse(r.status, url, err?.code)
    throw new AdminError(r.status, err?.code ?? 'http_error', serverMessage(err?.code, err?.message, r.status), err?.details)
  }
  return data as T
}

export const adminGet = <T>(path: string) => call<T>('GET', path)
export const adminPost = <T>(path: string, body?: unknown, timeoutMs?: number) => call<T>('POST', path, body, timeoutMs)
