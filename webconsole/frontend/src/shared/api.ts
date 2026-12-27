// Typed client for the read-only Web Console API (backend/romlogger_web/app.py).
// Types mirror the JSON exactly; keep docs/api.md in sync when changing either side.
// Every call is same-origin with the session cookie; a 401 means the login session is
// gone and sends the user to /login?expired=1 (shared/auth.ts). Auth endpoints: authApi.ts.
import { tx } from '@/shared/i18n'
import { serverMessage } from '@/shared/serverMessage'
import { noteResponse } from '@/shared/auth'

export type DataClass = 'real' | 'synthetic'
/** The screens request real data only; synthetic data exists for development and is never shown. */
export const REAL: DataClass = 'real'
export type MarkerClass = DataClass | 'unknown'
export type RunDataClass = 'real_only' | 'synthetic_only' | 'mixed' | 'no_observations'

export interface ApiErrorBody { error: { code: string; message: string } }

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message) }
}

export interface Device {
  device_id: string; display_name: string | null; created_at: string | null; revoked: boolean; revoked_at: string | null
  status_reported_at: string | null; status_received_at: string | null
  logger_state: string | null; agent_version: string | null
}
export interface Vehicle { vehicle_id: string; display_name: string; created_at: string | null; devices: Device[]; access: VehicleAccess }
/** What the logged-in user may do with the vehicle; the server enforces it. */
export interface VehicleAccess { role: 'owner' | 'manager' | 'viewer'; show_position: boolean }
export interface Share {
  user_id: string; username: string | null; disabled: boolean; role: 'viewer' | 'manager'
  show_position: boolean; allow_ai: boolean; expires_at: string | null; expired: boolean
  /** devices this user paired that can still send data */
  active_devices: number
}

export interface Parameter {
  parameter_id: string; name: string | null; unit: string | null; sensor_kind: 'ecu' | 'gnss' | 'imu' | string
  units_seen: (string | null)[]; unit_conflict: boolean; capability: string | null
  is_position: boolean; profile_revision_ids: string[]
}

export interface RunItem {
  run_id: string; device_id: string
  first_captured_at: string; last_captured_at: string
  first_received_at: string | null; last_received_at: string | null
  duration_s: number; local_start_date: string; local_end_date: string; spans_midnight: boolean
  real_observations: number; synthetic_observations: number
  ecu_observations: number; gnss_observations: number; imu_observations: number
  gap_records: number; event_records: number; source_kinds: string[]
  data_class: RunDataClass; overlaps_with: string[]; real_overlaps_with: string[]
}
export interface Marker {
  record_id: string; kind: 'gap' | 'event'; captured_at: string; t: number; run_id: string
  /** gap/event class: an agent marker takes its run's observation class; mixed or no observations -> unknown */
  data: MarkerClass; source_kind: string; event_type: string | null
}
export interface Segment {
  segment_id: string; profile_revision_id: string | null; sensor_kind: string | null
  first_captured_at: string | null; last_captured_at: string | null; observations: number
}
export interface RunDetail extends RunItem { empty: boolean; segments: Segment[]; markers: Marker[]; parameters: Parameter[] }

export interface Overview {
  vehicle_id: string
  latest: { sensor_kind: string; data: DataClass; last_captured_at: string | null; last_received_at: string | null }[]
  latest_other_class_window_days: number
  runs: number; counts_scope_runs: number; real_observations: number; synthetic_observations: number
  gap_records: number; event_records: number; first_captured_at: string | null
  table_row_estimates: Record<string, number>
  parameters: Parameter[]; recent_runs: RunItem[]
}

export interface CalendarDay {
  date: string; runs: number; real_observations: number; synthetic_observations: number
  gap_records: number; synthetic_gap_records: number; sensor_kinds: string[]; has_gnss: boolean; data_class: RunDataClass
}

export interface SeriesStats { count: number; min: number | null; max: number | null; mean: number | null; first: string | null; last: string | null; missing_count: number }
/** points: [epoch_ms, value] or null (= break: never draw a line across it). */
export interface Series {
  parameter_id: string; name: string | null; unit: string | null; sensor_kind: string | null
  data: DataClass; raw_count: number; downsampled: boolean
  points: ([number, number] | null)[]; stats: SeriesStats | null
  missing_reason: null | 'not_defined' | 'no_values_in_range'
}
export interface SeriesResponse {
  series: Series[]; markers: Marker[]; window: { from: string; to: string } | null
  time_basis: 'captured' | 'received'; data: DataClass; notes: string[]
}

/** track segment point: [lat, lon, epoch_ms, speed_mps|null] */
export type TrackPoint = [number, number, number, number | null]
export interface Track {
  segments: TrackPoint[][]; segment_count: number; fixes_used: number; fixes_dropped: number
  distance_m: number; covered_s: number
  speed_mps: { max: number; mean: number; count: number } | null
  start: { lat: number; lon: number; t: number } | null
  end: { lat: number; lon: number; t: number } | null
}
export interface Trip extends RunItem { track: Track | null }
export interface TripsResponse {
  date: string | null; tz: string; data: DataClass; trips: Trip[]; show_position: boolean
  rules?: { break_seconds: number; max_accuracy_m: number; max_speed_mps: number }
}

