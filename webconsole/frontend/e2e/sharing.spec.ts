// Sharing a vehicle and what users who are not owners see (vehicle_access_v1.md).
// Runs without a backend (authMock + AdminMock); the server rules are tested in the backend.
import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { AdminMock } from '../src/features/vehicles/mock/adminMock'
import { installAuthMock, OWNER, VEHICLE, VIEWER, type AuthMockOptions } from './authMock'

const SHOTS = process.env.E2E_SHOTS_DIR
async function shot(page: Page, project: string, name: string) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: `${SHOTS}/sharing-${project}-${name}.png`, fullPage: true, animations: 'disabled' })
}
const VID = VEHICLE.vehicle_id

async function setup(page: Page, opts: AuthMockOptions) {
  await installAuthMock(page, opts)
  const admin = new AdminMock()
  admin.addVehicle(VEHICLE.display_name).vehicle_id = VID
  const shares: any[] = [{ user_id: 'u-boss', username: 'garage-owner', disabled: false, role: 'manager', show_position: true, allow_ai: true, expires_at: null, expired: false, active_devices: 1 }]
  const removedAsked = { count: 0 }
  await page.route('**/api/admin/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.replace('/api/admin/', '')
    const body = req.postDataJSON()
    if (path === 'vehicles/removed') removedAsked.count += 1
    if (path === `vehicles/${VID}/access`) {
      const i = shares.findIndex((s) => s.user_id === body.user_id)
      const s = { username: VIEWER.username, disabled: false, expired: false, active_devices: 0, ...body }
      if (i < 0) shares.push(s); else shares[i] = { ...shares[i], ...body }
      return route.fulfill({ json: { status: 'ok' } })
    }
    if (path === `vehicles/${VID}/access/remove`) {
      shares.splice(shares.findIndex((s) => s.user_id === body.user_id), 1)
      return route.fulfill({ json: { status: 'ok' } })
    }
    const r = admin.handle(req.method(), path + url.search, body)
    return route.fulfill({ status: r.status, json: r.body })
  })
  await page.route(`**/api/vehicles/${VID}/access`, (route) => route.fulfill({ json: { items: shares } }))
  await page.route(`**/api/vehicles/${VID}/access/user**`, (route) => (
    new URL(route.request().url()).searchParams.get('username') === VIEWER.username
      ? route.fulfill({ json: { user_id: VIEWER.id, username: VIEWER.username } })
      : route.fulfill({ status: 404, json: { error: { code: 'user_not_found', message: 'このユーザー名の利用者は見つかりません' } } })))
  return { shares, removedAsked }
}

test('オーナーが期限つきで共有し、変更し、やめる', async ({ page }, info) => {
  const { shares } = await setup(page, { loggedInAs: { username: OWNER.username, method: 'local' } })
  await page.goto(`/vehicles/${VID}`)
  await expect(page.locator('[data-test="share-row-garage-owner"]')).toContainText('管理')
  await page.locator('[data-test="share-add"]').click()
  await page.locator('[data-test="share-username"] input').fill('nobody')
  await page.locator('[data-test="share-save"]').click()
  await expect(page.locator('[data-test="share-error"]')).toContainText('見つかりません')
  await page.locator('[data-test="share-username"] input').fill(VIEWER.username)
  await expect(page.locator('[data-test="share-error"]')).toHaveCount(0)
  await expect(page.locator('[data-test="share-save"]')).toHaveCSS('opacity', '1')
  await page.locator('[data-test="share-until"] input').fill('2099-12-31')
  await shot(page, info.project.name, 'dialog')
  await page.locator('[data-test="share-save"]').click()
  const row = page.locator(`[data-test="share-row-${VIEWER.username}"]`)
  await expect(row).toContainText('見せない')
  expect(shares[1]).toMatchObject({ user_id: VIEWER.id, role: 'viewer', show_position: false, allow_ai: false, expires_at: '2099-12-31T14:59:59Z' })
  await shot(page, info.project.name, 'card')
  await page.locator(`[data-test="share-edit-${VIEWER.username}"]`).click()
  await page.locator('[data-test="share-position"] input').check()
  await page.locator('[data-test="share-save"]').click()
  await expect(row).toContainText('見せる')
  await page.locator('[data-test="share-remove-garage-owner"]').click()
  await expect(page.locator('[data-test="share-devices"]')).toContainText('1 台')
  await page.locator('[data-test="share-stop"]').click()
  await expect(page.locator('[data-test="share-row-garage-owner"]')).toHaveCount(0)
})

test('車両の管理者は車両を管理できるが、削除・サーバー設定・管理者の変更はできない', async ({ page }) => {
  const { removedAsked } = await setup(page, { loggedInAs: { username: VIEWER.username, method: 'local' }, access: { role: 'manager', show_position: true } })
  await page.goto('/vehicles')
  await expect(page.locator(`[data-test="vehicle-row-${VID}"]`)).toBeVisible()
  await expect(page.locator(`[data-test="vehicle-remove-${VID}"]`)).toHaveCount(0)
  await page.locator('[data-test="vehicle-link"]').click()
  await expect(page.locator('[data-test="share-row-garage-owner"]')).toBeVisible()
  await expect(page.locator('[data-test="share-edit-garage-owner"]')).toHaveCount(0)
  await expect(page.locator('[data-test="vehicle-remove"]')).toHaveCount(0)
  await page.locator('[data-test="share-add"]').click()
  await expect(page.locator('[data-test="share-viewer"]')).toBeVisible()
  await expect(page.locator('[data-test="share-manager"]')).toHaveCount(0)
  expect(removedAsked.count).toBe(0)
  await page.goto('/settings/server')
  await expect(page).toHaveURL(/\/$/)
})

test('閲覧だけの利用者には管理画面の代わりに説明を出す', async ({ page }, info) => {
  await setup(page, { loggedInAs: { username: VIEWER.username, method: 'local' } })
  await page.goto('/export')
  await expect(page.locator('[data-test="export-position-not-shared"]')).toBeVisible()
  await expect(page.locator('[data-test="export-position"]')).toHaveCount(0)
  for (const path of ['/vehicles', `/vehicles/${VID}`, '/plans', '/display']) {
    await page.goto(path)
    await expect(page.locator('[data-test="view-only"]')).toBeVisible()
  }
  await shot(page, info.project.name, 'view-only')
})

test('共有された車両がない利用者には、依頼先を示す', async ({ page }) => {
  await setup(page, { loggedInAs: { username: VIEWER.username, method: 'local' }, access: null })
  await page.goto('/')
  await expect(page.getByText('あなたに共有された車両がありません')).toBeVisible()
})
