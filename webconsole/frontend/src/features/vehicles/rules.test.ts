import { describe, expect, it } from 'vitest'
import { AdminError } from '@/shared/adminClient'
import { adminErrorMessage, checkDisplayName, fmtCountdown, secondsLeft, shortId } from './rules'

describe('checkDisplayName', () => {
  it('trims and accepts 1–80 chars', () => {
    expect(checkDisplayName('  合成車両  ')).toEqual({ ok: true, value: '合成車両' })
    expect(checkDisplayName('あ'.repeat(80)).ok).toBe(true)
  })
  it('rejects empty, too long and control characters', () => {
    expect(checkDisplayName('   ').ok).toBe(false)
    expect(checkDisplayName('あ'.repeat(81)).ok).toBe(false)
    expect(checkDisplayName('a\tb').ok).toBe(false)
    expect(checkDisplayName('a\nb').ok).toBe(false)
    expect(checkDisplayName('a\u0085b').ok).toBe(false)
  })
  it('counts code points, not UTF-16 units', () => {
    expect(checkDisplayName('🚗'.repeat(80)).ok).toBe(true)
  })
})

describe('countdown', () => {
  it('never goes negative and formats m:ss', () => {
    const now = Date.parse('2026-12-21T01:00:00Z')
    expect(secondsLeft('2026-12-21T01:05:00+00:00', now)).toBe(300)
    expect(secondsLeft('2026-12-21T00:59:00+00:00', now)).toBe(0)
    expect(secondsLeft('garbage', now)).toBe(0)
    expect(fmtCountdown(305)).toBe('5:05')
  })
})

describe('adminErrorMessage', () => {
  it('maps contract error codes to guidance', () => {
    expect(adminErrorMessage(new AdminError(503, 'enrollment_unavailable', 'x'))).toContain('ペアリングが無効')
    expect(adminErrorMessage(new AdminError(500, 'audit_failed', 'x'))).toContain('監査記録に失敗')
    expect(adminErrorMessage(new AdminError(409, 'conflict', '確認 ID が一致しません'))).toContain('確認 ID')
    expect(adminErrorMessage(new AdminError(403, 'forbidden', 'x'))).toContain('オーナー')
    expect(adminErrorMessage(new Error('boom'))).toBe('予期しないエラーが発生しました')
  })
  it('shortens ids', () => {
    expect(shortId('00000000-0000-4000-8000-000000000001')).toBe('00000000…')
  })
})
