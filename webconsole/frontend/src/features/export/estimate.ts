// Export pre-check: row count / size estimate (GET .../export/estimate, same query
// parameters as export.csv) and the advice shown before the download.
// Kept in the feature (not shared/api.ts) because only this page uses it.
import { ApiError, type ApiErrorBody } from '@/shared/api'
import { noteResponse } from '@/shared/auth'

export interface ExportEstimate {
  rows: number; max_rows: number; over_limit: boolean
  estimated_bytes: number; estimated_gzip_bytes: number; estimate_basis: string
}

/** Rows above which the page recommends narrowing (≈ 1 h of all items at full rate). */
export const LARGE_ROWS = 300_000

/** The estimate URL for a download URL built by api.exportUrl (same parameters). */
export function estimateUrl(downloadUrl: string): string {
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

export type AdviceLevel = 'empty' | 'ok' | 'large' | 'over'
export interface Advice { level: AdviceLevel; summary: string; hints: string[] }

/** What to tell the user before the download. Pure (unit-tested). */
export function exportAdvice(e: ExportEstimate, ctx: { target: 'run' | 'range'; selectedParams: number }): Advice {
  const rows = e.rows.toLocaleString('ja-JP')
  const size = `約 ${fmtBytes(e.estimated_bytes)}（転送は圧縮され約 ${fmtBytes(e.estimated_gzip_bytes)}）`
  const hints: string[] = []
  if (ctx.selectedParams === 0) hints.push('必要な項目だけを選ぶと行数が大きく減ります（IMU は 1 項目でも行数が多い）。')
  if (ctx.target === 'range') hints.push('期間ではなく run を指定するか、期間を短く分けて複数回に分けて出力してください。')
  else hints.push('run 単位で足りない場合は、項目を分けて複数のファイルに出力してください。')
  if (e.rows === 0) return { level: 'empty', summary: '条件に合う行がありません。データ区分・対象・項目を確認してください。', hints: [] }
  if (e.over_limit) {
    return { level: 'over', summary: `出力行数 ${rows} 行が上限 ${e.max_rows.toLocaleString('ja-JP')} 行を超えるため出力できません。`, hints }
  }
  if (e.rows > LARGE_ROWS) {
    return { level: 'large', summary: `${rows} 行・${size}。大きいため数十秒以上かかることがあります。`, hints }
  }
  return { level: 'ok', summary: `${rows} 行・${size}`, hints: [] }
}
