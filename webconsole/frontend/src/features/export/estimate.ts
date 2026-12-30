// Export pre-check: row count / size estimate (GET .../export/estimate, same query
// parameters as export.csv) and the advice shown before the download.
// Kept in the feature (not shared/api.ts) because only this page uses it.
import { tx } from '@/shared/i18n'
import { serverMessage } from '@/shared/serverMessage'
import { ApiError, type ApiErrorBody } from '@/shared/api'
import { noteResponse } from '@/shared/auth'
import { fmtNum } from '@/shared/time'

export interface ExportEstimate {
  /** Upper estimate; null = not counted in time (the download still works). */
  rows: number | null; max_rows: number | null; over_limit: boolean
  estimated_bytes: number | null; estimated_gzip_bytes: number | null; estimate_basis: string
}

/** Rows above which the page recommends narrowing (≈ 1 h of all items at full rate). */
export const LARGE_ROWS = 300_000

/** Rows a spreadsheet can open in one file (Excel: 1,048,576). */
export const SHEET_ROWS = 1_000_000

/** The estimate URL for a download URL built by api.exportUrl / exportAllUrl (same parameters). */
export function estimateUrl(downloadUrl: string): string {
  if (downloadUrl.includes('/export.zip?')) {
    const all = /[?&](run_id|from_date)=/.test(downloadUrl) ? '' : 'all_runs=true&'
    return downloadUrl.replace('/export.zip?', `/export/estimate?${all}`)
  }
  return downloadUrl.replace('/export.csv?', '/export/estimate?')
}

export async function fetchEstimate(downloadUrl: string, signal?: AbortSignal): Promise<ExportEstimate> {
  let res: Response
  try {
    res = await fetch(estimateUrl(downloadUrl), { headers: { Accept: 'application/json' }, credentials: 'same-origin', signal })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(0, 'network', tx('common.cannotConnectToTheServer2'))
  }
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const err = (body as ApiErrorBody | null)?.error
    noteResponse(res.status, estimateUrl(downloadUrl), err?.code)
    throw new ApiError(res.status, err?.code ?? 'http_' + res.status, serverMessage(err?.code, err?.message, res.status))
  }
  return body as ExportEstimate
}

export function fmtBytes(n: number): string {
  if (!Number.isFinite(n) || n < 0) return '—'
  if (n < 1024) return `${n} B`
  const units = ['KB', 'MB', 'GB']
  let v = n / 1024
  let i = 0
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v >= 100 ? Math.round(v) : v.toFixed(1)} ${units[i]}`
}

export type ExportTarget = 'all' | 'run' | 'range'
export type ExportFormat = 'long' | 'romraider'
export type AdviceLevel = 'empty' | 'ok' | 'large' | 'over' | 'unknown'
export interface Advice { level: AdviceLevel; summary: string; hints: string[] }

/** What to tell the user before the download. Pure (unit-tested). */
export function exportAdvice(e: ExportEstimate, ctx: { target: ExportTarget; selectedParams: number; format?: ExportFormat; zip?: boolean }): Advice {
  if (e.rows === null || e.estimated_bytes === null || e.estimated_gzip_bytes === null) {
    return { level: 'unknown', summary: tx('export.thereIsALotOf'), hints: [] }
  }
  if (e.rows === 0 && ctx.format === 'romraider') {
    return { level: 'empty', summary: tx('export.thisTargetHasNoEcu'), hints: [] }
  }
  if (e.rows === 0) return { level: 'empty', summary: tx('export.noDataMatches'), hints: [] }
  const rows = fmtNum(e.rows, 0)
  if (ctx.target === 'all' || ctx.format === 'romraider' || ctx.zip) { // a ZIP has no row limit
    return { level: e.rows > LARGE_ROWS ? 'large' : 'ok', hints: [],
      summary: tx('export.upToRowsZipAbout', { rows, zip: fmtBytes(e.estimated_gzip_bytes), size: fmtBytes(e.estimated_bytes) })
        + (e.rows > LARGE_ROWS ? tx('export.thisCanTakeAFew') : '') }
  }
  const size = tx('export.aboutAboutTransferred', { size: fmtBytes(e.estimated_bytes), transfer: fmtBytes(e.estimated_gzip_bytes) })
  const hints: string[] = []
  if (ctx.selectedParams === 0) hints.push(tx('export.selectingFewerParametersReducesThe'))
  if (e.over_limit) {
    hints.push(tx('export.zipHasNoRowLimit'))
    return { level: 'over', summary: tx('export.cannotExportUpToRows', { rows, max: fmtNum(e.max_rows ?? 0, 0) }), hints }
  }
  if (e.rows > SHEET_ROWS) hints.push(tx('export.excelOpensOnlyAbout1'))
  if (e.rows > LARGE_ROWS) {
    return { level: 'large', summary: tx('export.upToRowsThisIs', { rows, size }), hints }
  }
  return { level: 'ok', summary: tx('export.upToRows', { rows, size }), hints: [] }
}
