import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { AdminMock } from '../src/features/vehicles/mock/adminMock'
import { login } from './login'
import { pickOption } from './pickOption'
import { IDS, installPlansMock } from './plansMock'

// English screens: no Japanese may be left except the names stored in the test database.
const SHOTS = process.env.E2E_SHOTS_DIR
const JAPANESE = /[ぁ-んァ-ヶ一-龠、。（）：]/
/** Names stored in the test database and the mocks. */
const TEST_DATA = /合成(テスト)?車両[A-Z]（架空）|加速時の点火時期を確認（AI提案）|上限超過の案/g

test.use({ locale: 'en-US' })

/** Visible text and the attributes read aloud or shown as hints. */
async function leftovers(page: Page): Promise<string[]> {
  const texts = await page.evaluate(() => {
    const out = document.body.innerText.split('\n')
    for (const e of document.querySelectorAll('[title],[aria-label],[placeholder],[alt]')) {
      for (const a of ['title', 'aria-label', 'placeholder', 'alt']) out.push(e.getAttribute(a) ?? '')
    }
    return [...out, document.title]
  })
  return [...new Set(texts.map((t) => t.replace(TEST_DATA, '').trim()).filter((t) => JAPANESE.test(t) && t !== '日本語'))]
}

test('英語の画面に日本語が残らず、設定で日本語へ切り替えられる', async ({ page }, info) => {
  await page.goto('/login')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await expect(page.locator('[data-test="login-card"]')).toContainText('Log in')
  expect(await leftovers(page)).toEqual([])

  await login(page)
  const vehicle = (await (await page.request.get('/api/vehicles')).json()).items[0]
  const run = (await (await page.request.get(`/api/vehicles/${vehicle.vehicle_id}/runs?data=real`)).json()).items.at(-1).run_id
  installPlansMock(page, { id: vehicle.vehicle_id, name: vehicle.display_name })
  const pages = ['/', '/calendar?month=2026-12&date=2026-12-10', `/runs/${run}`, `/analysis?run=${run}`, '/analysis', `/analysis/series?run=${run}`, '/analysis/compare?targets=day:2026-12-10,day:2026-12-12&params=P8,P25', '/analysis/distribution?targets=day:2026-12-10', '/analysis/quality?targets=day:2026-12-10',
    '/trips?date=2026-12-10', '/export', '/info', '/settings/access', '/plans', `/plans/${IDS.mcpDraft}`, '/plans/new']
  for (const [i, p] of pages.entries()) {
    await page.goto(p)
    await expect(page.locator('.v-main .v-card, .v-main table').first(), p).toBeVisible()
    await page.waitForLoadState('networkidle')
    expect.soft(await leftovers(page), p).toEqual([])
    if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: `${SHOTS}/en-${info.project.name}-${i}.png`, fullPage: true }) }
  }

  await page.goto('/info')
  await page.locator('[data-test="language-select"]').click()
  await pickOption(page, '日本語')
  await expect(page.locator('html')).toHaveAttribute('lang', 'ja')
  await expect(page.locator('[data-test="info-settings"]')).toContainText('表示設定')
  await page.reload()
  await expect(page.locator('[data-test="info-settings"]')).toContainText('表示設定')
})

test('英語の車両・端末の画面に日本語が残らない', async ({ page }) => {
  await login(page)
  const mock = new AdminMock({ enrollment: true }).seed()
  await page.route('**/api/status', async (route) => {
    const r = await route.fetch()
    await route.fulfill({ response: r, json: { ...(await r.json()), admin: 'ok' } })
  })
  await page.route('**/api/admin/**', async (route) => {
    const url = new URL(route.request().url())
    const r = mock.handle(route.request().method(), url.pathname.replace('/api/admin/', '') + url.search, undefined)
    await route.fulfill({ status: r.status, json: r.body as object })
  })
  for (const p of ['/vehicles', `/vehicles/${mock.vehicles[0].vehicle_id}`, '/vehicles/devices']) {
    await page.goto(p)
    await expect(page.locator('.v-main .v-card, .v-main table').first(), p).toBeVisible()
    await page.waitForLoadState('networkidle')
    expect.soft(await leftovers(page), p).toEqual([])
  }
})
