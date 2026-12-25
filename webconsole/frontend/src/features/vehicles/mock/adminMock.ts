// In-memory stand-in for the W3 admin API (admin_api_v1.md v0.1), used by unit tests
// and by the Playwright spec until the real API is integrated (W5). It is NOT imported
// by application code, so it never ships in the bundle. Values are synthetic.
// Keep it free of '@/…' imports: Playwright loads it directly from node.
import type { AdminDevice, AdminVehicle, CodeState, CodeStatus, DefinitionState, IssuedCode, LoggerDefinition, RemovedVehicle } from '../api'

export interface MockResponse { status: number; body: unknown }

interface Code { enrollment_id: string; vehicle_id: string; code: string; created_at: string; expires_at: string; consumed_at: string | null; revoked_at: string | null; device_id: string | null }

export interface MockOptions { enrollment?: boolean; now?: () => number }

export class AdminMock {
  vehicles: AdminVehicle[] = []
  removed: RemovedVehicle[] = []
  devices: AdminDevice[] = []
  codes: Code[] = []
  definitions = new Map<string, LoggerDefinition & { content: string }>()
  /** what the (mock) devices report about the definition they use */
  definitionState: DefinitionState = 'unknown'
  enrollment: boolean
  /** every mutation the UI sent: lets tests assert what was (not) sent */
  calls: { method: string; path: string; body: unknown }[] = []
  /** force the next matching request to fail with this error */
  failNext: { match: RegExp; status: number; code: string; message: string } | null = null
  private seq = 0
  private now: () => number

  constructor(opts: MockOptions = {}) {
    this.enrollment = opts.enrollment ?? true
    this.now = opts.now ?? Date.now
  }

  private uuid(): string {
    this.seq += 1
    return `00000000-0000-4000-8000-${String(this.seq).padStart(12, '0')}`
  }
  private iso(ms = this.now()): string { return new Date(ms).toISOString().replace('Z', '+00:00') }

  /** Seed: one vehicle with an active and a revoked device. */
  seed(): this {
    const v = this.addVehicle('合成テスト車両A（架空）')
    this.addVehicle('合成テスト車両B（架空）')
    this.addDevice(v.vehicle_id, 'active')
    this.addDevice(v.vehicle_id, 'revoked')
    v.last_received_at = this.iso(this.now() - 3600_000)
    return this
  }

  addVehicle(name: string): AdminVehicle {
    const v: AdminVehicle = { vehicle_id: this.uuid(), display_name: name, created_at: this.iso(), devices: { active: 0, revoked: 0 }, last_received_at: null, pending_code: null }
    this.vehicles.push(v)
    return v
  }

  addDevice(vehicleId: string, state: 'active' | 'revoked' = 'active'): AdminDevice {
    const v = this.vehicles.find((x) => x.vehicle_id === vehicleId)!
    const d: AdminDevice = {
      device_id: this.uuid(), vehicle_id: vehicleId, vehicle_display_name: v.display_name, display_name: null, state,
      created_at: this.iso(), revoked_at: state === 'revoked' ? this.iso() : null,
      last_status_at: null, last_run_at: null, plan_delivery: 'disabled',
    }
    this.devices.push(d)
    return d
  }

  /** What a (mock) Android client does with the code: POST /api/agent/v1/enrollment/exchange. */
  exchange(code: string): AdminDevice | null {
    const c = this.codes.find((x) => x.code === code)
    if (!c || this.codeState(c) !== 'pending') return null
    const d = this.addDevice(c.vehicle_id)
    c.consumed_at = this.iso()
    c.device_id = d.device_id
    return d
  }

  private codeState(c: Code): CodeState {
    if (c.consumed_at) return 'consumed'
    if (c.revoked_at) return 'revoked'
    if (new Date(c.expires_at).getTime() <= this.now()) return 'expired'
    return 'pending'
  }

