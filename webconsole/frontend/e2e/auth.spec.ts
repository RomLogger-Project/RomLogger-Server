// W6-D: login / session / Web Access settings UI. Every /api/* request is answered by
// authMock.ts, so this spec needs no backend (any server that serves the SPA will do,
// e.g. `npx vite preview --port 8091`). Values are fictional.
import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { OWNER, VIEWER, installAuthMock } from './authMock'

const SHOTS = process.env.E2E_SHOTS_DIR
async function shot(page: Page, project: string, name: string) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: `${SHOTS}/w6-${project}-${name}.png`, fullPage: true })
}

async function fillLogin(page: Page, username: string, password: string) {
  await page.locator('[data-test="login-username"] input').fill(username)
  await page.locator('[data-test="login-password"] input').fill(password)
  await page.locator('[data-test="login-submit"]').click()
}

/** open the nav drawer on mobile so nav links are visible */
async function openNav(page: Page) {
  // click() waits for the app to mount (an instant isVisible() check skipped it on slow starts);
  // the page must have settled first, because a late route change closes the drawer again
  if (test.info().project.name !== 'mobile') return
  await page.waitForLoadState('networkidle')
  await page.getByRole('button', { name: 'メニュー' }).click()
}

test('local: 未ログインは /login へ。ログイン成功で元のページへ戻り、データ API はログイン後だけ', async ({ page }, info) => {
  const m = await installAuthMock(page, { mode: 'local' })
  await page.goto('/info')
  await expect(page).toHaveURL(/\/login\?redirect=(%2F|\/)info$/)
  await expect(page.locator('[data-test="login-form"]')).toBeVisible()
  await expect(page.locator('[data-test="login-sso"]')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'メニュー' })).toHaveCount(0) // no main layout
  await expect(page.locator('[data-test="login-username"] input')).toHaveAttribute('autocomplete', 'username')
  await expect(page.locator('[data-test="login-password"] input')).toHaveAttribute('autocomplete', 'current-password')
  await shot(page, info.project.name, 'login-local')
  expect(m.state.dataBeforeLogin).toEqual([]) // no /api/status, /api/vehicles before a session

  await fillLogin(page, OWNER.username, OWNER.password!)
  await expect(page).toHaveURL(/\/info$/)
  await expect(page.locator('[data-test="info-status"]')).toBeVisible()
  await page.goto('/')
  await expect(page.getByText('合成車両（架空・認証試験）').first()).toBeVisible()
  const login = m.state.posts.find((p) => p.path === '/api/auth/login')!
  expect(login.csrf).toBe('1')
  expect(login.contentType).toContain('application/json')
  expect(m.state.csrfViolations).toEqual([])
  // nothing auth-related is persisted in browser storage
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }) + document.cookie)
  expect(stored).not.toMatch(/csrf|password|correct-horse/)
})

test('誤ったパスワードは一律のメッセージ、入力したパスワードは消える', async ({ page }) => {
  await installAuthMock(page, { mode: 'local' })
  await page.goto('/login')
  await fillLogin(page, OWNER.username, 'wrong-password-123')
  await expect(page.locator('[data-test="login-error"]')).toHaveText('ユーザー名またはパスワードが正しくありません。')
  await expect(page.locator('[data-test="login-password"] input')).toHaveValue('')
  await fillLogin(page, 'nobody', 'wrong-password-123')
  await expect(page.locator('[data-test="login-error"]')).toHaveText('ユーザー名またはパスワードが正しくありません。')
  await expect(page).toHaveURL(/\/login/)
})

