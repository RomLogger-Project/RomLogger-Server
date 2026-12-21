// Comparison targets as URL tokens: run:<uuid> | day:YYYY-MM-DD | range:<ISO>/<ISO>.
// The same tokens are sent to the API, so a shared URL reproduces the comparison.
export const MAX_TARGETS = 4
export type TargetKind = 'run' | 'day' | 'range'
export interface TargetToken { kind: TargetKind; value: string; token: string }

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const DATE = /^\d{4}-\d{2}-\d{2}$/

export function parseToken(raw: string): TargetToken | null {
  const m = /^(run|day|range):(.+)$/.exec(raw.trim())
  if (!m) return null
  const kind = m[1] as TargetKind, value = m[2]
  if (kind === 'run' && !UUID.test(value)) return null
  if (kind === 'day' && !DATE.test(value)) return null
  if (kind === 'range') {
    const [a, b, ...rest] = value.split('/')
    if (rest.length || !a || !b || Number.isNaN(Date.parse(a)) || Number.isNaN(Date.parse(b)) || Date.parse(b) <= Date.parse(a)) return null
  }
  return { kind, value, token: `${kind}:${value}` }
}

/** Valid, de-duplicated tokens from a comma-separated query value (at most MAX_TARGETS). */
export function parseTargets(raw: unknown): TargetToken[] {
  if (typeof raw !== 'string') return []
  const seen = new Set<string>(), out: TargetToken[] = []
  for (const part of raw.split(',')) {
    const t = parseToken(part)
    if (t && !seen.has(t.token) && out.length < MAX_TARGETS) { seen.add(t.token); out.push(t) }
  }
  return out
}

export const joinTargets = (ts: TargetToken[]) => ts.map((t) => t.token).join(',')
export const runToken = (id: string) => `run:${id}`
export const dayToken = (d: string) => `day:${d}`

/** Colors per target position (distinct from the per-parameter palette of the time series). */
export const TARGET_COLORS = ['#1f6feb', '#e36209', '#1a7f37', '#8250df']
