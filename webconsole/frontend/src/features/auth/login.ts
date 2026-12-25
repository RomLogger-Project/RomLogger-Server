// Pure logic of the login page (unit-tested): what to show for GET /api/auth/config and
// which message to show for an error code.
import { tx } from '@/shared/i18n'
import type { AuthConfig } from '@/shared/auth'

export interface LoginView {
  /** no owner yet: show the CLI guidance only, no form */
  setup: boolean
  /** username/password inputs exist at all */
  showForm: boolean
  /** a working SSO button is shown */
  showSso: boolean
  /** the mode uses SSO but SSO is not usable: show the note instead of a button */
  ssoUnavailable: boolean
  ssoLabel: string
}

export function loginView(c: AuthConfig): LoginView {
  const label = (c.sso?.label || 'SSO').slice(0, 60)
  if (c.setup_required) return { setup: true, showForm: false, showSso: false, ssoUnavailable: false, ssoLabel: label }
  // sso_only never shows password inputs, whatever local_enabled says; the form also
  // needs local_enabled. SSO appears only in hybrid / sso_only and only when available.
  const showForm = c.mode !== 'sso_only' && c.local_enabled === true
  const usesSso = c.mode === 'hybrid' || c.mode === 'sso_only'
  const available = c.sso?.available === true
  return { setup: false, showForm, showSso: usesSso && available, ssoUnavailable: usesSso && !available, ssoLabel: label }
}

export const SSO_UNAVAILABLE_NOTE = tx('auth.theSsoSettingsAreInvalid')
export const EXPIRED_MESSAGE = tx('auth.yourSessionHasExpiredPlease')
export const SETUP_COMMAND = 'python -m romlogger_web.auth.cli create-owner --username <name>'
export const SETUP_LOG_COMMAND = 'docker compose logs web'
export const RECOVERY_COMMAND = 'python -m romlogger_web.auth.cli set-mode local'

/** Messages for POST /api/auth/login, /api/auth/oidc/start errors. One message for all bad credentials. */
const LOGIN_ERRORS: Record<string, string> = {
  invalid_credentials: tx('auth.theUsernameOrPasswordIs'),
  too_many_attempts: tx('auth.tooManyFailedAttemptsPlease'),
  local_disabled: tx('auth.passwordLoginIsNotAllowed'),
  sso_unavailable: tx('auth.ssoIsUnavailableContactThe'),
  sso_disabled: tx('auth.ssoLoginIsNotAllowed'),
  csrf_rejected: tx('common.reloadThePageAndTry'),
  network: tx('common.cannotConnectToTheServer'),
}

export function loginErrorMessage(code: string): string {
  return LOGIN_ERRORS[code] ?? tx('auth.couldNotLogInPlease')
}

/** Messages for /login?error=… (OIDC callback failures). Unknown values are not echoed. */
const CALLBACK_ERRORS: Record<string, string> = {
  sso_failed: tx('auth.ssoLoginFailedPleaseTry'),
  sso_not_registered: tx('auth.thisSsoAccountIsNot'),
  sso_disabled: tx('auth.ssoLoginIsNotAllowed'),
  sso_expired: tx('auth.timedOutPleaseLogIn'),
}

export function callbackErrorMessage(raw: unknown): string | null {
  const code = Array.isArray(raw) ? raw[0] : raw
  if (typeof code !== 'string' || !code) return null
  return CALLBACK_ERRORS[code] ?? tx('auth.loginFailedPleaseTryAgain')
}

export function newPasswordProblems(password: string): string[] {
  const n = [...password].length
  return n < 12 ? [tx('auth.theNewPasswordMustBe')] : n > 256 ? [tx('auth.theNewPasswordCanBe')] : []
}

const SETUP_ERRORS: Record<string, string> = {
  invalid_setup_code: tx('auth.theSetupCodeIsWrong'),
  invalid_username: tx('access.invalidUsername'),
  weak_password: tx('common.theNewPasswordDoesNot'),
  already_set_up: tx('auth.setupIsAlreadyDone'),
  unauthenticated: tx('auth.setupIsAlreadyDone'),
  csrf_rejected: tx('common.reloadThePageAndTry'),
  network: tx('common.cannotConnectToTheServer'),
}
export function setupErrorMessage(code: string): string {
  return SETUP_ERRORS[code] ?? tx('common.couldNotSave')
}

/** Client-side check of the password-change form (server re-checks). */
export function passwordProblems(current: string, next: string, confirm: string): string[] {
  const p: string[] = []
  if (!current) p.push(tx('auth.enterYourCurrentPassword'))
  p.push(...newPasswordProblems(next))
  if (next !== confirm) p.push(tx('auth.thePasswordsDoNotMatch'))
  if (current && next && current === next) p.push(tx('auth.theNewPasswordMustDiffer'))
  return p
}