test('hybrid: フォームと SSO ボタンの両方。SSO は oidc/start → IdP へ遷移', async ({ page }, info) => {
  const m = await installAuthMock(page, { mode: 'hybrid' })
  await page.goto('/login')
  await expect(page.locator('[data-test="login-form"]')).toBeVisible()
  await expect(page.locator('[data-test="login-sso"]')).toHaveText(/Example SSO でログイン/)
  await shot(page, info.project.name, 'login-hybrid')
  await page.locator('[data-test="login-sso"]').click()
  await page.waitForURL(/idp\.example\.test\/authorize/)
  const start = m.state.posts.find((p) => p.path === '/api/auth/oidc/start')!
  expect(start.body).toEqual({ purpose: 'login' })
  expect(start.csrf).toBe('1')
})

test('sso_only: パスワード入力は一切なく、SSO だけ', async ({ page }, info) => {
  await installAuthMock(page, { mode: 'sso_only' })
  await page.goto('/login')
  await expect(page.locator('[data-test="login-sso"]')).toBeVisible()
  await expect(page.locator('input[type="password"]')).toHaveCount(0)
  await expect(page.locator('[data-test="login-form"]')).toHaveCount(0)
  await shot(page, info.project.name, 'login-sso-only')
})

test('SSO 設定が無効なら動く SSO ボタンを出さない', async ({ page }) => {
  await installAuthMock(page, { mode: 'hybrid', ssoAvailable: false })
  await page.goto('/login')
  await expect(page.locator('[data-test="login-sso"]')).toHaveCount(0)
  await expect(page.locator('[data-test="login-sso-unavailable"]')).toContainText('SSO 設定が無効です')
  await expect(page.locator('[data-test="login-form"]')).toBeVisible()
})

test('初期設定が必要なら CLI の案内だけ（フォームなし）', async ({ page }, info) => {
  await installAuthMock(page, { setupRequired: true })
  await page.goto('/login')
  await expect(page.locator('[data-test="login-setup-command"]')).toHaveText('python -m romlogger_web.auth.cli create-owner --username <name>')
  await expect(page.locator('.v-main input:not([data-test="language-select"] input)')).toHaveCount(0)
  await shot(page, info.project.name, 'login-setup')
})

test('SSO コールバックのエラーと open redirect 拒否', async ({ page }) => {
  await installAuthMock(page, { mode: 'hybrid' })
  await page.goto('/login?error=sso_not_registered')
  await expect(page.locator('[data-test="login-callback-error"]')).toContainText('連携していません')
  await page.goto('/login?redirect=%2F%2Fevil.example%2Fx')
  await fillLogin(page, VIEWER.username, VIEWER.password!)
  await expect(page).toHaveURL(/127\.0\.0\.1:\d+\/$|localhost:\d+\/$/)
})

test('セッション失効：API の 401 で /login?expired=1 へ、再ログインで戻る', async ({ page }) => {
  const m = await installAuthMock(page, { mode: 'local', loggedInAs: { username: OWNER.username, method: 'local' } })
  await page.goto('/')
  await expect(page.getByText('合成車両（架空・認証試験）').first()).toBeVisible()
  m.expire()
  await page.goto('/info') // full reload: GET /api/auth/session → 401
  await expect(page).toHaveURL(/\/login\?redirect=(%2F|\/)info/)
  // an API 401 while the app is open
  await fillLogin(page, OWNER.username, OWNER.password!)
  await expect(page).toHaveURL(/\/info$/)
  await expect(page.locator('[data-test="info-version"]')).toHaveText('0.0.0-test')
  m.expire()
  await openNav(page)
  await page.locator('[data-test="nav-dashboard"]').click()
  await expect(page).toHaveURL(/\/login\?expired=1/)
  await expect(page.locator('[data-test="login-expired"]')).toHaveText('セッションが切れました。再度ログインしてください。')
})

