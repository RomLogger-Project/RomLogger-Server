import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { login } from './login'

// W2-A: comparison, distribution/scatter, data quality and saved presets on the
// synthetic DB (tools/synthdb.py). 2026-12-10 (JST) = morning run + start of the midnight run.
const SHOTS = process.env.E2E_SHOTS_DIR

test.beforeEach(async ({ page }) => { await login(page) })

test('比較・分布・品質・プリセット保存（合成データ）', async ({ page }, info) => {
  const external: string[] = []
  page.on('request', (r) => { const u = new URL(r.url()); if (!['127.0.0.1', 'localhost'].includes(u.hostname) && u.protocol.startsWith('http')) external.push(r.url()) })
  const shot = async (name: string) => {
    if (!SHOTS) return
    mkdirSync(SHOTS, { recursive: true })
    await page.screenshot({ path: `${SHOTS}/w2a-${info.project.name}-${name}.png`, fullPage: true })
  }

  // 1. compare two days picked in the UI
  await page.goto('/analysis/compare')
  await expect(page.locator('[data-test="analysis-tabs"]')).toBeVisible()
  for (const d of ['2026-12-10', '2026-12-12']) {
    await page.locator('[data-test="target-day"] input').fill(d)
    await page.locator('[data-test="target-day-add"]').click()
  }
  await expect(page.locator('[data-test="target-day"]').first()).toBeVisible()
  await expect(page.locator('[data-test="target-chips"] .v-chip')).toHaveCount(2)
  await page.locator('[data-test="cmp-preset-engine"]').click()
  await expect(page).toHaveURL(/params=P8/)
  const p8 = page.locator('[data-test="cmp-row"]').filter({ hasText: 'Engine Speed' })
  await expect(p8).toContainText('9,600')      // 12-10: 7200 (4 Hz) + 2400 (2 Hz, 20 min)
  await expect(p8).toContainText('3,600')      // 12-12 real run: 30 min at 2 Hz
  await expect(page.locator('[data-test="cmp-unit-conflict"]')).toContainText('P25')
  await page.locator('[data-test="cmp-overlay"] input').check()
  await expect(page.locator('[data-test="cmp-overlay-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
  await shot('1-compare')

  // 2. saved preset (localStorage holds parameter IDs only)
  await page.locator('[data-test="user-preset-save"]').click()
  await page.locator('[data-test="user-preset-name"] input').fill('E2E エンジン')
  await page.locator('[data-test="user-preset-confirm"]').click()
  const stored = await page.evaluate(() => localStorage.getItem('romlogger-web:analysis:presets:v1'))
  expect(JSON.parse(stored!)[0]).toMatchObject({ name: 'E2E エンジン', parameter_ids: expect.arrayContaining(['P8']) })
  expect(stored).not.toMatch(/"value"|"count"|9600/)
  await page.locator('[data-test="cmp-params"] .v-chip__close').first().click()
  await page.locator('[data-test="user-presets"]').click()
  await page.locator('[data-test="user-preset-item"]').filter({ hasText: 'E2E エンジン' }).click()
  await expect(page.locator('[data-test="cmp-row"]').filter({ hasText: 'Engine Speed' })).toBeVisible()

  // 3. distribution and scatter: the targets travel with the tab
  await page.locator('[data-test="tab-distribution"]').click()
  await expect(page).toHaveURL(/\/analysis\/distribution\?targets=day/)
  const url = new URL(page.url())
  url.searchParams.set('h', 'P8'); url.searchParams.set('x', 'P8'); url.searchParams.set('y', 'gnss.speed'); url.searchParams.set('tol', '250')
  await page.goto(url.pathname + url.search)
  await expect(page.locator('[data-test="hist-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-test="pair-rule"]')).toContainText('250 ms')
  await expect(page.locator('[data-test="pair-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-test="pair-stats"]')).toContainText('組にならなかった')
  await shot('2-distribution')
  await page.locator('[data-test="pair-tol"] input').fill('50')
  await page.locator('[data-test="pair-tol"] input').press('Enter')
  await expect(page.locator('[data-test="pair-stats"]')).toContainText('許容差に収まる組なし')   // never invented

  // 4. quality of the first day: the GNSS receiver gap of the morning run is visible
  await page.goto('/analysis/quality?targets=day:2026-12-10')
  await expect(page.locator('[data-test="quality-rules"]')).toContainText('途切れ')
  await expect(page.locator('[data-test="quality-stream-gnss"] [data-test="quality-gaps"]')).toContainText('1 回')
  await expect(page.locator('[data-test="quality-stream-ecu"] [data-test="quality-gaps"]')).toContainText('0 回')
  await expect(page.locator('[data-test="quality-params"]')).toContainText('P58')
  await expect(page.locator('[data-test="quality-marker"]').filter({ hasText: 'GNSS の測位なし' })).toBeVisible()
  await shot('3-quality')

  // 5. the 解析 menu entry stays active on sub views; time series tab still works
  await page.locator('[data-test="tab-series"]').click()
  await expect(page).toHaveURL(/\/analysis\/series(\?|$)/)
  expect(external).toEqual([])
})

test('試験データだけの日は値を作らない（品質・比較）', async ({ page }) => {
  await page.goto('/analysis/quality?targets=day:2026-12-15')
  await expect(page.locator('[data-test="quality-target"]')).toContainText('データなし')
  await page.goto('/analysis/compare?targets=day:2026-12-15&params=P8')
  await expect(page.locator('[data-test="cmp-row"]')).toContainText('データなし')
})

test('点検：外れた値を文とグラフで示し、判定できないものを分ける', async ({ page }, info) => {
  await page.goto('/analysis')
  const finding = page.locator('[data-test="check-finding"]')
  await expect(finding).toHaveCount(1, { timeout: 20_000 })
  await expect(finding).toContainText('ノック補正のあと、点火時期の学習値（IAM）が下がった')
  await expect(finding.locator('[data-test="check-big"]')).toHaveText('1 → 0.5')
  await expect(finding.locator('[data-test="check-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-test="check-row-knock"]')).toContainText('確認が必要')
  await expect(page.locator('[data-test="check-row-coolant"]')).toContainText('範囲内')
  await expect(page.locator('[data-test="check-skipped"]')).toContainText('目標過給圧との差')
  await expect(page.locator('[data-test="check-flow"] canvas').first()).toBeVisible({ timeout: 20_000 })
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  expect(wide).toBeLessThanOrEqual(0)
  if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: `${SHOTS}/check-${info.project.name}.png`, fullPage: true }) }
  // The chart of the time series opens with the same parameters and time.
  await page.locator('[data-test="check-open-series"]').click()
  await expect(page).toHaveURL(/\/analysis\/series\?run=.+params=E1/)
  await expect(page.locator('[data-test="analysis-chart"] canvas').first()).toBeVisible({ timeout: 20_000 })
})
