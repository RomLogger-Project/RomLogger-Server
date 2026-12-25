import { describe, expect, it } from 'vitest'
import { canEditShare, expiryOf } from './sharing'

describe('sharing', () => {
  it('managers change viewers only', () => {
    expect([canEditShare('viewer', false), canEditShare('manager', false), canEditShare('manager', true)]).toEqual([true, false, true])
  })
  it('the access lasts until the end of the chosen day in the display time zone', () => {
    expect(expiryOf('2026-12-31', 'Asia/Tokyo')).toBe('2026-12-31T14:59:59Z')
    expect(expiryOf('', 'Asia/Tokyo')).toBeNull()
  })
})
