// Pure logic of the Web Access settings page (unit-tested).
import { tx } from '@/shared/i18n'
import type { AuthMethod, AuthMode } from '@/shared/auth'
import type { AuthSettings } from '@/shared/authApi'

export const MODES: { mode: AuthMode; title: string; text: string }[] = [
  { mode: 'local', title: tx('common.passwordOnly'), text: tx('access.logInWithAUsername') },
  { mode: 'hybrid', title: tx('common.passwordAndSso'), text: tx('access.eitherOneCanBeUsed') },
  { mode: 'sso_only', title: tx('common.ssoOnly'), text: tx('access.passwordLoginWillNoLonger') },
]

export interface ModeOption { mode: AuthMode; disabled: boolean; reason: string | null }

/** Which modes can be selected now, and why not. The server re-checks every condition. */
export function modeOptions(s: Pick<AuthSettings, 'mode' | 'oidc' | 'me'>): ModeOption[] {
  return MODES.map(({ mode }) => {
    if (mode === s.mode) return { mode, disabled: true, reason: tx('access.thisIsTheCurrentMethod') }
    if (mode === 'local') return { mode, disabled: false, reason: null }
    if (!s.oidc.configured) return { mode, disabled: true, reason: tx('access.unavailableBecauseSsoIsNot') }
    if (mode === 'sso_only' && !s.me.sso_verified) {
      return {
        mode, disabled: true,
        reason: s.me.sso_linked
          ? tx('access.availableAfterYouLogIn')
          : tx('access.linkYourAccountToSso'),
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
  if (to === 'local') lines.push(tx('access.theLoginPageShowsOnly'))
  if (to === 'hybrid') lines.push(tx('access.theLoginPageShowsBoth'))
  if (to === 'sso_only') lines.push(tx('access.passwordLoginWillNoLonger2'))
  if (!localAllowed && from !== 'sso_only') lines.push(tx('access.everyoneLoggedInWithA'))
  if (!ssoAllowed && from !== 'local') lines.push(tx('access.everyoneLoggedInWithSso'))
  const selfLogout = (myMethod === 'local' && !localAllowed) || (myMethod === 'oidc' && !ssoAllowed)
  if (selfLogout) lines.push(tx('access.youWillBeLoggedOut2', { method: myMethod === 'local' ? tx('access.withSso') : tx('access.withYourPassword') }))
  return { lines, selfLogout }
}

const SETTINGS_ERRORS: Record<string, string> = {
  sso_not_verified: tx('access.toAllowSsoOnlyFirst'),
  oidc_not_configured: tx('access.ssoIsNotConfiguredSet'),
  sso_unavailable: tx('access.ssoIsUnavailableCheckThe'),
  forbidden: tx('access.onlyTheOwnerCanDo'),
  csrf_rejected: tx('common.reloadThePageAndTry'),
  not_found: tx('access.userNotFoundReloadThe'),
  invalid_username: tx('access.invalidUsername'),
  username_taken: tx('access.usernameTaken'),
  weak_password: tx('common.theNewPasswordDoesNot'),
  own_account: tx('access.ownAccount'),
  setting_locked: tx('server_settings.fixed'),
  https_required: tx('access.ssoNeedsHttps'),
  invalid_issuer: tx('access.invalidIssuer'),
  oidc_unreachable: tx('access.issuerUnreachable'),
  oidc_issuer_mismatch: tx('access.issuerMismatch'),
  would_lock_out: tx('access.wouldLockOut'),
  network: tx('common.cannotConnectToTheServer'),
}

export function settingsErrorMessage(code: string, serverMessage?: string): string {
  return SETTINGS_ERRORS[code] ?? (serverMessage ? tx('access.theOperationFailed', { message: serverMessage }) : tx('access.theOperationFailed2'))
}

export function fmtScopes(s: string | string[] | null | undefined): string {
  if (!s) return '—'
  return Array.isArray(s) ? s.join(' ') : s
}