test('利用者には管理・アクセス設定のメニューが出ず、直接開いても表示しない', async ({ page }) => {
  await installAuthMock(page, { mode: 'local', admin: 'ok', loggedInAs: { username: VIEWER.username, method: 'local' } })
  await page.goto('/')
  await openNav(page)
  await expect(page.locator('[data-test="nav-dashboard"]')).toBeVisible()
  await expect(page.locator('[data-test="nav-vehicle"], [data-test="nav-plans"], [data-test="nav-access"]')).toHaveCount(0)
  await page.goto('/settings/access')
  await expect(page).toHaveURL(/127\.0\.0\.1:\d+\/$|localhost:\d+\/$/)
  await page.goto('/plans')
  await expect(page.locator('[data-test="view-only"]')).toBeVisible()
  await page.locator('[data-test="user-menu"]').click()
  await expect(page.locator('[data-test="user-role"]')).toHaveText('利用者')
  await expect(page.locator('[data-test="user-method"]')).toHaveText('パスワード')
})

test('オーナー：アクセス設定、モード切替の確認、sso_only は検証前は選べない', async ({ page }, info) => {
  const m = await installAuthMock(page, { mode: 'local', admin: 'ok', loggedInAs: { username: OWNER.username, method: 'local' } })
  await page.goto('/')
  await openNav(page)
  await expect(page.locator('[data-test="nav-vehicle"]')).toBeVisible()
  await expect(page.locator('[data-test="nav-plans"]')).toBeVisible()
  await page.locator('[data-test="nav-access"]').click()
  await expect(page).toHaveURL(/\/settings\/access$/)
  await expect(page.locator('[data-test="access-current-mode"]')).toHaveAttribute('data-mode', 'local')
  await expect(page.locator('[data-test="access-oidc-secret"]')).toHaveText('設定済み')
  await expect(page.locator('[data-test="access-page"]')).toContainText('WEB_OIDC_')
  await expect(page.locator('[data-test="oidc-edit"]')).toHaveCount(0)
  await expect(page.locator('[data-test="access-recovery"]')).toContainText('set-mode local')
  await expect(page.locator('[data-test="mode-sso_only"] input')).toBeDisabled()
  await expect(page.locator('[data-test="mode-reason-sso_only"]')).toContainText('SSO で一度ログインすると')
  await shot(page, info.project.name, 'access-settings')

  await page.locator('[data-test="mode-hybrid"] input').check()
  await page.locator('[data-test="access-mode-apply"]').click()
  await expect(page.locator('[data-test="mode-confirm"]')).toContainText('両方が表示されます')
  await shot(page, info.project.name, 'access-mode-confirm')
  await page.locator('[data-test="mode-confirm-cancel"]').click()
  expect(m.state.posts.filter((p) => p.path === '/api/auth/settings/mode')).toHaveLength(0)
  await page.locator('[data-test="access-mode-apply"]').click()
  await page.locator('[data-test="mode-confirm-ok"]').click()
  await expect(page.locator('[data-test="access-notice"]')).toContainText('パスワードと SSO')
  await expect(page.locator('[data-test="access-current-mode"]')).toHaveAttribute('data-mode', 'hybrid')
  const post = m.state.posts.find((p) => p.path === '/api/auth/settings/mode')!
  expect(post.body).toEqual({ mode: 'hybrid' })
  expect(post.csrf).toMatch(/^csrf-/)

  // unlink with confirmation
  await page.locator('[data-test="unlink-owner1"]').click()
  await expect(page.locator('[data-test="unlink-confirm"]')).toBeVisible()
  await page.locator('[data-test="unlink-ok"]').click()
  await expect(page.locator('[data-test="access-notice"]')).toContainText('連携を解除')
  expect(m.state.posts.find((p) => p.path === '/api/auth/settings/unlink')!.body).toEqual({ user_id: OWNER.id })
  expect(m.state.csrfViolations).toEqual([])
})

