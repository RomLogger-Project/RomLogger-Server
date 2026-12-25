import { expect, test, type Page } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { CONFIRM_A, IDS, installPlansMock } from './plansMock'
import { csrfOf, login } from './login'

// Measurement plans UI (W4-B) against the real Web Console with the synthetic DB; the admin
// API is replaced by an in-browser mock of admin_api_v1_plans.md (see plansMock.ts).
const SHOTS = process.env.E2E_SHOTS_DIR

async function vehicleA(page: Page) {
  const r = await page.request.get('/api/vehicles')
  const v = (await r.json()).items[0]
  return { id: v.vehicle_id as string, name: v.display_name as string }
}
async function shot(page: Page, project: string, name: string) {
  if (!SHOTS) return
  mkdirSync(SHOTS, { recursive: true })
  await page.screenshot({ path: `${SHOTS}/plans-${project}-${name}.png`, fullPage: true })
}

test.beforeEach(async ({ page }) => { await login(page) })

test('管理APIが無効なら計測計画のメニューも操作もない', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText('合成車両A（架空）').first()).toBeVisible()
  await expect(page.getByRole('link', { name: '計測計画' })).toHaveCount(0)
  await page.goto('/plans')
  await expect(page.locator('[data-test="plans-admin-off"]')).toBeVisible()
  await expect(page.locator('[data-test="plans-new"], [data-test="approve-submit"], [data-test="plan-reject"]')).toHaveCount(0)
})

test('MCPの計画案を確認し、内容ハッシュを手入力して承認 → 端末へ配送登録', async ({ page }, info) => {
  const v = await vehicleA(page)
  const mock = installPlansMock(page, v)
  await page.goto('/plans')
  await expect(page.locator('[data-test="plans-row"]')).toHaveCount(2)
  await expect(page.locator('[data-test="plans-table"]')).toContainText('AI（MCP）')
  await shot(page, info.project.name, '1-list')

  await page.locator(`[data-test="plans-row"][data-id="${IDS.mcpDraft}"] a`).click()
  await expect(page).toHaveURL(new RegExp(`/plans/${IDS.mcpDraft}$`))
  await expect(page.locator('[data-test="plan-confirm-hash"]')).toHaveText('a1b2 c3d4 e5f6')
  // before/after and unverified parameter are explicit
  await expect(page.locator('[data-test="plan-param-P8"]')).toHaveAttribute('data-kind', 'rate_changed')
  await expect(page.locator('[data-test="plan-param-P13"]')).toHaveAttribute('data-kind', 'added')
  await expect(page.locator('[data-test="plan-param-P2"]')).toHaveAttribute('data-kind', 'removed')
  await expect(page.locator('[data-test="plan-param-P13"]')).toContainText('未確認')
  await expect(page.locator('[data-test="plan-validation"]')).toContainText('P13')
  await expect(page.locator('[data-test="step-approval"]')).toHaveAttribute('data-state', 'current')
  await expect(page.locator('[data-test="step-queued"]')).toHaveAttribute('data-state', 'todo')

  // the confirm field is empty (never auto-filled); approval stays disabled until typed + accepted
  const input = page.locator('[data-test="approve-confirm"] input')
  const submit = page.locator('[data-test="approve-submit"]')
  await expect(input).toHaveValue('')
  await expect(submit).toBeDisabled()
  await input.fill('a1b2c3d4e5f7')
  await expect(submit).toBeDisabled()
  await expect(page.locator('[data-test="approve-panel"]')).toContainText('一致しません')
  await input.fill(CONFIRM_A.toUpperCase())
  await expect(submit).toBeDisabled() // unverified parameter not accepted yet
  await page.locator('[data-test="approve-accept-unverified"] input').check()
  await expect(submit).toBeEnabled()
  await shot(page, info.project.name, '2-detail')
  await submit.click()

  await expect(page.locator('[data-test="plan-notice"]')).toContainText('承認しました')
  await expect(page.locator('[data-test="plan-notice"]')).toContainText('端末への反映はまだ')
  await expect(page.locator('[data-test="plan-state"]').first()).toHaveAttribute('data-state', 'approved')
  await expect(page.locator('[data-test="step-approval"]')).toHaveAttribute('data-state', 'done')
  await expect(page.locator('[data-test="step-queued"]')).toHaveAttribute('data-state', 'current')
  await expect(page.locator('[data-test="approve-submit"]')).toHaveCount(0)
  const approve = mock.posted.find((p) => p.path.endsWith('/approve'))!
  expect(approve.body).toEqual({ confirm_hash: CONFIRM_A, approval_seconds: 3600, accept_unverified: true, reason: null })
  expect(approve.headers['x-romlogger-csrf']).toBe(csrfOf(page))
  expect(approve.headers['x-romlogger-csrf']).not.toBe('1')

  // queue to the simulated device: "配送待ち", not delivered / applied
  await expect(page.locator('[data-test="issue-flags-off"]')).toBeVisible()
  await page.locator('[data-test="issue-submit"]').click()
  await expect(page.locator('[data-test="plan-notice"]')).toContainText('送信待ち')
  await expect(page.locator('[data-test="step-queued"]')).toContainText('送信待ち')
  await expect(page.locator('[data-test="step-device"]')).toHaveAttribute('data-state', 'todo')
  await expect(page.locator('[data-test="plan-commands"]')).toContainText('端末からの報告なし')
  await expect(page.locator('[data-test="issue-submit"]')).toHaveCount(0)
  await expect(page.locator('[data-test="issue-all-queued"]')).toBeVisible()
  expect(mock.posted.find((p) => p.path.endsWith('/issue'))!.body).toEqual({ device_id: IDS.device, expires_in_seconds: 900, expected_profile_revision_id: null })

  // revoke with confirmation
  await page.locator('[data-test="plan-revoke"]').click()
  await page.locator('[data-test="confirm-reason"] input').fill('試験終了')
  await page.locator('[data-test="confirm-ok"]').click()
  await expect(page.locator('[data-test="plan-notice"]')).toContainText('送信を取り消しました')
  await expect(page.locator('[data-test="plan-state"]').first()).toHaveAttribute('data-state', 'revoked')
  await expect(page.locator('[data-test="plan-no-actions"]')).toBeVisible()
  await shot(page, info.project.name, '3-revoked')
})

