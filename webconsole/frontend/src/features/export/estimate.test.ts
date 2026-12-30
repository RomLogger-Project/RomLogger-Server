import { describe, expect, it } from 'vitest'
import { estimateUrl, exportAdvice, fmtBytes, LARGE_ROWS, SHEET_ROWS, type ExportEstimate } from '@/features/export/estimate'

const est = (rows: number, over = false): ExportEstimate => ({
  rows, max_rows: 1_000_000, over_limit: over, estimated_bytes: rows * 331,
  estimated_gzip_bytes: Math.round(rows * 331 * 0.11), estimate_basis: 'x',
})

describe('export estimate', () => {
  it('builds the estimate URL from the download URL with the same parameters', () => {
    expect(estimateUrl('/api/vehicles/v1/export.csv?data=real&run_id=r1&parameter_ids=P8%2CP9'))
      .toBe('/api/vehicles/v1/export/estimate?data=real&run_id=r1&parameter_ids=P8%2CP9')
    expect(estimateUrl('/api/vehicles/v1/export.zip?data=real'))
      .toBe('/api/vehicles/v1/export/estimate?all_runs=true&data=real')
  })

  it('handles the RomRaider format: always a ZIP, any target', () => {
    expect(estimateUrl('/api/vehicles/v1/export.zip?format=romraider&data=real'))
      .toBe('/api/vehicles/v1/export/estimate?all_runs=true&format=romraider&data=real')
    expect(estimateUrl('/api/vehicles/v1/export.zip?format=romraider&data=real&run_id=r1'))
      .toBe('/api/vehicles/v1/export/estimate?format=romraider&data=real&run_id=r1')
    const a = exportAdvice(est(1000), { target: 'run', selectedParams: 3, format: 'romraider' })
    expect(a.summary).toContain('ZIP')
    expect(exportAdvice(est(0), { target: 'run', selectedParams: 0, format: 'romraider' }).summary).toContain('ECU')
  })

  it('formats sizes', () => {
    expect(fmtBytes(512)).toBe('512 B')
    expect(fmtBytes(261_017_859)).toBe('249 MB')
    expect(fmtBytes(19_280_127)).toBe('18.4 MB')
    expect(fmtBytes(3 * 1024 ** 3)).toBe('3.0 GB')
  })

  it('blocks over-limit exports and suggests splitting', () => {
    const a = exportAdvice(est(1_200_000, true), { target: 'range', selectedParams: 0 })
    expect(a.level).toBe('over')
    expect(a.summary).toContain('1,000,000')
    expect(a.hints.join()).toContain('項目')
    expect(a.hints.join()).toContain('ZIP')
  })

  it('warns on large exports, stays quiet on small ones', () => {
    expect(exportAdvice(est(LARGE_ROWS + 1), { target: 'run', selectedParams: 0 }).level).toBe('large')
    const ok = exportAdvice(est(1000), { target: 'run', selectedParams: 2 })
    expect(ok.level).toBe('ok')
    expect(ok.hints).toEqual([])
    expect(ok.summary).toContain('1,000')
    expect(exportAdvice(est(0), { target: 'run', selectedParams: 1 }).level).toBe('empty')
  })

  it('does not suggest selecting items when items are already selected', () => {
    const a = exportAdvice(est(LARGE_ROWS + 1), { target: 'run', selectedParams: 3 })
    expect(a.hints.some((h) => h.includes('必要な項目'))).toBe(false)
  })

  it('keeps the download available when the rows were not counted', () => {
    const none: ExportEstimate = { ...est(0), rows: null, estimated_bytes: null, estimated_gzip_bytes: null }
    expect(exportAdvice(none, { target: 'all', selectedParams: 0 }).level).toBe('unknown')
  })

  it('describes the ZIP of all runs without asking to narrow it', () => {
    const a = exportAdvice(est(2_000_000), { target: 'all', selectedParams: 0 })
    expect(a.level).toBe('large')
    expect(a.summary).toContain('ZIP')
    expect(a.hints).toEqual([])
  })

  it('has no row limit for one recording or a period as a ZIP', () => {
    const a = exportAdvice(est(1_200_000, true), { target: 'run', selectedParams: 0, zip: true })
    expect(a.level).toBe('large')
    expect(a.summary).toContain('ZIP')
    expect(estimateUrl('/api/vehicles/v1/export.zip?data=real&run_id=r1&parameter_ids=P8'))
      .toBe('/api/vehicles/v1/export/estimate?data=real&run_id=r1&parameter_ids=P8')
  })

  it('warns when a single CSV is too long for a spreadsheet', () => {
    expect(exportAdvice(est(SHEET_ROWS + 1), { target: 'run', selectedParams: 1 }).hints.join()).toContain('Excel')
  })
})
