// Presentation helpers of the data-quality view. They describe the logging, not the
// vehicle: no rule here concludes anything about a fault or safety.
import type { QualityStream } from './analysisApi'
import { fmtNum } from '@/shared/time'

export const SENSOR_LABEL: Record<string, string> = { ecu: 'ECU', gnss: 'GNSS', imu: '端末IMU' }

export const pct = (v: number | null | undefined, digits = 1) => (v === null || v === undefined ? '—' : `${fmtNum(v * 100, digits)}%`)

export function fmtSeconds(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  const a = Math.abs(v)
  if (a < 1) return `${fmtNum(v * 1000, 0)} ms`
  if (a < 120) return `${fmtNum(v, a < 10 ? 2 : 1)} s`
  if (a < 7200) return `${fmtNum(v / 60, 1)} 分`
  return `${fmtNum(v / 3600, 1)} 時間`
}

export type Flag = { level: 'info' | 'warning'; text: string }

/** Factual notes on a stream (thresholds are display hints, documented in the UI). */
export function streamFlags(s: QualityStream): Flag[] {
  const out: Flag[] = []
  if (s.gap_intervals) out.push({ level: 'warning', text: `途切れ ${s.gap_intervals} 回・計 ${fmtSeconds(s.gap_seconds)}` })
  if (s.delay_s && s.delay_s.negative) out.push({ level: 'warning', text: `受信が取得より前 ${s.delay_s.negative} 件（端末時計のずれ）` })
  if (s.delay_s && (s.delay_s.max ?? 0) > 60) out.push({ level: 'info', text: `最大 ${fmtSeconds(s.delay_s.max)} 遅れて受信（後送り）` })
  if (s.same_time_intervals) out.push({ level: 'info', text: `同時刻の観測 ${s.same_time_intervals} 件` })
  return out
}
