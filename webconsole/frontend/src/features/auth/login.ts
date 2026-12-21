// Pure logic of the login page (unit-tested): what to show for GET /api/auth/config and
// which message to show for an error code.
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

export const SSO_UNAVAILABLE_NOTE = 'SSO 設定が無効です。サーバー管理者に連絡してください。'
export const EXPIRED_MESSAGE = 'セッションが切れました。再度ログインしてください。'
export const SETUP_COMMAND = 'python -m romlogger_web.auth.cli create-owner --username <name>'
export const RECOVERY_COMMAND = 'python -m romlogger_web.auth.cli set-mode local'

/** Messages for POST /api/auth/login, /api/auth/oidc/start errors. One message for all bad credentials. */
const LOGIN_ERRORS: Record<string, string> = {
  invalid_credentials: 'ユーザー名またはパスワードが正しくありません。',
  too_many_attempts: 'ログインの失敗が続いたため、一時的にログインできません。15 分ほど待ってから再度お試しください。',
  local_disabled: 'このサーバーはパスワードでのログインを無効にしています（SSO のみ）。SSO でログインしてください。',
  sso_unavailable: 'SSO の設定が無効か、IdP に接続できません。サーバー管理者に連絡してください。',
  sso_disabled: 'このサーバーでは SSO ログインが有効になっていません。',
  csrf_rejected: '安全確認に失敗しました。ページを再読み込みしてからやり直してください。',
  network: 'サーバーに接続できません。',
}

export function loginErrorMessage(code: string): string {
  return LOGIN_ERRORS[code] ?? 'ログインできませんでした。時間をおいて再度お試しください。'
}

/** Messages for /login?error=… (OIDC callback failures). Unknown values are not echoed. */
const CALLBACK_ERRORS: Record<string, string> = {
  sso_failed: 'SSO でのログインに失敗しました。もう一度お試しください。続く場合はサーバー管理者に連絡してください。',
  sso_not_registered: 'この SSO アカウントはまだ利用者に紐付けられていません。管理者（オーナー）に SSO アカウントの紐付けを依頼してください。',
  sso_disabled: '現在の認証モードでは SSO ログインを利用できません。',
  sso_expired: 'SSO のログイン手続きの有効期限が切れました。もう一度ログインしてください。',
}

export function callbackErrorMessage(raw: unknown): string | null {
  const code = Array.isArray(raw) ? raw[0] : raw
  if (typeof code !== 'string' || !code) return null
  return CALLBACK_ERRORS[code] ?? 'ログインに失敗しました。もう一度お試しください。'
}

/** Client-side check of the password-change form (server re-checks). */
export function passwordProblems(current: string, next: string, confirm: string): string[] {
  const p: string[] = []
  if (!current) p.push('現在のパスワードを入力してください。')
  if ([...next].length < 12) p.push('新しいパスワードは 12 文字以上にしてください。')
  if ([...next].length > 256) p.push('新しいパスワードは 256 文字以内にしてください。')
  if (next !== confirm) p.push('確認用のパスワードが一致しません。')
  if (current && next && current === next) p.push('新しいパスワードは現在のものと別にしてください。')
  return p
}
