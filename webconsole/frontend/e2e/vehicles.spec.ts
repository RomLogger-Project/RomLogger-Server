// W3-B: vehicles / devices / pairing UI against the admin API contract mock
// (admin_api_v1.md v0.1). Read endpoints come from the real Web backend; only
// /api/status.admin and /api/admin/* are substituted. Integration with the real admin
// API is W5's E2E.
import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { AdminMock } from '../src/features/vehicles/mock/adminMock'
import { csrfOf, login } from './login'
import { pickOption } from './pickOption'

const SHOTS = process.env.E2E_SHOTS_DIR

async function setup(page: Page, opts: { admin?: 'ok' | 'disabled' | 'unavailable'; enrollment?: boolean } = {}) {
  const mock = new AdminMock({ enrollment: opts.enrollment ?? true }).seed()
  const seen = { csrfMissing: 0, urls: [] as string[], responses: [] as string[] }
  await page.route('**/api/status', async (route) => {
    const r = await route.fetch()
    const j = await r.json()
    await route.fulfill({ response: r, json: { ...j, admin: opts.admin ?? 'ok' } })
  })
  await page.route('**/api/admin/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    seen.urls.push(url.pathname + url.search)
    if (req.method() === 'POST' && ((!csrfOf(page) || req.headers()['x-romlogger-csrf'] !== csrfOf(page)) || req.headers()['content-type'] !== 'application/json')) seen.csrfMissing += 1
    const r = mock.handle(req.method(), url.pathname.replace(/^\/api\/admin\//, '') + url.search, req.postData() ? JSON.parse(req.postData()!) : undefined)
    const body = JSON.stringify(r.body)
    if (req.method() === 'GET') seen.responses.push(body)
    await route.fulfill({ status: r.status, contentType: 'application/json', headers: { 'Cache-Control': 'no-store' }, body })
  })
  const consoleText: string[] = []
  page.on('console', (m) => consoleText.push(m.text()))
  return { mock, seen, consoleText }
}

test.beforeEach(async ({ page }) => { await login(page) })

async function shot(page: Page, project: string, name: string) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  // the pairing code is masked: codes must not end up in screenshots (instruction §3)
  await page.screenshot({ path: `${SHOTS}/w3-${project}-${name}.png`, fullPage: true, mask: [page.locator('[data-test="pairing-code"]')] })
}

