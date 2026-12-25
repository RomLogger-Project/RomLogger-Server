// Typed calls for the W3 management endpoints (docs/interfaces/admin_api_v1.md v0.1).
// Every call goes through shared/adminClient (Web backend proxy → internal admin API).
// IDs are only ever taken from previous responses; they are checked before they are
// placed in a path so a malformed value can never change which endpoint is called.
import { tx } from '@/shared/i18n'
import { adminGet, adminPost, AdminError } from '@/shared/adminClient'

export type DeviceState = 'active' | 'revoked'
export type CodeState = 'pending' | 'consumed' | 'revoked' | 'expired'

export interface AdminMe {
  subject_hint: string
  roles: string[]
  owner: boolean
  vehicle_count: number
  features: { enrollment: boolean }
}

export interface AdminVehicle {
  vehicle_id: string
  display_name: string
  created_at: string
  devices: { active: number; revoked: number }
  last_received_at: string | null
  pending_code: { enrollment_id: string; expires_at: string } | null
}

export interface RemovedVehicle {
  vehicle_id: string
  display_name: string
  created_at: string
  removed_at: string
  last_received_at: string | null
}

export interface RemoveVehicleResult { vehicle_id: string; removed_at: string; revoked_devices: number; revoked_codes: number }

export interface AdminDevice {
  device_id: string
  vehicle_id: string
  vehicle_display_name: string
  /** typed by the owner; null when the device has no name */
  display_name: string | null
  state: DeviceState
  created_at: string
  revoked_at: string | null
  last_status_at: string | null
  last_run_at: string | null
  plan_delivery: 'disabled' | 'simulated'
}

export interface RevokeDeviceResult {
  device_id: string; vehicle_id: string; state: 'revoked'; newly_revoked: boolean; revoked_at: string
}

/** Plain-text pairing code: returned once by the issue call, never persisted (§5.1). */
export interface IssuedCode {
  enrollment_id: string
  vehicle_id: string
  vehicle_display_name: string
  pairing_code: string
  pairing_code_display: string
  expires_at: string
  warning?: string
}

export interface CodeStatus {
  enrollment_id: string
  state: CodeState
  created_at: string
  expires_at: string
  consumed_at: string | null
  revoked_at: string | null
  device_id: string | null
  device_state: DeviceState | null
}

export interface VehicleCodes { vehicle_id: string; vehicle_display_name: string; codes: CodeStatus[] }

export interface LoggerDefinition {
  definition_id: string
  sha256: string
  size_bytes: number
  file_label: string
  definition_version: string | null
  registered_at: string
}

/** Whether a device reports using the registered definition (`unknown`: no report yet). */
export type DefinitionState = 'current' | 'different' | 'unknown'

export interface DefinitionOverview {
  definition: LoggerDefinition | null
  devices: { device_id: string; device_created_at: string; state: DefinitionState; reported_at: string | null }[]
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function isUuid(s: unknown): s is string {
  return typeof s === 'string' && UUID_RE.test(s)
}

function id(s: string): string {
  if (!isUuid(s)) throw new AdminError(0, 'bad_id', tx('vehicles.theIdIsInvalid'))
  return s.toLowerCase()
}

const UPLOAD_TIMEOUT_MS = 120_000

export const TTL_MIN = 60
export const TTL_MAX = 900
export const TTL_DEFAULT = 300

export const vehiclesApi = {
  me: () => adminGet<AdminMe>('me'),

  listVehicles: async () => (await adminGet<{ vehicles: AdminVehicle[] }>('vehicles')).vehicles,
  getVehicle: (vehicleId: string) => adminGet<AdminVehicle>(`vehicles/${id(vehicleId)}`),
  createVehicle: (displayName: string) => adminPost<AdminVehicle>('vehicles', { display_name: displayName }),
  renameVehicle: (vehicleId: string, displayName: string) =>
    adminPost<AdminVehicle>(`vehicles/${id(vehicleId)}/display-name`, { display_name: displayName }),

  listRemovedVehicles: async () => (await adminGet<{ vehicles: RemovedVehicle[] }>('vehicles/removed')).vehicles,
  removeVehicle: (vehicleId: string) =>
    adminPost<RemoveVehicleResult>(`vehicles/${id(vehicleId)}/remove`, { confirm_vehicle_id: id(vehicleId) }),
  restoreVehicle: (vehicleId: string) => adminPost<AdminVehicle>(`vehicles/${id(vehicleId)}/restore`, {}),

  share: (vehicleId: string, s: { user_id: string; role: 'viewer' | 'manager'; show_position: boolean; allow_ai: boolean; expires_at: string | null }) =>
    adminPost<{ status: 'ok' }>(`vehicles/${id(vehicleId)}/access`, s),
  unshare: (vehicleId: string, userId: string) => adminPost<{ status: 'ok' }>(`vehicles/${id(vehicleId)}/access/remove`, { user_id: userId }),

  listDevices: async (opts: { vehicleId?: string; state?: DeviceState | 'all' } = {}) => {
    const q = new URLSearchParams()
    if (opts.vehicleId) q.set('vehicle_id', id(opts.vehicleId))
    if (opts.state && opts.state !== 'all') q.set('state', opts.state)
    const qs = q.toString()
    return (await adminGet<{ devices: AdminDevice[] }>(`devices${qs ? `?${qs}` : ''}`)).devices
  },
  revokeDevice: (deviceId: string) =>
    adminPost<RevokeDeviceResult>(`devices/${id(deviceId)}/revoke`, { confirm_device_id: id(deviceId) }),

  /** null clears the name */
  renameDevice: (deviceId: string, displayName: string | null) =>
    adminPost<{ device_id: string; display_name: string | null }>(`devices/${id(deviceId)}/display-name`, { display_name: displayName }),

  setRemoteChanges: (deviceId: string, allowed: boolean) =>
    adminPost<{ device_id: string; allowed: boolean }>(`devices/${id(deviceId)}/remote-changes`, { allowed }),

  issueCode: (vehicleId: string, ttlSeconds: number = TTL_DEFAULT) => {
    if (!Number.isInteger(ttlSeconds) || ttlSeconds < TTL_MIN || ttlSeconds > TTL_MAX) {
      throw new AdminError(0, 'invalid_request', tx('vehicles.theValidityMustBeTo', { min: TTL_MIN, max: TTL_MAX }))
    }
    return adminPost<IssuedCode>('enrollment-codes', { vehicle_id: id(vehicleId), ttl_seconds: ttlSeconds })
  },
  listCodes: (vehicleId: string, limit = 10) =>
    adminGet<VehicleCodes>(`vehicles/${id(vehicleId)}/enrollment-codes?limit=${Math.min(100, Math.max(1, Math.trunc(limit)))}`),
  getDefinition: (vehicleId: string) =>
    adminGet<DefinitionOverview>(`vehicles/${id(vehicleId)}/logger-definition`),
  registerDefinition: (vehicleId: string, fileLabel: string, contentBase64: string) =>
    adminPost<LoggerDefinition & { status: 'registered' | 'already_registered' }>(
      `vehicles/${id(vehicleId)}/logger-definition`, { file_label: fileLabel, content_base64: contentBase64 }, UPLOAD_TIMEOUT_MS),
  removeDefinition: (vehicleId: string, sha256: string) =>
    adminPost<{ status: 'removed' }>(`vehicles/${id(vehicleId)}/logger-definition/remove`, { confirm_sha256: sha256 }),

  revokePendingCodes: (vehicleId: string) =>
    adminPost<{ vehicle_id: string; revoked_codes: number }>(`vehicles/${id(vehicleId)}/enrollment-codes/revoke`, {}),
}