test('検証エラーの案は承認できず、却下できる', async ({ page }) => {
  const v = await vehicleA(page)
  const mock = installPlansMock(page, v)
  await page.goto(`/plans/${IDS.badDraft}`)
  await expect(page.locator('[data-test="plan-cannot-approve"]')).toBeVisible()
  await expect(page.locator('[data-test="approve-submit"]')).toHaveCount(0)
  await expect(page.locator('[data-test="plan-validation"]')).toContainText('10 Hz')
  await page.locator('[data-test="plan-reject"]').click()
  await page.locator('[data-test="confirm-cancel"]').click()
  expect(mock.posted).toHaveLength(0)
  await page.locator('[data-test="plan-reject"]').click()
  await page.locator('[data-test="confirm-ok"]').click()
  await expect(page.locator('[data-test="plan-state"]').first()).toHaveAttribute('data-state', 'rejected')
  await expect(page.locator('[data-test="step-approval"]')).toHaveAttribute('data-state', 'stopped')
  expect(mock.posted.map((p) => p.path)).toEqual([`plans/${IDS.badDraft}/reject`])
})

test('承認が拒否されたら成功表示を出さない', async ({ page }) => {
  const v = await vehicleA(page)
  installPlansMock(page, v, { failApprove: true, simulatedDevices: false })
  await page.goto(`/plans/${IDS.mcpDraft}`)
  await page.locator('[data-test="approve-confirm"] input').fill(CONFIRM_A)
  await page.locator('[data-test="approve-accept-unverified"] input').check()
  await page.locator('[data-test="approve-submit"]').click()
  await expect(page.locator('[data-test="plan-notice"]')).toContainText('承認できませんでした')
  await expect(page.locator('[data-test="plan-notice"]')).not.toContainText('承認しました')
  await expect(page.locator('[data-test="plan-state"]').first()).toHaveAttribute('data-state', 'draft')
})