test('車両登録 → コード発行（1回だけ表示）→ 模擬端末の交換 → 端末失効', async ({ page }, info) => {
  const { mock, seen, consoleText } = await setup(page)
  await page.goto('/')
  // the start page rewrites its own query once loaded, which closes a drawer opened before that
  await expect(async () => {
    if (info.project.name === 'mobile') await page.getByLabel('メニュー').click({ timeout: 2000 })
    await page.locator('[data-test="nav-vehicle"]').click({ timeout: 2000 })
  }).toPass()
  await expect(page).toHaveURL(/\/vehicles$/)
  await expect(page.locator('[data-test="vehicles-table"]')).toContainText('合成テスト車両A（架空）')
  await expect(page.locator('[data-test="admin-subject"]')).toContainText('3f2a9c0d1b7e')

  // register: invalid name is rejected client side, valid name is created by the server
  await page.locator('[data-test="vehicle-create"]').click()
  await page.locator('[data-test="vehicle-name-input"] input').fill('   ')
  await page.locator('[data-test="vehicle-name-save"]').click()
  await expect(page.locator('[data-test="vehicle-name-dialog"]')).toContainText('表示名を入力してください')
  await page.locator('[data-test="vehicle-name-input"] input').fill('  E2E合成車両  ')
  await page.locator('[data-test="vehicle-name-save"]').click()
  await expect(page.locator('[data-test="admin-notice"]')).toContainText('E2E合成車両')
  const created = mock.vehicles.find((v) => v.display_name === 'E2E合成車両')!
  expect(created).toBeTruthy()
  await shot(page, info.project.name, '1-vehicles')

  // detail → issue a code
  await page.locator(`[data-test="vehicle-row-${created.vehicle_id}"] [data-test="vehicle-link"]`).click()
  await expect(page.locator('[data-test="vehicle-title"]')).toHaveText('E2E合成車両')
  await expect(page.locator('[data-test="devices-table"]')).toHaveCount(0)
  await page.locator('[data-test="detail-issue"]').click()
  await page.locator('[data-test="issue-submit"]').click()
  const codeEl = page.locator('[data-test="pairing-code"]')
  await expect(codeEl).toHaveText(/^\s*\d{4}-\d{4}\s*$/)
  await expect(page.locator('[data-test="pairing-expiry"]')).toContainText('1回だけ')
  const code = (await codeEl.innerText()).replace(/\D/g, '')
  await shot(page, info.project.name, '2-issued')

  // the code is only in the dialog: not in URL, storage, console or later GET responses
  expect(page.url()).not.toContain(code)
  const storage = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }))
  expect(storage).not.toContain(code)
  expect(consoleText.join('\n')).not.toContain(code)

  // a mock Android client exchanges the code, then the dialog is closed → code wiped
  const device = mock.exchange(code)
  expect(device).not.toBeNull()
  expect(mock.exchange(code)).toBeNull() // single use
  await page.locator('[data-test="issue-close"]').click()
  await expect(page.locator('[data-test="pairing-code"]')).toHaveCount(0)
  await expect(page.getByText(code.slice(0, 4) + '-' + code.slice(4))).toHaveCount(0)

  // history shows "used" and the new device; refresh first (exchange happened outside the UI)
  await page.getByRole('button', { name: '更新' }).click()
  await expect(page.locator('[data-test="codes-table"] tr[data-state="consumed"]')).toHaveCount(1)
  await expect(page.locator('[data-test="codes-table"]')).toContainText('使用済み')
  const row = page.locator(`[data-test="device-row-${device!.device_id}"]`)
  await expect(row).toHaveAttribute('data-state', 'active')
  for (const body of seen.responses) expect(body).not.toContain(code)

  // revoke with confirmation: button disabled until acknowledged; server receives the same id
  await page.locator(`[data-test="device-revoke-${device!.device_id}"]`).click()
  await expect(page.locator('[data-test="revoke-device-id"]')).toHaveText(device!.device_id)
  await expect(page.locator('[data-test="revoke-submit"]')).toBeDisabled()
  await page.locator('[data-test="revoke-understood"] input').check()
  await shot(page, info.project.name, '3-revoke-confirm')
  await page.locator('[data-test="revoke-submit"]').click()
  await expect(page.locator('[data-test="admin-notice"]')).toContainText('端末を無効にしました')
  await expect(row).toHaveAttribute('data-state', 'revoked')
  await expect(page.locator(`[data-test="device-revoke-${device!.device_id}"]`)).toHaveCount(0)
  expect(mock.calls.find((c) => c.path.endsWith('/revoke') && c.path.startsWith('devices/'))?.body).toEqual({ confirm_device_id: device!.device_id })

  // CSRF header on every POST, IDs never typed, no code in any admin URL
  expect(seen.csrfMissing).toBe(0)
  for (const u of seen.urls) expect(u).not.toContain(code)
})

test('車両を削除し、元に戻す', async ({ page }, info) => {
  const { mock, seen } = await setup(page)
  const [a, b] = mock.vehicles.map((v) => v.vehicle_id)
  await page.goto('/vehicles')
  await expect(page.locator('[data-test="removed-vehicles"]')).toHaveCount(0)

  // from the detail page: the active device is mentioned, cancel changes nothing
  await page.goto(`/vehicles/${a}`)
  await page.locator('[data-test="vehicle-remove"]').click()
  await expect(page.locator('[data-test="remove-name"]')).toContainText('合成テスト車両A')
  await expect(page.locator('[data-test="remove-devices"]')).toContainText('端末 1 台')
  await shot(page, info.project.name, '5-remove-confirm')
  await page.locator('[data-test="remove-dialog"]').getByRole('button', { name: 'キャンセル' }).click()
  expect(mock.removed).toHaveLength(0)
  await page.locator('[data-test="vehicle-remove"]').click()
  await page.locator('[data-test="remove-submit"]').click()
  await expect(page.locator('[data-test="removed-notice"]')).toContainText('合成テスト車両A')
  await expect(page.locator(`[data-test="vehicle-row-${a}"]`)).toHaveCount(0)
  await expect(page.locator(`[data-test="removed-row-${a}"]`)).toBeVisible()
  expect(mock.calls.at(-1)).toMatchObject({ path: `vehicles/${a}/remove`, body: { confirm_vehicle_id: a } })

  // from the list
  await page.locator(`[data-test="vehicle-remove-${b}"]`).click()
  await expect(page.locator('[data-test="remove-devices"]')).toHaveCount(0)
  await page.locator('[data-test="remove-submit"]').click()
  await expect(page.locator(`[data-test="removed-row-${b}"]`)).toBeVisible()
  await expect(page.locator('[data-test="state-empty"]')).toBeVisible()
  await expect(page.locator('[data-test="remove-dialog"]')).toHaveCount(0)
  await shot(page, info.project.name, '6-removed')

  await page.locator(`[data-test="vehicle-restore-${a}"]`).click()
  await expect(page.locator('[data-test="admin-notice"]')).toContainText('元に戻しました')
  await expect(page.locator(`[data-test="vehicle-row-${a}"]`)).toBeVisible()
  await expect(page.locator(`[data-test="removed-row-${a}"]`)).toHaveCount(0)
  expect(seen.csrfMissing).toBe(0)
})

