// api.ts against the contract mock through the real shared/adminClient (fetch stubbed).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AdminError } from '@/shared/adminClient'
import { clearAuth, setSession } from '@/shared/auth'
import { vehiclesApi } from './api'
import { AdminMock } from './mock/adminMock'

let mock: AdminMock
let requests: { url: string; init: RequestInit }[]

const CSRF = 'test-csrf-token-0123456789'

beforeEach(() => {
  setSession({ user: { id: 'u1', username: 'owner', role: 'owner' }, method: 'local', mode: 'local', expires_at: '', idle_expires_at: '', csrf_token: CSRF })
  mock = new AdminMock().seed()
  requests = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    requests.push({ url, init })
    const path = url.replace(/^\/api\/admin\//, '')
    const r = mock.handle(init.method ?? 'GET', path, init.body ? JSON.parse(String(init.body)) : undefined)
    return new Response(JSON.stringify(r.body), { status: r.status, headers: { 'Content-Type': 'application/json' } })
  })
})
afterEach(() => { vi.unstubAllGlobals(); clearAuth() })

describe('vehiclesApi', () => {
  it('lists, creates and renames vehicles via the proxy with CSRF header on POST', async () => {
    expect((await vehiclesApi.listVehicles()).map((v) => v.display_name)).toEqual(['合成テスト車両A（架空）', '合成テスト車両B（架空）'])
    const v = await vehiclesApi.createVehicle('新しい車両')
    expect(v.devices).toEqual({ active: 0, revoked: 0 })
    const post = requests.at(-1)!
    expect(post.url).toBe('/api/admin/vehicles')
    expect((post.init.headers as Record<string, string>)['X-RomLogger-CSRF']).toBe(CSRF)
    expect((post.init.headers as Record<string, string>)['Content-Type']).toBe('application/json')
    expect((await vehiclesApi.renameVehicle(v.vehicle_id, '改名')).display_name).toBe('改名')
  })

  it('refuses malformed IDs before any request is sent', async () => {
    const n = requests.length
    expect(() => vehiclesApi.getVehicle('../me')).toThrow(AdminError)
    expect(() => vehiclesApi.revokeDevice('x/revoke')).toThrow(AdminError)
    expect(() => vehiclesApi.listCodes('not-a-uuid')).toThrow(AdminError)
    expect(requests.length).toBe(n)
  })

  it('validates TTL range client side (60–900)', () => {
    const vid = mock.vehicles[0].vehicle_id
    expect(() => vehiclesApi.issueCode(vid, 59)).toThrow(/60〜900/)
    expect(() => vehiclesApi.issueCode(vid, 901)).toThrow(/60〜900/)
    expect(() => vehiclesApi.issueCode(vid, 120.5)).toThrow()
  })

  it('issues a code once; history never contains the code value', async () => {
    const vid = mock.vehicles[0].vehicle_id
    const c = await vehiclesApi.issueCode(vid, 300)
    expect(c.pairing_code).toMatch(/^\d{8}$/)
    const hist = await vehiclesApi.listCodes(vid)
    expect(JSON.stringify(hist)).not.toContain(c.pairing_code)
    expect(hist.codes[0].state).toBe('pending')
    expect(JSON.stringify(await vehiclesApi.listVehicles())).not.toContain(c.pairing_code)
    // a second issue revokes the first (server rule, mirrored by the mock)
    await vehiclesApi.issueCode(vid)
    expect((await vehiclesApi.listCodes(vid)).codes.map((x) => x.state)).toEqual(['pending', 'revoked'])
    expect((await vehiclesApi.revokePendingCodes(vid)).revoked_codes).toBe(1)
  })

  it('revokes a device with the confirmation id and is idempotent', async () => {
    const d = mock.devices.find((x) => x.state === 'active')!
    const r1 = await vehiclesApi.revokeDevice(d.device_id)
    expect(r1.newly_revoked).toBe(true)
    expect(requests.at(-1)!.init.body).toBe(JSON.stringify({ confirm_device_id: d.device_id }))
    expect((await vehiclesApi.revokeDevice(d.device_id)).newly_revoked).toBe(false)
    expect(await vehiclesApi.listDevices({ state: 'active' })).toHaveLength(0)
  })

  it('builds device filters into the query string', async () => {
    const vid = mock.vehicles[0].vehicle_id
    await vehiclesApi.listDevices({ vehicleId: vid, state: 'revoked' })
    expect(requests.at(-1)!.url).toBe(`/api/admin/devices?vehicle_id=${vid}&state=revoked`)
    await vehiclesApi.listDevices({ state: 'all' })
    expect(requests.at(-1)!.url).toBe('/api/admin/devices')
  })

  it('registers, shows and removes a logger definition', async () => {
    const vid = mock.vehicles[0].vehicle_id
    expect((await vehiclesApi.getDefinition(vid)).definition).toBeNull()
    const made = await vehiclesApi.registerDefinition(vid, 'a.xml', btoa('<logger/>'))
    expect(requests.at(-1)!.url).toBe(`/api/admin/vehicles/${vid}/logger-definition`)
    expect(made.status).toBe('registered')
    expect((await vehiclesApi.registerDefinition(vid, 'a.xml', btoa('<logger/>'))).status).toBe('already_registered')
    await expect(vehiclesApi.removeDefinition(vid, 'f'.repeat(64))).rejects.toMatchObject({ status: 409 })
    await vehiclesApi.removeDefinition(vid, made.sha256)
    expect((await vehiclesApi.getDefinition(vid)).definition).toBeNull()
  })

  it('surfaces contract errors as AdminError with code', async () => {
    mock.enrollment = false
    await expect(vehiclesApi.issueCode(mock.vehicles[0].vehicle_id)).rejects.toMatchObject({ status: 503, code: 'enrollment_unavailable' })
    await expect(vehiclesApi.getVehicle('00000000-0000-4000-8000-0000000000ff')).rejects.toMatchObject({ status: 404, code: 'not_found' })
  })
})

describe('AdminMock exchange (mock Android)', () => {
  it('consumes a pending code once and rejects reuse / revoked / expired codes', () => {
    let now = Date.parse('2026-12-21T01:00:00Z')
    const m = new AdminMock({ now: () => now }).seed()
    const vid = m.vehicles[0].vehicle_id
    const issue = () => (m.handle('POST', 'enrollment-codes', { vehicle_id: vid, ttl_seconds: 60 }).body as { pairing_code: string }).pairing_code
    const c1 = issue()
    expect(m.exchange(c1)).not.toBeNull()
    expect(m.exchange(c1)).toBeNull()
    const c2 = issue(); m.handle('POST', `vehicles/${vid}/enrollment-codes/revoke`, {})
    expect(m.exchange(c2)).toBeNull()
    const c3 = issue(); now += 61_000
    expect(m.exchange(c3)).toBeNull()
  })
})