test('配送を許可した端末がない承認済み計画には配送ボタンを置かない', async ({ page }) => {
  const v = await vehicleA(page)
  installPlansMock(page, v, { simulatedDevices: false })
  await page.goto(`/plans/${IDS.mcpDraft}`)
  await page.locator('[data-test="approve-confirm"] input').fill(CONFIRM_A)
  await page.locator('[data-test="approve-accept-unverified"] input').check()
  await page.locator('[data-test="approve-submit"]').click()
  await expect(page.locator('[data-test="issue-none"]')).toBeVisible()
  await expect(page.locator('[data-test="issue-submit"]')).toHaveCount(0)
})

test('承認なしで計測を変更できる：検証に通らない内容は理由を示し、通れば配送待ちになる', async ({ page }, info) => {
  const v = await vehicleA(page)
  const mock = installPlansMock(page, v)
  await page.goto(`/plans/${IDS.mcpDraft}`)
  await page.locator('[data-test="plan-use"]').click()
  await expect(page.locator('[data-test="draft-rate-P13"] input')).toHaveValue('5')
  const submit = page.locator('[data-test="apply-submit"]')
  await submit.click()                                   // P8 10 Hz + P13 5 Hz
  await expect(page.locator('[data-test="apply-refused"]')).toContainText('変更していません')
  await expect(page.locator('[data-test="apply-refused"]')).toContainText('周期が混在')
  await shot(page, info.project.name, '5-refused')
  await page.locator('[data-test="draft-rate-P8"] input').fill('5')
  await submit.click()
  await expect(page).toHaveURL(new RegExp(`/plans/${IDS.newDraft}$`))
  await expect(page.locator('[data-test="step-queued"]')).toHaveAttribute('data-state', 'current')
  await expect(page.locator('[data-test="step-approval"]')).toContainText('自動で受付')
  await expect(page.locator('[data-test="plan-history"]')).toContainText('自動で受付')
  await expect(page.locator('[data-test="approve-panel"], [data-test="issue-submit"]')).toHaveCount(0)
  await shot(page, info.project.name, '6-direct')
  expect(mock.posted.map((p) => p.path)).toEqual(['plans/apply', 'plans/apply'])
  expect(mock.posted[1].body).toEqual({
    vehicle_id: v.id, purpose: '加速時の点火時期を確認（AI提案）', device_id: null,
    parameters: [{ parameter_id: 'P8', rate_hz: 5 }, { parameter_id: 'P13', rate_hz: 5 }],
  })
})

test('下書きを作成すると詳細へ移る', async ({ page }, info) => {
  const v = await vehicleA(page)
  const mock = installPlansMock(page, v)
  await page.goto('/plans/new')
  await expect(page.locator('[data-test="draft-row-P8"]')).toBeVisible()
  await expect(page.locator('[data-test="draft-pick-P99"] input')).toBeDisabled()
  await expect(page.locator('[data-test="draft-row-gnss.speed"]')).toContainText('未確認')
  await expect(page.locator('[data-test="draft-save"]')).toBeDisabled()
  await page.locator('[data-test="draft-purpose"] input').fill('  回転数の確認  ')
  await page.locator('[data-test="draft-pick-P8"] input').check()
  await page.locator('[data-test="draft-rate-P8"] input').fill('20')
  await expect(page.locator('[data-test="draft-check"]')).toContainText('上限 10 Hz')
  await expect(page.locator('[data-test="draft-save"]')).toBeDisabled()
  await page.locator('[data-test="draft-rate-P8"] input').fill('5')
  await page.locator('[data-test="draft-pick-P13"] input').check()
  await expect(page.locator('[data-test="draft-check"]')).toContainText('P13: 読み取れるか未確認')
  await shot(page, info.project.name, '4-draft')
  await page.locator('[data-test="draft-save"]').click()
  await expect(page).toHaveURL(new RegExp(`/plans/${IDS.newDraft}$`))
  await expect(page.locator('[data-test="plan-state"]').first()).toHaveAttribute('data-state', 'draft')
  await expect(page.locator('[data-test="approve-confirm"] input')).toHaveValue('')
  expect(mock.posted[0].body).toEqual({
    vehicle_id: v.id, purpose: '回転数の確認',
    parameters: [{ parameter_id: 'P8', rate_hz: 5 }, { parameter_id: 'P13', rate_hz: null }],
    base_plan_revision_id: null, expires_in_seconds: 3600,
  })
})
