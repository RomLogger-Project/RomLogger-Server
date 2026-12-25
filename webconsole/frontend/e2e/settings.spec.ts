// Settings an owner makes in the browser: first start, server, AI access, users and SSO.
// Runs without a backend (authMock + the small admin stand-in below).
import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { installAuthMock, OWNER, VIEWER } from './authMock'
import { pickOption } from './pickOption'

const SHOTS = process.env.E2E_SHOTS_DIR
async function shot(page: Page, project: string, name: string) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: `${SHOTS}/settings-${project}-${name}.png`, fullPage: true, animations: 'disabled' })
}
const field = (page: Page, name: string) => page.locator(`[data-test="${name}"] input`)

async function installAdmin(page: Page, locked: string[] = []) {
  const state = {
    values: { public_url: '', plan_delivery: false, announce_gzip: true, ai_enabled: false, ai_clients: ['chatgpt', 'claude'] } as Record<string, unknown>,
    access: [] as { subject: string; label: string | null; disabled: boolean; roles: string[]; vehicle_ids: string[] }[],
    posts: [] as { path: string; body: any }[],
  }
  await page.route('**/api/admin/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace('/api/admin/', '')
    if (route.request().method() === 'POST') {
      const body = route.request().postDataJSON()
      state.posts.push({ path, body })
      if (path === 'settings') Object.assign(state.values, body)
      if (path === 'ai-access') state.access = [{ label: null, disabled: false, ...body }]
    }
    const body = path === 'settings' ? { values: state.values, locked } : { local_issuer: 'romlogger', access: state.access }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
  })
  return state
}
const asOwner = { loggedInAs: { username: OWNER.username, method: 'local' as const } }

test('初回起動：確認コードで最初の利用者を作り、そのまま使い始める', async ({ page }, info) => {
  const m = await installAuthMock(page, { setupRequired: true, browserSetup: true, users: [] })
  await page.goto('/')
  await expect(page.locator('[data-test="login-setup-command"]')).toHaveCount(0)
  await field(page, 'setup-code').fill('WRONG-CODE1')
  await field(page, 'setup-username').fill('first')
  await field(page, 'setup-password').fill('short')
  await field(page, 'setup-confirm').fill('short')
  await expect(page.locator('[data-test="setup-submit"]')).toBeDisabled()
  await field(page, 'setup-password').fill('long-enough-password')
  await field(page, 'setup-confirm').fill('long-enough-password')
  await shot(page, info.project.name, 'setup')
  await page.locator('[data-test="setup-submit"]').click()
  await expect(page.locator('[data-test="setup-error"]')).toContainText('確認コードが違います')
  await field(page, 'setup-code').fill('ABCDE-FGHJK')
  await page.locator('[data-test="setup-submit"]').click()
  await expect(page).not.toHaveURL(/login/)
  expect(m.state.csrfViolations).toEqual([])
})

test('AI アプリからのログインは、ログイン後にサーバーのページへ戻る', async ({ page }) => {
  await installAuthMock(page)
  await page.route('**/oauth/authorize**', (r) => r.fulfill({ status: 200, contentType: 'text/html', body: '<p>back to the app</p>' }))
  await page.goto('/login?redirect=' + encodeURIComponent('/oauth/authorize?state=s1'))
  await field(page, 'login-username').fill(VIEWER.username)
  await field(page, 'login-password').fill(VIEWER.password!)
  await page.locator('[data-test="login-submit"]').click()
  await expect(page).toHaveURL(/\/oauth\/authorize\?state=s1$/)
  await expect(page.getByText('back to the app')).toBeVisible()
})

test('サーバー設定：公開 URL と遠隔変更を保存する', async ({ page }, info) => {
  await installAuthMock(page, asOwner)
  const admin = await installAdmin(page, ['announce_gzip'])
  await page.goto('/settings/server')
  await field(page, 'public-url').fill('https://car.example.test')
  await page.locator('[data-test="public-url-save"]').click()
  await expect(page.locator('[data-test="server-notice"]')).toBeVisible()
  await field(page, 'remote-changes').click()
  await expect(field(page, 'remote-changes')).toBeChecked()
  await expect(field(page, 'compress')).toBeDisabled()
  await shot(page, info.project.name, 'server')
  expect(admin.posts.map((p) => p.body)).toEqual([{ public_url: 'https://car.example.test' }, { plan_delivery: true }])
})