  private view(v: AdminVehicle): AdminVehicle {
    const devs = this.devices.filter((d) => d.vehicle_id === v.vehicle_id)
    const pending = this.codes.filter((c) => c.vehicle_id === v.vehicle_id && this.codeState(c) === 'pending').at(-1)
    return {
      ...v,
      devices: { active: devs.filter((d) => d.state === 'active').length, revoked: devs.filter((d) => d.state === 'revoked').length },
      pending_code: pending ? { enrollment_id: pending.enrollment_id, expires_at: pending.expires_at } : null,
    }
  }

  private definitionView({ content: _content, ...view }: LoggerDefinition & { content: string }): LoggerDefinition { return view }

  private err(status: number, code: string, message: string): MockResponse {
    return { status, body: { error: { code, message } } }
  }

  private nameError(body: unknown): string | null {
    const b = body as Record<string, unknown>
    if (!b || typeof b !== 'object' || Object.keys(b).some((k) => k !== 'display_name')) return 'display_name'
    const n = typeof b.display_name === 'string' ? b.display_name.trim() : ''
    if (!n || [...n].length > 80 || /[\u0000-\u001f\u007f-\u009f]/.test(n)) return 'display_name'
    return null
  }

  /** path is relative to /api/admin/ (may include a query string). */
  handle(method: string, rawPath: string, body?: unknown): MockResponse {
    const [path, qs = ''] = rawPath.split('?')
    const q = new URLSearchParams(qs)
    if (method === 'POST') this.calls.push({ method, path: rawPath, body })
    if (this.failNext && this.failNext.match.test(`${method} ${path}`)) {
      const f = this.failNext; this.failNext = null
      return this.err(f.status, f.code, f.message)
    }
    let m: RegExpMatchArray | null
    const vehicle = (vid: string) => this.vehicles.find((v) => v.vehicle_id === vid)

    if (method === 'GET' && path === 'me') {
      return { status: 200, body: { subject_hint: '3f2a9c0d1b7e', roles: ['admin', 'approver', 'planner', 'reader'], owner: true, vehicle_count: this.vehicles.length, features: { enrollment: this.enrollment } } }
    }
    if (method === 'GET' && path === 'vehicles') {
      const list = [...this.vehicles].sort((a, b) => a.display_name.localeCompare(b.display_name) || a.vehicle_id.localeCompare(b.vehicle_id))
      return { status: 200, body: { vehicles: list.map((v) => this.view(v)) } }
    }
    if (method === 'POST' && path === 'vehicles') {
      if (this.nameError(body)) return this.err(422, 'invalid_request', 'display_name が不正です')
      const v = this.addVehicle((body as { display_name: string }).display_name.trim())
      return { status: 201, body: this.view(v) }
    }
    if (method === 'GET' && path === 'vehicles/removed') return { status: 200, body: { vehicles: this.removed } }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})\/remove$/)) && method === 'POST') {
      const v = vehicle(m[1]); if (!v) return this.err(404, 'not_found', '車両が見つかりません')
      if ((body as { confirm_vehicle_id?: string })?.confirm_vehicle_id !== v.vehicle_id) return this.err(409, 'conflict', '確認用の車両 ID が一致しません')
      const active = this.devices.filter((d) => d.vehicle_id === v.vehicle_id && d.state === 'active')
      for (const d of active) { d.state = 'revoked'; d.revoked_at = this.iso() }
      this.vehicles = this.vehicles.filter((x) => x !== v)
      this.removed.unshift({ vehicle_id: v.vehicle_id, display_name: v.display_name, created_at: v.created_at, removed_at: this.iso(), last_received_at: v.last_received_at })
      return { status: 200, body: { vehicle_id: v.vehicle_id, removed_at: this.iso(), revoked_devices: active.length, revoked_codes: 0 } }
    }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})\/restore$/)) && method === 'POST') {
      const r = this.removed.find((x) => x.vehicle_id === m![1]); if (!r) return this.err(404, 'not_found', '車両が見つかりません')
      this.removed = this.removed.filter((x) => x !== r)
      const v: AdminVehicle = { vehicle_id: r.vehicle_id, display_name: r.display_name, created_at: r.created_at, devices: { active: 0, revoked: 0 }, last_received_at: r.last_received_at, pending_code: null }
      this.vehicles.push(v)
      return { status: 200, body: this.view(v) }
    }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})$/)) && method === 'GET') {
      const v = vehicle(m[1]); return v ? { status: 200, body: this.view(v) } : this.err(404, 'not_found', '車両が見つかりません')
    }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})\/display-name$/)) && method === 'POST') {
      const v = vehicle(m[1]); if (!v) return this.err(404, 'not_found', '車両が見つかりません')
      if (this.nameError(body)) return this.err(422, 'invalid_request', 'display_name が不正です')
      v.display_name = (body as { display_name: string }).display_name.trim()
      for (const d of this.devices) if (d.vehicle_id === v.vehicle_id) d.vehicle_display_name = v.display_name
      return { status: 200, body: this.view(v) }
    }
    if (method === 'GET' && path === 'devices') {
      const vid = q.get('vehicle_id'); const st = q.get('state') ?? 'all'
      if (vid && !vehicle(vid)) return this.err(404, 'not_found', '車両が見つかりません')
      if (!['active', 'revoked', 'all'].includes(st)) return this.err(422, 'invalid_request', 'state が不正です')
      const list = this.devices
        .filter((d) => (!vid || d.vehicle_id === vid) && (st === 'all' || d.state === st))
        .sort((a, b) => (a.state === b.state ? b.created_at.localeCompare(a.created_at) : a.state === 'active' ? -1 : 1))
      return { status: 200, body: { devices: list } }
    }
    if ((m = path.match(/^devices\/([0-9a-f-]{36})\/revoke$/)) && method === 'POST') {
      const d = this.devices.find((x) => x.device_id === m![1]); if (!d) return this.err(404, 'not_found', '端末が見つかりません')
      if ((body as { confirm_device_id?: string })?.confirm_device_id !== d.device_id) return this.err(409, 'conflict', '確認 ID が一致しません')
      const newly = d.state === 'active'
      if (newly) { d.state = 'revoked'; d.revoked_at = this.iso() }
      return { status: 200, body: { device_id: d.device_id, vehicle_id: d.vehicle_id, state: 'revoked', newly_revoked: newly, revoked_at: d.revoked_at } }
    }
    if ((m = path.match(/^devices\/([0-9a-f-]{36})\/display-name$/)) && method === 'POST') {
      const d = this.devices.find((x) => x.device_id === m![1])
      if (!d) return this.err(404, 'not_found', '端末が見つかりません')
      const name = (body as { display_name: string | null }).display_name
      if (name !== null && this.nameError(body)) return this.err(422, 'invalid_request', 'display_name が不正です')
      d.display_name = name === null ? null : name.trim()
      return { status: 200, body: { device_id: d.device_id, display_name: d.display_name } }
    }
    if ((m = path.match(/^devices\/([0-9a-f-]{36})\/remote-changes$/)) && method === 'POST') {
      const d = this.devices.find((x) => x.device_id === m![1])
      if (!d) return { status: 404, body: { error: { code: 'not_found', message: '端末が見つかりません' } } }
      d.plan_delivery = (body as { allowed: boolean }).allowed ? 'simulated' : 'disabled'
      return { status: 200, body: { device_id: d.device_id, allowed: d.plan_delivery === 'simulated' } }
    }
    if (method === 'POST' && path === 'enrollment-codes') {
      const b = body as { vehicle_id?: string; ttl_seconds?: number }
      const v = b?.vehicle_id ? vehicle(b.vehicle_id) : undefined
      if (!v) return this.err(404, 'not_found', '車両が見つかりません')
      const ttl = b.ttl_seconds ?? 300
      if (!Number.isInteger(ttl) || ttl < 60 || ttl > 900) return this.err(422, 'invalid_request', 'ttl_seconds が範囲外です')
      if (!this.enrollment) return this.err(503, 'enrollment_unavailable', 'ペアリングは無効です')
      for (const c of this.codes) if (c.vehicle_id === v.vehicle_id && this.codeState(c) === 'pending') c.revoked_at = this.iso()
      const code = String(10_000_000 + ((this.seq * 7_654_321) % 89_999_999)).slice(0, 8)
      const c: Code = { enrollment_id: this.uuid(), vehicle_id: v.vehicle_id, code, created_at: this.iso(), expires_at: this.iso(this.now() + ttl * 1000), consumed_at: null, revoked_at: null, device_id: null }
      this.codes.push(c)
      const out: IssuedCode = { enrollment_id: c.enrollment_id, vehicle_id: v.vehicle_id, vehicle_display_name: v.display_name, pairing_code: code, pairing_code_display: `${code.slice(0, 4)}-${code.slice(4)}`, expires_at: c.expires_at, warning: 'Shown once. Not stored.' }
      return { status: 201, body: out }
    }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})\/enrollment-codes$/)) && method === 'GET') {
      const v = vehicle(m[1]); if (!v) return this.err(404, 'not_found', '車両が見つかりません')
      const limit = Number(q.get('limit') ?? 10)
      const codes: CodeStatus[] = this.codes.filter((c) => c.vehicle_id === v.vehicle_id).reverse().slice(0, limit).map((c) => ({
        enrollment_id: c.enrollment_id, state: this.codeState(c), created_at: c.created_at, expires_at: c.expires_at,
        consumed_at: c.consumed_at, revoked_at: c.revoked_at, device_id: c.device_id,
        device_state: c.device_id ? this.devices.find((d) => d.device_id === c.device_id)?.state ?? null : null,
      }))
      return { status: 200, body: { vehicle_id: v.vehicle_id, vehicle_display_name: v.display_name, codes } }
    }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})\/enrollment-codes\/revoke$/)) && method === 'POST') {
      const v = vehicle(m[1]); if (!v) return this.err(404, 'not_found', '車両が見つかりません')
      let n = 0
      for (const c of this.codes) if (c.vehicle_id === v.vehicle_id && this.codeState(c) === 'pending') { c.revoked_at = this.iso(); n += 1 }
      return { status: 200, body: { vehicle_id: v.vehicle_id, revoked_codes: n } }
    }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})\/logger-definition$/))) {
      const v = vehicle(m[1]); if (!v) return this.err(404, 'not_found', '車両が見つかりません')
      const current = this.definitions.get(v.vehicle_id)
      if (method === 'GET') {
        const devices = this.devices.filter((d) => d.vehicle_id === v.vehicle_id && d.state === 'active').map((d) => ({
          device_id: d.device_id, device_created_at: d.created_at, state: this.definitionState,
          reported_at: this.definitionState === 'unknown' ? null : this.iso(),
        }))
        return { status: 200, body: { definition: current ? this.definitionView(current) : null, devices } }
      }
      const b = body as { file_label: string; content_base64: string }
      const content = atob(b.content_base64)
      if (!content.includes('<logger')) return this.err(422, 'definition_root', 'RomRaiderのロガー定義（<logger>）ではありません')
      if (current?.content === content) return { status: 200, body: { status: 'already_registered', ...this.definitionView(current) } }
      this.seq += 1
      const d = {
        definition_id: this.uuid(), sha256: String(this.seq).padStart(64, 'a'), size_bytes: content.length,
        file_label: b.file_label, definition_version: '370', registered_at: this.iso(), content,
      }
      this.definitions.set(v.vehicle_id, d)
      return { status: 201, body: { status: 'registered', ...this.definitionView(d) } }
    }
    if ((m = path.match(/^vehicles\/([0-9a-f-]{36})\/logger-definition\/remove$/)) && method === 'POST') {
      const current = this.definitions.get(m[1])
      if (!current) return this.err(404, 'not_found', '登録された定義がありません')
      if ((body as { confirm_sha256: string }).confirm_sha256 !== current.sha256) return this.err(409, 'conflict', '定義が更新されています')
      this.definitions.delete(m[1])
      return { status: 200, body: { status: 'removed', definition_id: current.definition_id, sha256: current.sha256 } }
    }
    return this.err(404, 'not_found', 'no such endpoint')
  }
}
