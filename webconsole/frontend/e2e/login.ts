// Login helper for specs that run against the real Web Console backend (W6: every data API
// needs a session). Logs in through the UI with E2E_USERNAME / E2E_PASSWORD (an OWNER
// account: the management specs need the owner role) and remembers the session's CSRF
// token so admin-API mocks can check that the UI sends it.
import { expect, type Page } from '@playwright/test'

const tokens = new WeakMap<Page, { v: string | null }>()
const SESSION_PATHS = new Set(['/api/auth/login', '/api/auth/session', '/api/auth/password'])

/** CSRF token of the page's current session (null before login). */
export function csrfOf(page: Page): string | null { return tokens.get(page)?.v ?? null }

function track(page: Page) {
  if (tokens.has(page)) return
  const t = { v: null as string | null }
  tokens.set(page, t)
  page.on('response', async (r) => {
    if (!SESSION_PATHS.has(new URL(r.url()).pathname) || !r.ok()) return
    try { const j = await r.json(); if (typeof j?.csrf_token === 'string') t.v = j.csrf_token } catch { /* not JSON */ }
  })
}

export async function login(page: Page): Promise<void> {
  const username = process.env.E2E_USERNAME
  const password = process.env.E2E_PASSWORD
  if (!username || !password) {
    throw new Error('E2E_USERNAME / E2E_PASSWORD are required: since W6 the Web Console needs a login (use an owner account created with `python -m romlogger_web.auth.cli create-owner`).')
  }
  track(page)
  await page.goto('/login')
  await page.locator('[data-test="login-username"] input').fill(username)
  await page.locator('[data-test="login-password"] input').fill(password)
  await page.locator('[data-test="login-submit"]').click()
  await expect(page).not.toHaveURL(/\/login/)
  await expect.poll(() => csrfOf(page)).not.toBeNull()
}
