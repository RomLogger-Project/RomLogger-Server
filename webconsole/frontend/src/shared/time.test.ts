import { describe, expect, it } from 'vitest'
import { fmtDuration, localDate, monthGrid, shiftMonth, fmtDateTime, fmtRange } from '@/shared/time'

describe('time helpers', () => {
  it('uses the display TZ for local dates (UTC 15:00 = next day in Tokyo)', () => {
    expect(localDate('2026-12-10T15:00:00Z', 'Asia/Tokyo')).toBe('2026-12-11')
    expect(localDate('2026-12-10T14:59:59Z', 'Asia/Tokyo')).toBe('2026-12-10')
    expect(localDate('2026-12-10T15:00:00Z', 'UTC')).toBe('2026-12-10')
  })
  it('formats date-time in tz', () => {
    expect(fmtDateTime('2026-12-10T00:00:00Z', 'Asia/Tokyo')).toBe('2026/12/10 09:00:00')
  })
  it('ranges repeat the date only across local midnight', () => {
    expect(fmtRange('2026-12-10T00:00:00Z', '2026-12-10T00:29:59Z', 'Asia/Tokyo')).toBe('2026/12/10 09:00:00 – 09:29:59')
    expect(fmtRange('2026-12-10T14:40:00Z', '2026-12-10T15:19:59Z', 'Asia/Tokyo')).toBe('2026/12/10 23:40:00 – 2026/12/11 00:19:59')
    expect(fmtRange(null, '2026-12-10T00:00:00Z', 'Asia/Tokyo')).toBe('— – 2026/12/10 09:00:00')
  })
  it('month helpers', () => {
    expect(shiftMonth('2026-12', 1)).toBe('2027-01')
    expect(shiftMonth('2026-01', -1)).toBe('2025-12')
    const g = monthGrid('2026-12')
    expect(g.length % 7).toBe(0)
    expect(g[1]).toBe('2026-12-01') // 2026-12-01 is a Tuesday; Monday-first grid
  })
  it('durations', () => {
    expect(fmtDuration(59.6)).toBe('1分00秒')
    expect(fmtDuration(3725)).toBe('1時間02分')
    expect(fmtDuration(null)).toBe('—')
  })
})
