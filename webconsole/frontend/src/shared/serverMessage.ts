// Error texts of the server. The server writes them in Japanese, so the other languages use
// the error code instead.
import { language, tx, type MessageKey } from '@/shared/i18n'

const BY_CODE: Record<string, MessageKey> = {
  not_found: 'server.notFound', no_data: 'server.noData', unauthenticated: 'server.loginRequired', unauthorized: 'server.loginRequired',
  forbidden: 'server.forbidden', conflict: 'server.conflict', csrf_rejected: 'server.csrfRejected',
  invalid_parameter: 'server.invalidInput', invalid_argument: 'server.invalidInput', invalid_request: 'server.invalidInput', invalid_json: 'server.invalidInput',
  too_many_parameters: 'server.tooManyParameters', limit_exceeded: 'server.overLimit', too_large: 'server.tooLarge', export_too_large: 'server.exportTooLarge',
  too_many_attempts: 'server.tooManyAttempts', busy: 'server.busy', db_busy: 'server.busy',
  db_timeout: 'server.timeout', db_unavailable: 'server.dbUnavailable', unavailable: 'server.dbUnavailable', not_configured: 'server.dbUnavailable',
  schema_mismatch: 'server.schemaMismatch', admin_unavailable: 'server.adminUnavailable', audit_failed: 'server.auditFailed',
  invalid_public_url: 'server.invalidPublicUrl', public_url_needs_https: 'server.publicUrlNeedsHttps', setting_locked: 'server_settings.fixed',
  position_not_shared: 'trips.positionNotShared', user_not_found: 'server.userNotFound', user_is_owner: 'server.userIsOwner', expiry_in_past: 'server.expiryInPast',
  invalid_value: 'server.invalidInput', invalid_subject: 'server.invalidSubject', unknown_vehicle: 'server.notFound', invalid_timezone: 'server.invalidInput',
  enrollment_unavailable: 'server.enrollmentUnavailable',
}
const JAPANESE = /[ぁ-んァ-ヶ一-龠]/

export function serverMessage(code: string | undefined, message: string | undefined, status?: number): string {
  if (language() === 'ja') return message ?? tx('server.unknown', { code: status ?? code ?? '' })
  const key = code ? BY_CODE[code] : undefined
  if (key) return tx(key)
  return message && !JAPANESE.test(message) ? message : tx('server.unknown', { code: code ?? status ?? '' })
}
