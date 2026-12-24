import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { login } from './login'

const SHOTS = process.env.E2E_SHOTS_DIR // optional: save screenshots of the flow

test.beforeEach(async ({ page }) => { await login(page) })

test('日付 → run → 解析 → 走行履歴 → CSV（外部通信なし）', async ({ page }, info) => {
  const external: string[] = []
  const cspErrors: string[] = []
  page.on('request', (r) => { const u = new URL(r.url()); if (!['127.0.0.1', 'localhost'].includes(u.hostname) && u.protocol.startsWith('http')) external.push(r.url()) })
  page.on('console', (m) => { if (m.type() === 'error' && /Content Security Policy/i.test(m.text())) cspErrors.push(m.text()) })
  const shot = async (name: string) => {
    if (!SHOTS) return
    mkdirSync(SHOTS, { recursive: true })
    await page.screenshot({ path: `${SHOTS}/e2e-${info.project.name}-${name}.png`, fullPage: true })
  }

  // 1. Dashboard
  await page.goto('/')
  await expect(page.getByText('合成車両A（架空）').first()).toBeVisible()
  await expect(page.locator('[data-test="dash-latest"]')).toBeVisible()
  await expect(page.getByText('オンライン')).toHaveCount(0)
  await shot('1-dashboard')

  // 2. Calendar: day classes, midnight run on both days, synthetic-only day
  await page.goto('/calendar?month=2026-12')
  await expect(page.locator('[data-test="cal-day-2026-12-10"]')).toHaveAttribute('data-class', 'real_only')
  await expect(page.locator('[data-test="cal-day-2026-12-12"]')).toHaveAttribute('data-class', 'mixed')
  await expect(page.locator('[data-test="cal-day-2026-12-15"]')).toHaveAttribute('data-class', 'synthetic_only')
  await expect(page.locator('[data-test="cal-day-2026-12-13"]')).toHaveAttribute('data-class', 'none')
  await page.locator('[data-test="cal-day-2026-12-11"]').click()
  await expect(page.locator('[data-test="cal-day-runs"] [data-test="badge-midnight"]').first()).toBeVisible()
  await page.locator('[data-test="cal-day-2026-12-10"]').click()
  await expect(page).toHaveURL(/date=2026-12-10/)
  const rows = page.locator('[data-test="cal-day-runs"] [data-test="run-action-analysis"]')
  await expect(rows).toHaveCount(2)
  await shot('2-calendar')

  // 3. Analysis of the morning run (last row = earliest start, list is newest first)
  await rows.last().click()
  await expect(page).toHaveURL(/\/analysis\?run=/)
  await page.locator('[data-test="preset-engine"]').click()
  await expect(page.locator('[data-test="analysis-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-test="analysis-stats"]')).toContainText('Engine Speed')
  await expect(page.locator('[data-test="analysis-stats"]')).toContainText('7,200')
  await page.locator('[data-test="preset-knock_fuel"]').click()
  await expect(page.locator('[data-test="analysis-stats"]')).toContainText('720') // P58 missing count
  await page.locator('[data-test="preset-motion"]').click()
  await expect(page.locator('[data-test="preset-note"]')).toContainText('横G')
  await shot('3-analysis')
  const runId = new URL(page.url()).searchParams.get('run')!

  // 4. Trips of that run: GNSS gap gives 2 segments, map without external tiles
  await page.goto(`/trips?run=${runId}`)
  await expect(page.locator('[data-test="trip-map"]')).toBeVisible()
  await expect(page.locator('[data-test="trip-distance"]').first()).toContainText('km')
  await expect(page.locator('[data-test="trip-map"] path.leaflet-interactive').first()).toBeVisible()
  await expect(page.locator('.leaflet-tile')).toHaveCount(0)
  await shot('4-trips')

  // 5. CSV export of the run (position excluded by default)
  await page.goto(`/export?run=${runId}`)
  const link = page.locator('[data-test="export-download"]')
  await expect(link).toBeVisible()
  const href = await link.getAttribute('href')
  expect(href).toContain(`run_id=${runId}`)
  expect(href).not.toContain('include_position')
  // pre-check: row count and size shown before the download
  const est = page.locator('[data-test="export-estimate"] .v-alert')
  await expect(est).toHaveAttribute('data-level', 'ok')
  await expect(est).toContainText('行')
  await expect(est).toContainText('MB')
  const res = await page.request.get(href!)
  expect(res.status()).toBe(200)
  const text = await res.text()
  expect(text.split('\n')[0]).toContain('record_id,run_id,segment_id,record_kind')
  expect(text).not.toContain('gnss.latitude')
  await shot('5-export')
  // 5b. Everything as one ZIP: the default when the page is opened from the menu
  await page.goto('/export')
  await expect(link).toHaveAttribute('href', /export\.zip\?data=real$/)
  await expect(page.locator('[data-test="export-params"]')).toHaveCount(0)
  await expect(est).toContainText('ZIP')
  const zip = await page.request.get((await link.getAttribute('href'))!)
  expect(zip.status()).toBe(200)
  expect((await zip.body()).subarray(0, 2).toString()).toBe('PK')
  await shot('5b-export-all')
  // 5c. RomRaider format: items, markers and position do not apply
  await page.getByLabel('RomRaider 形式（ECU のみ）').check()
  await expect(link).toHaveAttribute('href', /export\.zip\?format=romraider&data=real$/)
  await expect(page.locator('[data-test="export-position"]')).toHaveCount(0)
  await expect(page.locator('[data-test="export-format-romraider"]')).toBeVisible()
  await expect(est).toContainText('ZIP')
  const rr = await page.request.get((await link.getAttribute('href'))!)
  expect(rr.status()).toBe(200)
  expect((await rr.body()).toString('latin1')).toContain('romraiderlog_')
  await shot('5c-export-romraider')

  expect(external, 'no external requests with tiles off').toEqual([])
  expect(cspErrors).toEqual([])
})

test('合成のみの日は実測表示で混ざらない', async ({ page }) => {
  await page.goto('/calendar?month=2026-12&date=2026-12-15')
  await expect(page.locator('[data-test="cal-day-runs"]')).toContainText('合成のみ')
  await page.locator('[data-test="cal-only-current"] input').check()
  await expect(page.locator('[data-test="cal-day-2026-12-15"]')).not.toHaveAttribute('data-class', 'synthetic_only')
})

test('情報ページは契約状態と地図タイル既定OFFを示す', async ({ page }) => {
  await page.goto('/info')
  await expect(page.getByText('0009_admin_audit').first()).toBeVisible()
  await expect(page.getByText(/OpenStreetMap|外部タイル/).first()).toBeVisible()
})
