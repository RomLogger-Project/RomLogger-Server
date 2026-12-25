// Client of the W2-A analysis API (backend routes/analysis.py, docs/analysis.md).
// Kept inside the feature so the analysis module can grow without touching shared/.
import { tx } from '@/shared/i18n'
import { serverMessage } from '@/shared/serverMessage'
import { ApiError, type ApiErrorBody, type DataClass } from '@/shared/api'
import { noteResponse } from '@/shared/auth'

export interface TargetInfo {
  key: string; kind: 'run' | 'day' | 'range'; label: string; run_id: string | null
  window: { from: string; to: string } | null
}
export interface ValueStats {
  count: number; missing_count: number; missing_ratio: number | null
  min: number | null; max: number | null; mean: number | null; stddev: number | null
  p05: number | null; p25: number | null; median: number | null; p75: number | null; p95: number | null
  first: string | null; last: string | null
}
export type CellMissing = null | 'not_defined' | 'no_values_in_range' | 'empty_target' | 'unit_conflict' | 'no_pairs_within_tolerance' | 'no_observations'
export interface CompareRow {
  parameter_id: string; name: string | null; unit: string | null; sensor_kind: string | null
  missing_reason: CellMissing
  by_target: { target: string; stats: ValueStats | null; missing_reason: CellMissing }[]
}
export interface CompareResponse { targets: TargetInfo[]; data: DataClass; rows: CompareRow[]; notes: string[] }

export interface HistogramGroup {
  unit: string | null; name: string | null; sensor_kind: string | null; edges: number[]
  by_target: { target: string; counts: number[]; stats: ValueStats | null; missing_reason: CellMissing }[]
}
export interface HistogramResponse {
  parameter_id: string; targets: TargetInfo[]; data: DataClass; bins: number
  groups: HistogramGroup[]; notes: string[]; missing_reason: CellMissing
}

export interface Axis { parameter_id: string; name: string | null; unit: string | null; sensor_kind: string | null }
export interface PairCell {
  target: string; points: [number, number, number][]; sampled: boolean; stride: number; missing_reason: CellMissing
  x_count: number; y_count: number; paired: number; unpaired_x: number; y_used: number; y_reused: number
  dt_abs_ms: { median: number; max: number } | null
}
export interface PairsResponse {
  x: Axis; y: Axis; targets: TargetInfo[]; data: DataClass; tolerance_ms: number
  pairing: string; time_basis: 'captured'; by_target: PairCell[]
}

export interface QualityStream {
  sensor_kind: string; observations: number; runs: number; segments: number; first: string | null; last: string | null
  period_s: { median: number | null; p95: number | null; max: number | null }; rate_hz: number | null
  intervals: number; same_time_intervals: number
  gap_threshold_s: number | null; gap_intervals: number; gap_seconds: number | null
  continuity: number | null; coverage: number | null
  delay_s: { median: number | null; p95: number | null; max: number | null; min: number | null; negative: number; count: number } | null
}
export interface QualityParam {
  parameter_id: string; name: string | null; unit: string | null; sensor_kind: string
  declared: number; present: number; missing: number; missing_ratio: number | null
}
export interface QualityMarker { kind: 'gap' | 'event'; event_type: string | null; count: number; unknown_class: number }
export interface QualityTarget {
  target: string; streams: QualityStream[]; parameters: QualityParam[]; markers: QualityMarker[]
  markers_truncated?: boolean; window_s?: number; missing_reason: CellMissing
}
export interface QualityResponse {
  targets: TargetInfo[]; data: DataClass; by_target: QualityTarget[]
  rules: { gap_factor: number; gap_min_s: number; interval_scope: string; delay: string }
}

export type CheckKey = 'iam' | 'knock' | 'fine_knock' | 'af_correction' | 'af_learning' | 'coolant' | 'boost_error'
export interface Limit { min: number | null; max: number | null }
export interface Episode { from: string; to: string; worst: number }
export interface CheckRow {
  check: CheckKey; level: 'ok' | 'note' | 'attention'; parameter_ids: string[]; name: string | null; unit: string | null
  limit: Limit; condition: 'always' | 'full_throttle'; readings: number; min: number; max: number
  episode_count: number; longest_seconds: number; episodes: Episode[]; last?: number
}
export interface Related { check: CheckKey; from: string; to: string; count: number; worst: number; limit: Limit; unit: string | null }
export interface Finding {
  check: CheckKey; kind: 'fell' | 'low' | 'outside'; from: string; to: string; worst: number; limit: Limit; unit: string | null
  last?: number; recovered?: boolean; fall?: { at: string; before: number; after: number }
  episode_count?: number; longest_seconds?: number; related: Related[]
  evidence: { from: string; to: string; parameter_ids: string[] }
}
export interface ChecksResponse {
  run_id: string; data: DataClass; window: { from: string; to: string } | null
  findings: Finding[]; checks: CheckRow[]
  not_judged: { check: CheckKey; reason: 'not_measured' | 'unknown_unit' | 'unusable_readings' | 'no_throttle' | 'no_full_throttle' | 'too_short' }[]
  wrong_readings: { parameter_id: string; name: string | null; unit: string | null; readings: number; from: string; to: string; example: number }[]
  parameters: Record<string, string>   // parameter_id -> check or driving condition (rpm, boost, ...)
  truncated: boolean
}

type Params = Record<string, string | number | undefined>

async function get<T>(path: string, params: Params): Promise<T> {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') sp.set(k, String(v))
  let res: Response
  try {
    res = await fetch(`${path}?${sp.toString()}`, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
  } catch {
    throw new ApiError(0, 'network', tx('common.cannotConnectToTheServer2'))
  }
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const e = (body as ApiErrorBody | null)?.error
    noteResponse(res.status, path, e?.code)
    throw new ApiError(res.status, e?.code ?? 'http_' + res.status, serverMessage(e?.code, e?.message, res.status))
  }
  return body as T
}

const base = (vid: string) => `/api/vehicles/${encodeURIComponent(vid)}/analysis`
export const analysisApi = {
  checks: (vid: string, runId: string) => get<ChecksResponse>(`${base(vid)}/checks`, { run_id: runId, data: 'real' }),
  compare: (vid: string, p: { targets: string[]; parameter_ids: string[]; data: DataClass; tz?: string }) =>
    get<CompareResponse>(`${base(vid)}/compare`, { targets: p.targets.join(','), parameter_ids: p.parameter_ids.join(','), data: p.data, tz: p.tz }),
  histogram: (vid: string, p: { targets: string[]; parameter_id: string; data: DataClass; bins?: number; tz?: string }) =>
    get<HistogramResponse>(`${base(vid)}/histogram`, { ...p, targets: p.targets.join(',') }),
  pairs: (vid: string, p: { targets: string[]; x: string; y: string; data: DataClass; tolerance_ms?: number; tz?: string }) =>
    get<PairsResponse>(`${base(vid)}/pairs`, { ...p, targets: p.targets.join(',') }),
  quality: (vid: string, p: { targets: string[]; data: DataClass; tz?: string }) =>
    get<QualityResponse>(`${base(vid)}/quality`, { ...p, targets: p.targets.join(',') }),
}

export const MISSING_LABEL: Record<string, string> = {
  not_defined: tx('analysis.notMeasured2'), no_values_in_range: tx('analysis.noData2'), empty_target: tx('analysis.noData2'), unit_conflict: tx('analysis.unitsDiffer'),
  no_pairs_within_tolerance: tx('analysis.noPairsWithinTolerance'), no_observations: tx('analysis.noData2'),
}