test('ローカルでログイン中に sso_only へ切り替えると自分もログアウトされる（警告付き）', async ({ page }) => {
  await installAuthMock(page, { mode: 'hybrid', ssoVerified: true, loggedInAs: { username: OWNER.username, method: 'local' } })
  await page.goto('/settings/access?linked=1')
  await expect(page.locator('[data-test="access-notice"]')).toContainText('SSO と連携しました')
  await page.locator('[data-test="mode-sso_only"] input').check()
  await page.locator('[data-test="access-mode-apply"]').click()
  await expect(page.locator('[data-test="mode-confirm-self"]')).toBeVisible()
  await expect(page.locator('[data-test="mode-confirm"]')).toContainText('パスワードでログインしている全員')
  await page.locator('[data-test="mode-confirm-ok"]').click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.locator('input[type="password"]')).toHaveCount(0)
  await expect(page.locator('[data-test="login-sso"]')).toBeVisible()
})

test('409 sso_not_verified はそのまま分かる形で表示', async ({ page }) => {
  // UI would disable sso_only; force the server-side refusal by claiming verification in the
  // settings while the server still refuses.
  const m = await installAuthMock(page, { mode: 'hybrid', loggedInAs: { username: OWNER.username, method: 'oidc' } })
  await page.route('**/api/auth/settings', async (route) => {
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      mode: 'hybrid', oidc: { configured: true, issuer: 'https://idp.example.test/t', client_id: 'c', redirect_uri: 'https://console.example.test/api/auth/oidc/callback', scopes: 'openid', client_secret_set: false, label: 'Example SSO' },
      users: [], me: { sso_linked: true, sso_verified: true },
    }) })
  })
  await page.goto('/settings/access')
  await page.locator('[data-test="mode-sso_only"] input').check()
  await page.locator('[data-test="access-mode-apply"]').click()
  await page.locator('[data-test="mode-confirm-ok"]').click()
  await expect(page.locator('[data-test="access-error"]')).toContainText('SSO で一度ログインしておく必要があります')
  expect(m.state.mode).toBe('hybrid')
})

test('パスワード変更（新しい CSRF に置換）とログアウト', async ({ page }) => {
  const m = await installAuthMock(page, { mode: 'local', loggedInAs: { username: VIEWER.username, method: 'local' } })
  await page.goto('/')
  await page.locator('[data-test="user-menu"]').click()
  await page.locator('[data-test="menu-password"]').click()
  await page.locator('[data-test="pw-current"] input').fill(VIEWER.password!)
  await page.locator('[data-test="pw-new"] input').fill('short')
  await page.locator('[data-test="pw-confirm"] input').fill('short')
  await page.locator('[data-test="pw-submit"]').click()
  await expect(page.locator('[data-test="pw-problems"]')).toContainText('12 文字以上')
  await page.locator('[data-test="pw-new"] input').fill('a-much-longer-password')
  await page.locator('[data-test="pw-confirm"] input').fill('a-much-longer-password')
  await page.locator('[data-test="pw-submit"]').click()
  await expect(page.locator('[data-test="password-dialog"]')).toHaveCount(0)
  const before = m.state.posts.find((p) => p.path === '/api/auth/password')!.csrf
  const newToken = m.state.session!.csrf
  expect(newToken).not.toBe(before)

  await page.locator('[data-test="user-menu"]').click()
  await page.locator('[data-test="menu-logout"]').click()
  await expect(page).toHaveURL(/\/login$/)
  expect(m.state.posts.find((p) => p.path === '/api/auth/logout')!.csrf).toBe(newToken)
  expect(m.state.session).toBeNull()
  expect(m.state.csrfViolations).toEqual([])
  await page.goto('/')
  await expect(page).toHaveURL(/\/login/)
})

test('SSO でログイン中はパスワード変更を出さない', async ({ page }) => {
  await installAuthMock(page, { mode: 'hybrid', loggedInAs: { username: OWNER.username, method: 'oidc' } })
  await page.goto('/')
  await page.locator('[data-test="user-menu"]').click()
  await expect(page.locator('[data-test="user-method"]')).toHaveText('SSO')
  await expect(page.locator('[data-test="user-role"]')).toHaveText('オーナー')
  await expect(page.locator('[data-test="menu-password"]')).toHaveCount(0)
  await expect(page.locator('[data-test="menu-logout"]')).toBeVisible()
})
