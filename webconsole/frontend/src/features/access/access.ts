// Pure logic of the Web Access settings page (unit-tested).
import type { AuthMethod, AuthMode } from '@/shared/auth'
import type { AuthSettings } from '@/shared/authApi'

export const MODES: { mode: AuthMode; title: string; text: string }[] = [
  { mode: 'local', title: 'ローカルのみ（local）', text: 'このサーバーに登録したユーザー名とパスワードでログインします。SSO の設定は不要です。既定のモードです。' },
  { mode: 'hybrid', title: 'ローカル＋SSO（hybrid）', text: 'パスワードと SSO のどちらでもログインできます。ログイン画面に両方が表示されます。SSO の設定（サーバーの環境変数）が必要です。' },
  { mode: 'sso_only', title: 'SSO のみ（sso_only）', text: 'SSO だけでログインします。ログイン画面にパスワード入力は表示されず、サーバー側でもパスワードでのログインを拒否します。' },
]

export interface ModeOption { mode: AuthMode; disabled: boolean; reason: string | null }

/** Which modes can be selected now, and why not. The server re-checks every condition. */
export function modeOptions(s: Pick<AuthSettings, 'mode' | 'oidc' | 'me'>): ModeOption[] {
  return MODES.map(({ mode }) => {
    if (mode === s.mode) return { mode, disabled: true, reason: '現在のモードです。' }
    if (mode === 'local') return { mode, disabled: false, reason: null }
    if (!s.oidc.configured) return { mode, disabled: true, reason: 'SSO（OIDC）がサーバーで設定されていないため選べません。' }
    if (mode === 'sso_only' && !s.me.sso_verified) {
      return {
        mode, disabled: true,
        reason: s.me.sso_linked
          ? 'あなたのアカウントに紐付けた SSO でまだ一度もログインしていません。SSO でログインできることを確認してから選べます（締め出し防止）。'
          : 'あなたのアカウントに SSO が紐付いていません。「このアカウントに SSO を紐付け」を行い、SSO でログインできることを確認してから選べます（締め出し防止）。',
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
  if (to === 'local') lines.push('ログイン画面には ユーザー名・パスワード だけが表示されます。')
  if (to === 'hybrid') lines.push('ログイン画面に ユーザー名・パスワード と SSO ボタンの両方が表示されます。')
  if (to === 'sso_only') lines.push('ログイン画面にパスワード入力は表示されず、サーバーもパスワードでのログインを拒否します。SSO が紐付いていない利用者はログインできなくなります。')
  if (!localAllowed && from !== 'sso_only') lines.push('パスワードでログインしている全員のセッションが失効し、ログアウトされます。')
  if (!ssoAllowed && from !== 'local') lines.push('SSO でログインしている全員のセッションが失効し、ログアウトされます。')
  const selfLogout = (myMethod === 'local' && !localAllowed) || (myMethod === 'oidc' && !ssoAllowed)
  if (selfLogout) lines.push(`あなた自身も${myMethod === 'local' ? 'パスワード' : 'SSO'}でログインしているため、切替後にログアウトされます。${myMethod === 'local' ? 'SSO で' : 'パスワードで'}ログインし直してください。`)
  return { lines, selfLogout }
}

const SETTINGS_ERRORS: Record<string, string> = {
  sso_not_verified: 'SSO のみにするには、あなたのアカウントに紐付けた SSO で一度ログインに成功している必要があります。SSO を紐付けてから SSO でログインし直し、再度お試しください。',
  oidc_not_configured: 'SSO（OIDC）がサーバーで設定されていません。サーバーの環境変数 WEB_OIDC_* を設定してください。',
  sso_unavailable: 'SSO（OIDC）が利用できません。サーバーの設定または IdP の状態を確認してください。',
  forbidden: 'この操作はオーナーだけが行えます。',
  csrf_rejected: '安全確認に失敗しました。ページを再読み込みしてからやり直してください。',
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
