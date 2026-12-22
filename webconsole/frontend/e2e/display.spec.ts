import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { csrfOf, login } from './login'

// Display requests (S12, #94) against the real Web Console with the synthetic DB; the admin API
// is replaced by an in-browser mock of display_delivery_v1.md §8.
const PLAN = '00000000-0000-4000-8000-00000000000a'
const SHOTS = process.env.E2E_SHOTS_DIR

test('表示を要求し、保留を確認して取り消す', async ({ page }, info) => {
  await login(page)
  const vehicle = (await (await page.request.get('/api/vehicles')).json()).items[0].vehicle_id as string
  const posted: { path: string; body: any }[] = []
  const rows: any[] = []
  await page.route('**/api/status', async (route) => {
    const r = await route.fetch()
    await route.fulfill({ response: r, json: { ...(await r.json()), admin: 'ok' } })
  })
  await page.route('**/api/admin/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname.replace('/api/admin/', '')
    if (req.method() === 'POST') {
      if (req.headers()['x-romlogger-csrf'] !== csrfOf(page)) return route.fulfill({ status: 403, json: { error: { code: 'csrf_rejected', message: 'x' } } })
      const body = req.postDataJSON()
      posted.push({ path, body })
      if (path.endsWith('/cancel')) { Object.assign(rows[0], { outcome: 'cancelled', reason: 'cancelled_by_requester', can_cancel: false }); return route.fulfill({ json: { state: 'cancelled', audit_recorded: true } }) }
      if (body.preset_id === 'engine') return route.fulfill({ json: { accepted: false, reason: 'no_permitted_device', message: 'x', audit_recorded: true } })
      rows.unshift({
        display_request_id: `00000000-0000-4000-8000-0000000000f${rows.length}`, device_id: PLAN, outcome: 'held', reason: 'stop_state_unknown', source: 'custom',
        preset: { presetId: 'custom', version: 1, name: body.name, widgets: body.widgets.map((w: any) => ({ ...w, label: 'BOOST', unit: 'kPa', style: 'ANALOG' })) },
        after_plan_revision_id: body.after_plan_revision_id, requested_by: { origin: 'web_admin', hint: 'aaaaaaaaaaaa' },
        issued_at: '2026-12-22T00:00:00Z', expires_at: '2026-12-22T01:00:00Z', updated_at: '2026-12-22T00:00:00Z', can_cancel: true,
      })
      return route.fulfill({ json: { accepted: true, state: 'queued', display_request_id: rows[0].display_request_id, audit_recorded: true } })
    }
    if (path === 'display/options') {
      return route.fulfill({ json: {
        presets: [{ preset_id: 'standard', name: 'Standard', parameter_ids: ['ecu.boost'] }, { preset_id: 'engine', name: 'Engine', parameter_ids: ['ecu.boost', 'ecu.iam'] }],
        items: [{ parameter_id: 'ecu.boost', name: 'Manifold Relative Pressure', unit: 'kPa', availability: 'unknown', range_required: false },
          { parameter_id: 'gnss.altitude', name: 'gnss.altitude', unit: 'm', availability: 'defined', range_required: true }],
        limits: { max_widgets: 12, max_name: 40 },
      } })
    }
    if (path === 'display/requests') return route.fulfill({ json: { requests: rows } })
    if (path === 'plans') return route.fulfill({ json: { plans: [{ plan_revision_id: PLAN, purpose: '過給圧の計測' }], truncated: false } })
    return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'x' } } })
  })
  const pick = async (field: string, option: string) => {
    await page.locator(`[data-test="${field}"]`).click()
    await page.getByRole('option', { name: option }).click()
  }

  await page.goto('/display')
  await expect(page.getByText('まだ要求はありません')).toBeVisible()
  await pick('display-choice', 'Engine')
  await page.locator('[data-test="display-submit"]').click()
  await expect(page.locator('[data-test="display-notice"]')).toContainText('変更していません')

  await pick('display-choice', '項目を選ぶ')
  await expect(page.locator('[data-test="display-submit"]')).toBeDisabled()
  await page.locator('[data-test="display-name"] input').fill('過給圧')
  await page.locator('[data-test="display-items"]').click()
  await expect(page.getByRole('option')).toHaveCount(1)        // items without a default range are not offered
  await page.getByRole('option', { name: 'Manifold' }).click()
  await page.keyboard.press('Escape')
  await pick('display-after', '過給圧の計測')
  await page.locator('[data-test="display-submit"]').click()
  await expect(page.locator('[data-test="display-notice"]')).toContainText('端末が反映するまで表示は変わりません')
  await expect(page.locator('[data-test="display-row"]')).toContainText('停車を確認できない')
  expect(posted[1].body).toEqual({ vehicle_id: vehicle, name: '過給圧', widgets: [{ parameterId: 'ecu.boost' }], after_plan_revision_id: PLAN, device_id: null, expires_in_seconds: 3600 })
  if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: `${SHOTS}/display-${info.project.name}.png`, fullPage: true }) }

  await page.locator('[data-test="display-cancel"]').click()
  await expect(page.locator('[data-test="display-row"]')).toHaveAttribute('data-outcome', 'cancelled')
  await expect(page.locator('[data-test="display-cancel"]')).toHaveCount(0)
})
