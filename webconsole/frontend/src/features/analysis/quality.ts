// Presentation helpers of the data-quality view. They describe the logging, not the
// vehicle: no rule here concludes anything about a fault or safety.
import { tx } from '@/shared/i18n'
import type { QualityStream } from './analysisApi'
import { fmtNum } from '@/shared/time'

export const SENSOR_LABEL: Record<string, string> = { ecu: 'ECU', gnss: 'GNSS', imu: tx('analysis.deviceImu') }

export const pct = (v: number | null | undefined, digits = 1) => (v === null || v === undefined ? '—' : `${fmtNum(v * 100, digits)}%`)

export function fmtSeconds(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—'
  const a = Math.abs(v)
  if (a < 1) return `${fmtNum(v * 1000, 0)} ms`
  if (a < 120) return `${fmtNum(v, a < 10 ? 2 : 1)} s`
  if (a < 7200) return tx('analysis.min2', { minutes: fmtNum(v / 60, 1) })
  return tx('analysis.h', { hours: fmtNum(v / 3600, 1) })
}

export type Flag = { level: 'info' | 'warning'; text: string }

/** Factual notes on a stream (thresholds are display hints, documented in the UI). */
export function streamFlags(s: QualityStream): Flag[] {
  const out: Flag[] = []
  if (s.gap_intervals) out.push({ level: 'warning', text: tx('analysis.breaksInTotal', { count: s.gap_intervals, duration: fmtSeconds(s.gap_seconds) }) })
  if (s.delay_s && s.delay_s.negative) out.push({ level: 'warning', text: tx('analysis.receivedBeforeCaptureDeviceClock', { count: s.delay_s.negative }) })
  if (s.delay_s && (s.delay_s.max ?? 0) > 60) out.push({ level: 'info', text: tx('analysis.receivedUpToLate', { duration: fmtSeconds(s.delay_s.max) }) })
  if (s.same_time_intervals) out.push({ level: 'info', text: tx('analysis.withTheSameTime', { count: s.same_time_intervals }) })
  return out
}
