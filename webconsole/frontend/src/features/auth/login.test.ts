import { describe, expect, it } from 'vitest'
import { callbackErrorMessage, loginErrorMessage, loginView, passwordProblems } from './login'
import type { AuthConfig } from '@/shared/auth'

const cfg = (mode: AuthConfig['mode'], extra: Partial<AuthConfig> = {}, ssoAvailable = true): AuthConfig =>
  ({ mode, local_enabled: mode !== 'sso_only', sso: { available: ssoAvailable, label: 'Example SSO' }, setup_required: false, browser_setup: false, ...extra })

describe('loginView', () => {
  it('local: form only', () => {
    expect(loginView(cfg('local', {}, false))).toMatchObject({ showForm: true, showSso: false, ssoUnavailable: false, setup: false })
  })
  it('hybrid: form + SSO button with the configured label', () => {
    expect(loginView(cfg('hybrid'))).toMatchObject({ showForm: true, showSso: true, ssoLabel: 'Example SSO' })
  })
  it('sso_only: SSO only, never password inputs (even if local_enabled were true)', () => {
    expect(loginView(cfg('sso_only'))).toMatchObject({ showForm: false, showSso: true })
    expect(loginView(cfg('sso_only', { local_enabled: true }))).toMatchObject({ showForm: false })
  })
  it('SSO not available: no working button, a note instead', () => {
    expect(loginView(cfg('hybrid', {}, false))).toMatchObject({ showForm: true, showSso: false, ssoUnavailable: true })
    expect(loginView(cfg('sso_only', {}, false))).toMatchObject({ showForm: false, showSso: false, ssoUnavailable: true })
  })
  it('setup_required: guidance only', () => {
    expect(loginView(cfg('local', { setup_required: true }))).toMatchObject({ setup: true, showForm: false, showSso: false })
  })
  it('local_enabled false hides the form', () => {
    expect(loginView(cfg('hybrid', { local_enabled: false }))).toMatchObject({ showForm: false, showSso: true })
  })
})

describe('messages', () => {
  it('one message for every bad-credential case; known codes are specific', () => {
    expect(loginErrorMessage('invalid_credentials')).toContain('ユーザー名またはパスワード')
    expect(loginErrorMessage('too_many_attempts')).toContain('待って')
    expect(loginErrorMessage('local_disabled')).toContain('SSO')
    expect(loginErrorMessage('???')).not.toContain('???')
  })
  it('callback errors map to friendly text and never echo unknown input', () => {
    expect(callbackErrorMessage('sso_not_registered')).toContain('連携していません')
    expect(callbackErrorMessage('sso_expired')).toContain('時間切れ')
    expect(callbackErrorMessage('<script>')).not.toContain('<script>')
    expect(callbackErrorMessage(undefined)).toBeNull()
    expect(callbackErrorMessage(['sso_failed'])).toContain('失敗')
  })
  it('password rules: 12–256 chars, confirmation, differs from current', () => {
    expect(passwordProblems('old-password', 'short', 'short').join()).toContain('12 文字以上')
    expect(passwordProblems('old-password', 'x'.repeat(257), 'x'.repeat(257)).join()).toContain('256 文字以内')
    expect(passwordProblems('old-password', 'new-password-1', 'new-password-2').join()).toContain('一致しません')
    expect(passwordProblems('', 'new-password-1', 'new-password-1').join()).toContain('現在のパスワード')
    expect(passwordProblems('old-password', 'new-password-1', 'new-password-1')).toEqual([])
  })
})
