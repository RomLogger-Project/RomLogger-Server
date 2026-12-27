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

  // 2. Calendar: midnight run on both days; a day with test data only looks empty
  await page.goto('/calendar?month=2026-12')
  await expect(page.locator('[data-test="cal-day-2026-12-10"]')).toHaveAttribute('data-class', 'real_only')
  await expect(page.locator('[data-test="cal-day-2026-12-12"]')).toHaveAttribute('data-class', 'real_only')
  await expect(page.locator('[data-test="cal-day-2026-12-15"]')).toHaveAttribute('data-class', 'none')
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
  await expect(page.locator('[data-test="check-none"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-test="check-row-iam"]')).toContainText('範囲内')
  await page.locator('[data-test="tab-series"]').click()
  await page.locator('[data-test="preset-engine"]').click()
  await expect(page.locator('[data-test="analysis-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-test="analysis-stats"]')).toContainText('Engine Speed')
  await expect(page.locator('[data-test="analysis-stats"]')).toContainText('7,200')
  await page.locator('[data-test="preset-knock_fuel"]').click()
  await expect(page.locator('[data-test="analysis-stats"]')).toContainText('720') // P58 missing count
  await page.locator('[data-test="preset-motion"]').click()
  await expect(page.locator('[data-test="preset-note"]')).toContainText('重力')
  await shot('3-analysis')
  const runId = new URL(page.url()).searchParams.get('run')!

  // 4. Trips of that run: GNSS gap gives 2 segments, map without external tiles
  await page.goto(`/trips?run=${runId}`)
  await expect(page.locator('[data-test="trip-map"]')).toBeVisible()
  await expect(page.locator('[data-test="trip-distance"]').first()).toContainText('km')
  await expect(page.locator('[data-test="trip-map"] path.leaflet-interactive').first()).toBeVisible()
  await expect(page.locator('.leaflet-tile')).toHaveCount(0)
  await shot('4-trips')
  // 4a. An empty day names the vehicle; pressing "today" again asks the server again
  await page.goto('/trips')
  await page.locator('[data-test="trip-today"]').click()
  await expect(page.locator('[data-test="state-empty"]')).toContainText('合成')
  const again = page.waitForResponse((r) => r.url().includes('/trips?'))
  await page.locator('[data-test="trip-today"]').click()
  expect((await again).status()).toBe(200)
  // 4b. A recording that crosses midnight, alone on its second day, can be opened as a whole
  await page.goto('/trips?date=2026-12-11')
  await expect(page.locator('[data-test="trip-item"]')).toHaveCount(1)
  await expect(page.locator('[data-test="trip-midnight"]')).toBeVisible()
  await page.locator('[data-test="trip-only"]').click()
  await expect(page).toHaveURL(/\/trips\?run=/)
  await expect(page.locator('[data-test="trip-distance"]').first()).toContainText('km')

  // 5. Export of the run (position excluded by default): a ZIP unless compression is turned off
  await page.goto(`/export?run=${runId}`)
  const link = page.locator('[data-test="export-download"]')
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', /export\.zip\?data=real&run_id=/)
  const runZip = await page.request.get((await link.getAttribute('href'))!)
  expect(runZip.status()).toBe(200)
  expect((await runZip.body()).subarray(0, 2).toString()).toBe('PK')
  await shot('5-export-zip')
  await page.getByLabel('ZIP に圧縮する').uncheck()
  await expect(link).toHaveAttribute('href', /export\.csv\?/)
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

test('端末は名前で表示される', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('[data-test="dash-vehicle"]')).toContainText('Test phone')
})