test('AI 接続：URL を表示し、オーナーに許可する', async ({ page }, info) => {
  await installAuthMock(page, asOwner)
  const admin = await installAdmin(page)
  await page.goto('/settings/ai')
  await expect(page.locator('[data-test="ai-needs-url"]')).toBeVisible()
  admin.values.public_url = 'https://car.example.test'
  await page.reload()
  await expect(page.locator('[data-test="mcp-url"]')).toHaveText('https://car.example.test/mcp')
  await field(page, 'ai-enabled').click()
  await expect(field(page, 'ai-enabled')).toBeChecked()
  await expect(page.locator(`[data-test="ai-person-${OWNER.username}"]`)).toHaveAttribute('data-permission', 'none')
  // Other people get AI access where the vehicle is shared, not here.
  await expect(page.locator(`[data-test="ai-person-${VIEWER.username}"]`)).toHaveCount(0)
  await page.locator(`[data-test="ai-edit-${OWNER.username}"]`).click()
  await field(page, 'ai-permission-change').check()
  await shot(page, info.project.name, 'ai-edit')
  await page.locator('[data-test="ai-save"]').click()
  await expect(page.locator(`[data-test="ai-person-${OWNER.username}"]`)).toHaveAttribute('data-permission', 'change')
  expect(admin.posts.at(-1)!.body).toMatchObject({ subject: `romlogger|${OWNER.id}`, roles: ['reader', 'planner'], vehicle_ids: [expect.any(String)] })
  await shot(page, info.project.name, 'ai')
})

test('AI 接続：環境変数で設定したサーバーでは、このサイトの利用者を並べない', async ({ page }) => {
  await installAuthMock(page, asOwner)
  const admin = await installAdmin(page, ['public_url', 'ai_enabled', 'ai_clients'])
  admin.values.public_url = 'https://mcp.example.test'
  admin.access = [{ subject: 'https://idp.example.test|x', label: 'phone', disabled: false, roles: ['reader'], vehicle_ids: [] }]
  await page.goto('/settings/ai')
  await expect(page.locator('[data-test="ai-person-phone"]')).toHaveAttribute('data-permission', 'read')
  await expect(page.locator(`[data-test="ai-person-${VIEWER.username}"]`)).toHaveCount(0)
  await expect(page.locator('[data-test="ai-enabled"]')).toHaveCount(0)
})

test('利用者の追加・役割の変更と SSO の設定', async ({ page }, info) => {
  const m = await installAuthMock(page, { ...asOwner, oidcLocked: false })
  await page.goto('/settings/access')
  await page.locator('[data-test="user-add"]').click()
  await field(page, 'user-name').fill(VIEWER.username)
  await field(page, 'user-password').fill('a-new-password-1')
  await page.locator('[data-test="user-save"]').click()
  await expect(page.locator('[data-test="user-error"]')).toContainText('使われています')
  await field(page, 'user-name').fill('friend')
  await page.locator('[data-test="user-save"]').click()
  await expect(page.locator('[data-test="user-row-friend"]')).toContainText('利用者')
  await expect(page.locator(`[data-test="user-edit-${OWNER.username}"]`)).toHaveCount(0)

  await page.locator('[data-test="user-edit-friend"]').click()
  await page.locator('[data-test="user-role-select"] .v-field').click()
  await pickOption(page, 'オーナー')
  await page.locator('[data-test="user-save"]').click()
  await expect(page.locator('[data-test="user-row-friend"]')).toContainText('オーナー')
  expect(m.state.posts.filter((p) => p.path.endsWith('user-password'))).toEqual([])

  await page.locator('[data-test="oidc-edit"]').click()
  await expect(page.locator('[data-test="oidc-redirect"]')).toContainText('/api/auth/oidc/callback')
  await field(page, 'oidc-issuer').fill('http://idp.example.test')
  await page.locator('[data-test="oidc-save"]').click()
  await expect(page.locator('[data-test="oidc-error"]')).toContainText('https://')
  await field(page, 'oidc-issuer').fill('https://idp.example.test/x')
  await shot(page, info.project.name, 'oidc')
  await page.locator('[data-test="oidc-save"]').click()
  await expect(page.locator('[data-test="oidc-dialog"]')).toHaveCount(0)
  // An empty secret field keeps the saved one: it is not sent.
  expect(m.state.posts.at(-1)!.body).toEqual({ issuer: 'https://idp.example.test/x', client_id: 'web-console-client', label: 'Example SSO' })
})
