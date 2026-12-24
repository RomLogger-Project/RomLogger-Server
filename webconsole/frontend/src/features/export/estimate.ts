// Export pre-check: row count / size estimate (GET .../export/estimate, same query
// parameters as export.csv) and the advice shown before the download.
// Kept in the feature (not shared/api.ts) because only this page uses it.
import { ApiError, type ApiErrorBody } from '@/shared/api'
import { noteResponse } from '@/shared/auth'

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
    throw new ApiError(0, 'network', 'サーバーに接続できません')
  }
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const err = (body as ApiErrorBody | null)?.error
    noteResponse(res.status, estimateUrl(downloadUrl), err?.code)
    throw new ApiError(res.status, err?.code ?? 'http_' + res.status, err?.message ?? `エラー (${res.status})`)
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
export function exportAdvice(e: ExportEstimate, ctx: { target: ExportTarget; selectedParams: number; format?: ExportFormat }): Advice {
  if (e.rows === null || e.estimated_bytes === null || e.estimated_gzip_bytes === null) {
    return { level: 'unknown', summary: 'データが多いため、行数の確認を省略しました。このままダウンロードできます。', hints: [] }
  }
  if (e.rows === 0 && ctx.format === 'romraider') {
    return { level: 'empty', summary: 'この対象には ECU の記録がありません。データ区分・対象を確認してください。', hints: [] }
  }
  if (e.rows === 0) return { level: 'empty', summary: '条件に合う行がありません。データ区分・対象・項目を確認してください。', hints: [] }
  const rows = e.rows.toLocaleString('ja-JP')
  if (ctx.target === 'all' || ctx.format === 'romraider') {
    return { level: e.rows > LARGE_ROWS ? 'large' : 'ok', hints: [],
      summary: `最大 ${rows} 行・ZIP 約 ${fmtBytes(e.estimated_gzip_bytes)}（展開すると約 ${fmtBytes(e.estimated_bytes)}）。`
        + (e.rows > LARGE_ROWS ? '完了まで数分かかることがあります。' : '') }
  }
  const size = `約 ${fmtBytes(e.estimated_bytes)}（転送は圧縮され約 ${fmtBytes(e.estimated_gzip_bytes)}）`
  const hints: string[] = []
  if (ctx.selectedParams === 0) hints.push('必要な項目だけを選ぶと行数が大きく減ります（IMU は 1 項目でも行数が多い）。')
  if (e.over_limit) {
    hints.push('すべての記録が必要な場合は、対象で「すべて」を選ぶと ZIP で出力できます。')
    return { level: 'over', summary: `出力行数（最大 ${rows} 行）が上限 ${(e.max_rows ?? 0).toLocaleString('ja-JP')} 行を超えるため出力できません。`, hints }
  }
  if (e.rows > SHEET_ROWS) hints.push('Excel は 1 ファイル約 104 万行までしか開けません。対象で「すべて」を選ぶと、100 万行ごとに分けて出力します。')
  if (e.rows > LARGE_ROWS) {
    return { level: 'large', summary: `最大 ${rows} 行・${size}。大きいため数十秒以上かかることがあります。`, hints }
  }
  return { level: 'ok', summary: `最大 ${rows} 行・${size}`, hints: [] }
}