test('車両名を一覧から変え、端末に名前を付ける', async ({ page }, info) => {
  const { mock, seen } = await setup(page)
  const vid = mock.vehicles[0].vehicle_id
  await page.goto('/vehicles')
  await page.locator(`[data-test="vehicle-rename-${vid}"]`).click()
  await page.locator('[data-test="vehicle-name-input"] input').fill('合成改名車両')
  await page.locator('[data-test="vehicle-name-save"]').click()
  await expect(page.locator(`[data-test="vehicle-row-${vid}"]`)).toContainText('合成改名車両')

  await page.goto('/vehicles/devices')
  const d = mock.devices[0]
  const row = page.locator(`[data-test="device-row-${d.device_id}"]`)
  const input = page.locator('[data-test="device-name-input"] input')
  await expect(row.locator('[data-test="device-name"]')).toHaveCount(0)
  await page.locator(`[data-test="device-rename-${d.device_id}"]`).click()
  await expect(page.locator('[data-test="device-name-save"]')).toBeDisabled()
  await input.fill('  合成スマホ  ')
  await page.locator('[data-test="device-name-save"]').click()
  await expect(row.locator('[data-test="device-name"]')).toHaveText('合成スマホ')
  expect(mock.calls.at(-1)).toMatchObject({ path: `devices/${d.device_id}/display-name`, body: { display_name: '合成スマホ' } })
  await expect(page.locator('[data-test="device-name-dialog"]')).toHaveCount(0)
  await shot(page, info.project.name, '7-device-name')

  // an empty name brings the ID back
  await page.locator(`[data-test="device-rename-${d.device_id}"]`).click()
  await input.fill('')
  await page.locator('[data-test="device-name-save"]').click()
  await expect(row.locator('[data-test="device-name"]')).toHaveCount(0)
  expect(mock.calls.at(-1)!.body).toEqual({ display_name: null })
  expect(seen.csrfMissing).toBe(0)
})

test('端末一覧：状態フィルターと二重失効の扱い', async ({ page }) => {
  const { mock } = await setup(page)
  await page.goto('/vehicles/devices')
  await expect(page.locator('[data-test="devices-table"] tbody tr')).toHaveCount(2)
  await page.goto('/vehicles/devices?state=active')
  await expect(page.locator('[data-test="devices-table"] tbody tr')).toHaveCount(1)
  const active = mock.devices.find((d) => d.state === 'active')!
  // another session revoked it meanwhile → the server answers newly_revoked=false
  mock.handle('POST', `devices/${active.device_id}/revoke`, { confirm_device_id: active.device_id })
  await page.locator(`[data-test="device-revoke-${active.device_id}"]`).click()
  await page.locator('[data-test="revoke-understood"] input').check()
  await page.locator('[data-test="revoke-submit"]').click()
  await expect(page.locator('[data-test="admin-notice"]')).toContainText('すでに無効')
  await expect(page.locator('[data-test="state-empty"]')).toBeVisible()
})

test('コードは期限切れで消去され、取消・状態表示が反映される', async ({ page }) => {
  const { mock } = await setup(page)
  await page.clock.install()
  const vid = mock.vehicles[0].vehicle_id
  await page.goto(`/vehicles/${vid}`)
  await page.locator('[data-test="detail-issue"]').click()
  await page.locator('[data-test="ttl-select"]').click()
  await pickOption(page, '1分')
  await page.locator('[data-test="issue-submit"]').click()
  await expect(page.locator('[data-test="pairing-code"]')).toBeVisible()
  expect(mock.calls.at(-1)!.body).toEqual({ vehicle_id: vid, ttl_seconds: 60 })
  await page.clock.fastForward(61_000)
  await expect(page.locator('[data-test="pairing-code"]')).toHaveCount(0)
  await expect(page.locator('[data-test="pairing-expired"]')).toBeVisible()
  await page.locator('[data-test="issue-close"]').click()

  // issue again and revoke the pending code from the detail page
  await page.locator('[data-test="detail-issue"]').click()
  await page.locator('[data-test="issue-submit"]').click()
  await expect(page.locator('[data-test="pairing-code"]')).toBeVisible()
  await page.locator('[data-test="issue-close"]').click()
  await expect(page.locator('[data-test="detail-pending"]')).toBeVisible()
  await page.locator('[data-test="detail-revoke-codes"]').click()
  await expect(page.locator('[data-test="admin-notice"]')).toContainText('1 件を取り消しました')
  await expect(page.locator('[data-test="codes-table"] tr[data-state="revoked"]').first()).toBeVisible()
})

