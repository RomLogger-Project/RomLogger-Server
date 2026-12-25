// Pure logic of the Web Access settings page (unit-tested).
import type { AuthMethod, AuthMode } from '@/shared/auth'
import type { AuthSettings } from '@/shared/authApi'

export const MODES: { mode: AuthMode; title: string; text: string }[] = [
  { mode: 'local', title: 'パスワードのみ', text: 'ユーザー名とパスワードでログインします。' },
  { mode: 'hybrid', title: 'パスワードと SSO', text: 'どちらでもログインできます。' },
  { mode: 'sso_only', title: 'SSO のみ', text: 'パスワードではログインできなくなります。' },
]

export interface ModeOption { mode: AuthMode; disabled: boolean; reason: string | null }

/** Which modes can be selected now, and why not. The server re-checks every condition. */
export function modeOptions(s: Pick<AuthSettings, 'mode' | 'oidc' | 'me'>): ModeOption[] {
  return MODES.map(({ mode }) => {
    if (mode === s.mode) return { mode, disabled: true, reason: '現在の方法です。' }
    if (mode === 'local') return { mode, disabled: false, reason: null }
    if (!s.oidc.configured) return { mode, disabled: true, reason: 'SSO が設定されていないため選べません。' }
    if (mode === 'sso_only' && !s.me.sso_verified) {
      return {
        mode, disabled: true,
        reason: s.me.sso_linked
          ? 'SSO で一度ログインすると選べます。'
          : 'あなたのアカウントを SSO と連携し、SSO で一度ログインすると選べます。',
      }
    }
    return { mode, disabled: false, reason: null }
  })
}

export interface SwitchEffect { lines: string[]; selfLogout: boolean }

/** What switching the mode does, including to the operator's own session. */
export function switchEffect(from: AuthMode, to: AuthMode, myMethod: AuthMethod): SwitchEffect {
  const lines: string[] = []
  const localAllowed = to !== 'sso_only'
  const ssoAllowed = to !== 'local'
  if (to === 'local') lines.push('ログイン画面にはユーザー名とパスワードの欄だけが表示されます。')
  if (to === 'hybrid') lines.push('ログイン画面にパスワードの欄と SSO のボタンの両方が表示されます。')
  if (to === 'sso_only') lines.push('パスワードではログインできなくなります。SSO と連携していない利用者はログインできません。')
  if (!localAllowed && from !== 'sso_only') lines.push('パスワードでログインしている全員がログアウトされます。')
  if (!ssoAllowed && from !== 'local') lines.push('SSO でログインしている全員がログアウトされます。')
  const selfLogout = (myMethod === 'local' && !localAllowed) || (myMethod === 'oidc' && !ssoAllowed)
  if (selfLogout) lines.push(`あなたもログアウトされます。${myMethod === 'local' ? 'SSO で' : 'パスワードで'}ログインし直してください。`)
  return { lines, selfLogout }
}

const SETTINGS_ERRORS: Record<string, string> = {
  sso_not_verified: 'SSO のみにするには、あなたのアカウントを SSO と連携し、SSO で一度ログインしておく必要があります。',
  oidc_not_configured: 'SSO が設定されていません。サーバーの環境変数 WEB_OIDC_* を設定してください。',
  sso_unavailable: 'SSO を利用できません。サーバーの設定か、SSO の提供元の状態を確認してください。',
  forbidden: 'この操作はオーナーだけが行えます。',
  csrf_rejected: 'ページを再読み込みしてから、もう一度お試しください。',
  not_found: '対象の利用者が見つかりません。一覧を再読み込みしてください。',
  network: 'サーバーに接続できません。',
}

export function settingsErrorMessage(code: string, serverMessage?: string): string {
  return SETTINGS_ERRORS[code] ?? (serverMessage ? `操作できませんでした：${serverMessage}` : '操作できませんでした。')
}

export function fmtScopes(s: string | string[] | null | undefined): string {
  if (!s) return '—'
  return Array.isArray(s) ? s.join(' ') : s
}