test('合成データは画面に出ない', async ({ page }) => {
  // A browser that used the old switch must not keep showing synthetic data.
  await page.goto('/')
  await page.evaluate(() => localStorage.setItem('romlogger-web:ui:v1', JSON.stringify({ testData: true, dataClass: 'synthetic' })))
  // No switch, no label, and a day with synthetic data only has no runs.
  for (const p of ['/', '/calendar?month=2026-12&date=2026-12-15', '/analysis', '/trips?date=2026-12-12', '/export', '/info?dev=1']) {
    await page.goto(p)
    await expect(page.locator('.v-main .v-card').first()).toBeVisible()
    await expect(page.locator('[data-test="data-class"], [data-test="export-data-class"], [data-test="info-test-data"]')).toHaveCount(0)
    const text = (await page.locator('body').innerText()).replaceAll('合成車両', '') // the fictional vehicle name of the test DB
    expect(text, p).not.toMatch(/合成|試験データ|実測/)
  }
  await page.goto('/calendar?month=2026-12&date=2026-12-15')
  await expect(page.locator('[data-test="cal-day-runs"]')).toContainText('この日の記録はありません')
})

test('情報ページは契約状態と地図タイル既定OFFを示す', async ({ page }) => {
  await page.goto('/info')
  await expect(page.getByText('0022_run_time_index').first()).toBeVisible()
  await expect(page.getByText('OpenStreetMap').first()).toBeVisible()
})

test('メニューから開いた画面は最新の記録から始められる', async ({ page }) => {
  // The page title is readable next to the vehicle selection (phones included).
  await page.goto('/calendar')
  const title = page.locator('.v-app-bar-title')
  await expect(title).toContainText('ログカレンダー')
  expect(await title.evaluate((e) => { const t = e.querySelector('.v-toolbar-title__placeholder') ?? e; return t.scrollWidth <= t.clientWidth })).toBe(true)
  await expect(page.locator('[data-test="vehicle-select"]')).toBeInViewport({ ratio: 1 })
  // Calendar: the day of the latest run is already open.
  await expect(page).toHaveURL(/month=2026-12&date=2026-12-16/)
  await expect(page.locator('[data-test="cal-day-runs"] [data-test="run-card"]')).toHaveCount(1)
  // Analysis: the newest recording with real engine values is checked at once.
  await page.goto('/analysis')
  await expect(page).toHaveURL(/\/analysis\?run=/)
  await expect(page.locator('[data-test="check-finding"]')).toHaveCount(1, { timeout: 20_000 })
  // Time series: one click shows it.
  await page.goto('/analysis/series')
  await page.locator('[data-test="show-latest"]').click()
  await expect(page).toHaveURL(/run=.+preset=engine|preset=engine.+run=/)
  await expect(page.locator('[data-test="analysis-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
  // Small print is really smaller than the body text (Vuetify 4 has no text-caption of its own).
  const px = await page.locator('.text-caption').first().evaluate((e) => getComputedStyle(e).fontSize)
  expect(px).toBe('12px')
})

test('背景地図を切り替えても、地図は枠の中に収まる', async ({ page }, info) => {
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkqPpfDwAEUgHqYVnNkgAAAABJRU5ErkJggg==', 'base64')
  await page.route('https://tile.openstreetmap.org/**', (r) => r.fulfill({ contentType: 'image/png', body: png }))
  await page.goto('/trips?date=2026-12-10')
  const map = page.locator('[data-test="trip-map"]')
  // Leaflet keeps its own classes on this element; losing them lets the tiles cover the speed chart.
  const clipped = async () => {
    await expect(map).toHaveClass(/leaflet-container/)
    await expect(map).toHaveCSS('overflow', 'hidden')
  }
  await expect(map).toBeVisible()
  await clipped()
  const toggle = page.locator('[data-test="tiles-toggle"] input')
  await toggle.click()
  await page.locator('[data-test="tiles-accept"]').click()
  await expect(page.locator('.leaflet-tile').first()).toBeVisible()
  await clipped()
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true })
    await page.screenshot({ path: `${SHOTS}/e2e-${info.project.name}-6-trips-tiles.png`, fullPage: true })
  }
  await toggle.click()
  await expect(page.locator('.leaflet-tile')).toHaveCount(0)
  await clipped()
})