test('ロガー定義XML：登録・同一内容・置き換え・取り違え・削除', async ({ page }, info) => {
  const { mock, seen } = await setup(page)
  mock.definitionState = 'current'
  const vid = mock.vehicles[0].vehicle_id
  await page.goto(`/vehicles/${vid}`)
  const card = page.locator('[data-test="definition-card"]')
  const notice = card.locator('[data-test="definition-notice"]')
  const file = (text: string, name = 'logger_synthetic.xml') => ({ name, mimeType: 'text/xml', buffer: Buffer.from(text) })
  const pick = (f: ReturnType<typeof file>) => card.locator('[data-test="definition-file"]').setInputFiles(f)
  await expect(card.locator('[data-test="definition-none"]')).toBeVisible()

  const text = '\ufeff<!DOCTYPE logger [\r\n<!ELEMENT logger ANY>\r\n]>\r\n<logger version="370"/>\r\n'
  await pick(file(text))
  await expect(notice).toContainText('登録しました')
  await expect(card.locator('[data-test="definition-table"]')).toContainText('logger_synthetic.xml')
  await expect(card.locator('[data-test="definition-device"]')).toHaveCount(1)
  await expect(card.locator('[data-test="definition-device"]')).toContainText('反映済み')
  const sent = mock.calls.at(-1)!.body as { content_base64: string }
  expect(Buffer.from(sent.content_base64, 'base64').equals(Buffer.from(text))).toBe(true)
  await shot(page, info.project.name, '4-definition')

  await pick(file(text))
  await expect(notice).toContainText('同じ内容')
  await pick(file('<roms/>', 'ecu_defs.xml'))
  await expect(card).toContainText('ロガー定義（<logger>）ではありません')
  await expect(card.locator('[data-test="definition-table"]')).toContainText('logger_synthetic.xml')
  await pick(file('<logger version="371"/>', 'next.xml'))
  await expect(card.locator('[data-test="definition-table"]')).toContainText('next.xml')

  await card.locator('[data-test="definition-remove"]').click()
  await page.locator('[data-test="definition-remove-submit"]').click()
  await expect(notice).toContainText('削除しました')
  await expect(card.locator('[data-test="definition-none"]')).toBeVisible()
  expect(seen.csrfMissing).toBe(0)
})

test('ペアリング無効・管理 API エラーの表示', async ({ page }) => {
  const { mock } = await setup(page, { enrollment: false })
  await page.goto('/vehicles')
  await expect(page.locator('[data-test="enrollment-disabled"]')).toBeVisible()
  await expect(page.locator(`[data-test="vehicle-issue-${mock.vehicles[0].vehicle_id}"]`)).toBeDisabled()
  mock.failNext = { match: /^GET vehicles$/, status: 503, code: 'admin_unavailable', message: 'x' }
  await page.locator('[data-test="vehicles-refresh"]').click()
  await expect(page.locator('[data-test="state-error"]')).toContainText('管理用のサーバーに接続できません')
})

for (const admin of ['disabled', 'unavailable'] as const) {
  test(`管理 API ${admin}：メニュー非表示・操作なし・閲覧は継続`, async ({ page }, info) => {
    const { seen } = await setup(page, { admin })
    await page.goto('/')
    await expect(page.locator('[data-test="dash-latest"]')).toBeVisible()
    if (info.project.name === 'mobile') await page.getByLabel('メニュー').click()
    await expect(page.locator('[data-test="nav-calendar"]')).toBeVisible()
    await expect(page.locator('[data-test="nav-vehicle"]')).toHaveCount(0)
    await page.goto('/vehicles')
    await expect(page.locator('[data-test="admin-gate"]')).toHaveAttribute('data-admin', admin)
    await expect(page.locator('[data-test="vehicle-create"]')).toHaveCount(0)
    expect(seen.urls).toEqual([]) // no admin call is made
  })
}