export interface Status {
  version: string; display_tz: string
  contract: { ok: boolean; code: string; schema_version: string | null; problems: string[] }
  verified_schema_versions: string[]; access_jwt_verification: boolean
  limits: Record<string, number>
  map_tiles: { default: 'off'; provider_origin: string }
  /** management API: disabled (not configured) | ok | unavailable. Read features never depend on it. */
  admin: 'disabled' | 'ok' | 'unavailable'
}

async function get<T>(path: string, params?: Record<string, string | number | boolean | undefined | null>): Promise<T> {
  const url = new URL(path, window.location.origin)
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v))
  }
  let res: Response
  try {
    res = await fetch(url.pathname + url.search, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
  } catch {
    throw new ApiError(0, 'network', tx('common.cannotConnectToTheServer2'))
  }
  const body = await res.json().catch(() => null)
  if (!res.ok) {
    const e = (body as ApiErrorBody | null)?.error
    noteResponse(res.status, url.pathname, e?.code)
    throw new ApiError(res.status, e?.code ?? 'http_' + res.status, serverMessage(e?.code, e?.message, res.status))
  }
  return body as T
}

export const api = {
  status: () => get<Status>('/api/status').catch((e: ApiError) => { throw e }),
  vehicles: () => get<{ items: Vehicle[] }>('/api/vehicles'),
  shares: (vid: string) => get<{ items: Share[] }>(`/api/vehicles/${vid}/access`),
  findUser: (vid: string, username: string) => get<{ user_id: string; username: string }>(`/api/vehicles/${vid}/access/user`, { username }),
  overview: (vid: string) => get<Overview>(`/api/vehicles/${vid}/overview`),
  parameters: (vid: string, runId?: string) => get<{ items: Parameter[] }>(`/api/vehicles/${vid}/parameters`, { run_id: runId }),
  calendar: (vid: string, month: string) => get<{ month: string; tz: string; days: CalendarDay[] }>(`/api/vehicles/${vid}/calendar`, { month }),
  runs: (vid: string, p: { from_date?: string; to_date?: string; data?: DataClass | 'all'; limit?: number; offset?: number }) =>
    get<{ items: RunItem[]; total: number; tz: string; limit: number; offset: number }>(`/api/vehicles/${vid}/runs`, p),
  run: (vid: string, runId: string) => get<RunDetail>(`/api/vehicles/${vid}/runs/${runId}`),
  series: (vid: string, p: { parameter_ids: string[]; data: DataClass; run_id?: string; from?: string; to?: string; time_basis?: 'captured' | 'received'; max_points?: number }) =>
    get<SeriesResponse>(`/api/vehicles/${vid}/series`, { ...p, parameter_ids: p.parameter_ids.join(',') }),
  trips: (vid: string, p: { date?: string; run_id?: string; data: DataClass }) => get<TripsResponse>(`/api/vehicles/${vid}/trips`, p),
  // Download URLs; the browser downloads them with the same session cookie.
  exportAllUrl: (vid: string, p: { data: DataClass; include_position?: boolean; include_markers?: boolean }) => {
    const sp = new URLSearchParams({ data: p.data })
    if (p.include_position) sp.set('include_position', 'true')
    if (p.include_markers === false) sp.set('include_markers', 'false')
    return `/api/vehicles/${vid}/export.zip?${sp.toString()}`
  },
  /** RomRaider Logger compatible files (ZIP): everything, one run or a range of days. */
  exportRomRaiderUrl: (vid: string, p: { data: DataClass; run_id?: string; from_date?: string; to_date?: string }) =>
    `/api/vehicles/${vid}/export.zip?${new URLSearchParams({ format: 'romraider', ...p }).toString()}`,
  /** One run or a range of days: a ZIP with one CSV per run, or one plain CSV. */
  exportUrl: (vid: string, p: { zip: boolean; data: DataClass; run_id?: string; from_date?: string; to_date?: string; parameter_ids?: string[]; include_position?: boolean; include_markers?: boolean }) => {
    const sp = new URLSearchParams()
    sp.set('data', p.data)
    if (p.run_id) sp.set('run_id', p.run_id)
    if (p.from_date) sp.set('from_date', p.from_date)
    if (p.to_date) sp.set('to_date', p.to_date)
    if (p.parameter_ids?.length) sp.set('parameter_ids', p.parameter_ids.join(','))
    if (p.include_position) sp.set('include_position', 'true')
    if (p.include_markers === false) sp.set('include_markers', 'false')
    return `/api/vehicles/${vid}/export.${p.zip ? 'zip' : 'csv'}?${sp.toString()}`
  },
}
