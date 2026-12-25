// Pure display / input rules for the vehicles feature (no Vue, unit tested).
// Business rules (expiry, single use, revocation) live in the Server; the UI only
// mirrors input limits so the user gets an early, specific message.
import { tx } from '@/shared/i18n'
import { AdminError } from '@/shared/adminClient'
import type { CodeState, DefinitionState, DeviceState } from './api'

export const DISPLAY_NAME_MAX = 80
// C0/C1 control characters (incl. tab/newline) and DEL are rejected by the API (422).
const CONTROL_RE = /[\u0000-\u001f\u007f-\u009f]/

/** Returns the trimmed name, or an error message for the form. */
export function checkDisplayName(raw: string): { ok: true; value: string } | { ok: false; message: string } {
  const value = raw.trim()
  if (!value) return { ok: false, message: tx('vehicles.enterAName') }
  if (CONTROL_RE.test(value)) return { ok: false, message: tx('vehicles.controlCharactersLineBreaksTabs') }
  if ([...value].length > DISPLAY_NAME_MAX) return { ok: false, message: tx('vehicles.theNameCanBeUp', { max: DISPLAY_NAME_MAX }) }
  return { ok: true, value }
}

export const DEVICE_STATE: Record<DeviceState, { label: string; color: string }> = {
  active: { label: tx('common.active'), color: 'success' },
  revoked: { label: tx('common.disabled'), color: 'grey' },
}

export const CODE_STATE: Record<CodeState, { label: string; color: string; note: string }> = {
  pending: { label: tx('common.active'), color: 'info', note: tx('vehicles.waitingToBeEnteredOn') },
  consumed: { label: tx('vehicles.used'), color: 'success', note: tx('vehicles.wasUsedToRegisterA') },
  revoked: { label: tx('vehicles.canceled'), color: 'grey', note: tx('vehicles.canceledSoItCannotBe') },
  expired: { label: tx('common.expired'), color: 'warning', note: tx('vehicles.expiredSoItCannotBe') },
}

export const DEFINITION_STATE: Record<DefinitionState, { label: string; color: string }> = {
  current: { label: tx('common.applied'), color: 'success' },
  different: { label: tx('vehicles.usingAnotherDefinition'), color: 'warning' },
  unknown: { label: tx('vehicles.waitingForTheDeviceTo'), color: 'grey' },
}

export const DEFINITION_MAX_BYTES = 8 * 1024 * 1024

/** Early message for an unusable file; the server makes the real checks. */
export function checkDefinitionFile(file: { name: string; size: number }): string | null {
  if (!file.size) return tx('vehicles.theFileIsEmpty')
  if (file.size > DEFINITION_MAX_BYTES) return tx('vehicles.theFileIsTooLarge')
  return null
}

/** The original bytes as base64: no text decoding, so BOM and line ends survive. */
export function toBase64(bytes: Uint8Array): string {
  const chunk = 0x8000
  let binary = ''
  for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  return btoa(binary)
}

export const TTL_CHOICES = [
  { value: 60, title: tx('vehicles.n1Min') },
  { value: 180, title: tx('vehicles.n3Min') },
  { value: 300, title: tx('vehicles.n5MinDefault') },
  { value: 600, title: tx('vehicles.n10Min') },
  { value: 900, title: tx('common.n15Min') },
]

/** Seconds left until expiry (never negative). */
export function secondsLeft(expiresAt: string, now: number = Date.now()): number {
  const t = new Date(expiresAt).getTime()
  if (Number.isNaN(t)) return 0
  return Math.max(0, Math.floor((t - now) / 1000))
}

export function fmtCountdown(sec: number): string {
  const m = Math.floor(sec / 60)
  return `${m}:${String(sec % 60).padStart(2, '0')}`
}

/** Shortened ID for tables; the full ID stays available in title/copy. */
export function shortId(id: string): string {
  return id.length > 8 ? `${id.slice(0, 8)}…` : id
}

/**
 * User-facing message for an admin call failure. Uses the server's sanitized message
 * when present (the contract forbids secrets in it) and adds guidance per code.
 */
export function adminErrorMessage(e: unknown): string {
  if (!(e instanceof AdminError)) return tx('vehicles.anUnexpectedErrorOccurred')
  switch (e.code) {
    case 'unauthorized': return tx('common.pleaseLogInAgain')
    case 'forbidden': return tx('vehicles.youDoNotHavePermission')
    case 'not_found': return tx('vehicles.notFoundRefreshTheList', { message: e.message })
    case 'conflict': return tx('vehicles.thisCannotBeDoneBecause', { message: e.message })
    case 'enrollment_unavailable': return tx('vehicles.pairingIsDisabledOnThe2')
    case 'admin_unavailable': return tx('common.cannotConnectToTheManagement')
    case 'audit_failed': return tx('vehicles.theActionCouldNotBe')
    case 'timeout': case 'network': return e.message
    default: return e.message || tx('common.errorHttp', { status: e.status })
  }
}
