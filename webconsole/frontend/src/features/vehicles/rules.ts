// Pure display / input rules for the vehicles feature (no Vue, unit tested).
// Business rules (expiry, single use, revocation) live in the Server; the UI only
// mirrors input limits so the user gets an early, specific message.
import { AdminError } from '@/shared/adminClient'
import type { CodeState, DefinitionState, DeviceState } from './api'

export const DISPLAY_NAME_MAX = 80
// C0/C1 control characters (incl. tab/newline) and DEL are rejected by the API (422).
const CONTROL_RE = /[\u0000-\u001f\u007f-\u009f]/

/** Returns the trimmed name, or an error message for the form. */
export function checkDisplayName(raw: string): { ok: true; value: string } | { ok: false; message: string } {
  const value = raw.trim()
  if (!value) return { ok: false, message: '表示名を入力してください' }
  if (CONTROL_RE.test(value)) return { ok: false, message: '制御文字（改行・タブなど）は使えません' }
  if ([...value].length > DISPLAY_NAME_MAX) return { ok: false, message: `表示名は ${DISPLAY_NAME_MAX} 文字以内にしてください` }
  return { ok: true, value }
}

export const DEVICE_STATE: Record<DeviceState, { label: string; color: string }> = {
  active: { label: '有効', color: 'success' },
  revoked: { label: '失効済み', color: 'grey' },
}

export const CODE_STATE: Record<CodeState, { label: string; color: string; note: string }> = {
  pending: { label: '有効', color: 'info', note: '端末での入力待ち' },
  consumed: { label: '使用済み', color: 'success', note: '端末の登録に使われました' },
  revoked: { label: '取消済み', color: 'grey', note: '取り消されたため使えません' },
  expired: { label: '期限切れ', color: 'warning', note: '有効期限を過ぎたため使えません' },
}

export const DEFINITION_STATE: Record<DefinitionState, { label: string; color: string }> = {
  current: { label: '反映済み', color: 'success' },
  different: { label: '別の定義を使用中', color: 'warning' },
  unknown: { label: '端末から未報告', color: 'grey' },
}

export const DEFINITION_MAX_BYTES = 8 * 1024 * 1024

/** Early message for an unusable file; the server makes the real checks. */
export function checkDefinitionFile(file: { name: string; size: number }): string | null {
  if (!file.size) return 'ファイルが空です'
  if (file.size > DEFINITION_MAX_BYTES) return 'ファイルが大きすぎます（上限 8 MiB）'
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
  { value: 60, title: '1分' },
  { value: 180, title: '3分' },
  { value: 300, title: '5分（既定）' },
  { value: 600, title: '10分' },
  { value: 900, title: '15分' },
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
  if (!(e instanceof AdminError)) return '予期しないエラーが発生しました'
  switch (e.code) {
    case 'unauthorized': return '認証が確認できません。再度ログインしてください'
    case 'forbidden': return 'この操作の権限がありません（オーナーのみ）'
    case 'not_found': return `対象が見つかりません。一覧を更新してください（${e.message}）`
    case 'conflict': return `状態が変わったため操作できません。一覧を更新してください（${e.message}）`
    case 'enrollment_unavailable': return 'Server でペアリングが無効になっています（ペアリング用の秘密が未設定）'
    case 'admin_unavailable': return '管理 API に接続できません。閲覧機能は引き続き使えます'
    case 'audit_failed': return '操作は完了した可能性がありますが、監査記録に失敗しました。一覧で状態を確認してから必要なら再実行してください'
    case 'timeout': case 'network': return e.message
    default: return e.message || `エラー（HTTP ${e.status}）`
  }
}
