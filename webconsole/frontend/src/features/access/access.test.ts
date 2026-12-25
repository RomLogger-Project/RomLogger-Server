import { describe, expect, it } from 'vitest'
import { modeOptions, settingsErrorMessage, switchEffect } from './access'

const oidc = (configured: boolean) => ({ configured, issuer: null, client_id: null, redirect_uri: null, scopes: null, client_secret_set: false, label: null, locked: false })
const opt = (r: ReturnType<typeof modeOptions>, m: string) => r.find((o) => o.mode === m)!

describe('modeOptions', () => {
  it('without OIDC only local is possible', () => {
    const r = modeOptions({ mode: 'local', oidc: oidc(false), me: { sso_linked: false, sso_verified: false } })
    expect(opt(r, 'local').disabled).toBe(true) // current
    expect(opt(r, 'hybrid')).toMatchObject({ disabled: true })
    expect(opt(r, 'sso_only').reason).toContain('設定されていない')
  })
  it('sso_only stays disabled until the operator verified their SSO login', () => {
    const linked = modeOptions({ mode: 'hybrid', oidc: oidc(true), me: { sso_linked: true, sso_verified: false } })
    expect(opt(linked, 'sso_only')).toMatchObject({ disabled: true })
    expect(opt(linked, 'sso_only').reason).toContain('一度ログインすると')
    expect(opt(linked, 'local').disabled).toBe(false)
    const none = modeOptions({ mode: 'local', oidc: oidc(true), me: { sso_linked: false, sso_verified: false } })
    expect(opt(none, 'sso_only').reason).toContain('SSO と連携し')
    expect(opt(none, 'hybrid').disabled).toBe(false)
    const ok = modeOptions({ mode: 'hybrid', oidc: oidc(true), me: { sso_linked: true, sso_verified: true } })
    expect(opt(ok, 'sso_only').disabled).toBe(false)
  })
})

describe('switchEffect', () => {
  it('sso_only logs out local sessions including your own local session', () => {
    const e = switchEffect('hybrid', 'sso_only', 'local')
    expect(e.selfLogout).toBe(true)
    expect(e.lines.join()).toContain('パスワードでログインしている全員')
    expect(switchEffect('hybrid', 'sso_only', 'oidc').selfLogout).toBe(false)
  })
  it('local logs out SSO sessions', () => {
    expect(switchEffect('hybrid', 'local', 'oidc').selfLogout).toBe(true)
    expect(switchEffect('hybrid', 'local', 'local').selfLogout).toBe(false)
    expect(switchEffect('sso_only', 'local', 'oidc').lines.join()).toContain('SSO でログインしている全員')
  })
  it('hybrid keeps both methods', () => {
    const e = switchEffect('local', 'hybrid', 'local')
    expect(e.selfLogout).toBe(false)
    expect(e.lines.join()).not.toContain('失効')
  })
})

it('settings errors', () => {
  expect(settingsErrorMessage('sso_not_verified')).toContain('SSO で一度ログイン')
  expect(settingsErrorMessage('weird', 'server says')).toContain('server says')
})
