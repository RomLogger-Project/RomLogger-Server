// Conversions between "wall clock in the display TZ" (datetime-local inputs) and UTC instants.

const cache = new Map<string, Intl.DateTimeFormat>()
function parts(ms: number, tz: string): Record<string, number> {
  let f = cache.get(tz)
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', { timeZone: tz, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' })
    cache.set(tz, f)
  }
  const out: Record<string, number> = {}
  for (const p of f.formatToParts(new Date(ms))) if (p.type !== 'literal') out[p.type] = Number(p.value)
  return out
}

/** Offset (local − UTC) in ms of tz at the given instant. */
export function tzOffsetMs(utcMs: number, tz: string): number {
  const p = parts(utcMs, tz)
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - Math.floor(utcMs / 1000) * 1000
}

const pad = (n: number) => String(n).padStart(2, '0')

/** UTC instant → "YYYY-MM-DDTHH:mm:ss" wall clock in tz (value of a datetime-local input). */
export function utcToLocalInput(t: string | number, tz: string): string {
  const ms = new Date(t).getTime()
  if (Number.isNaN(ms)) return ''
  const p = parts(ms, tz)
  return `${p.year}-${pad(p.month)}-${pad(p.day)}T${pad(p.hour)}:${pad(p.minute)}:${pad(p.second)}`
}

/** "YYYY-MM-DDTHH:mm[:ss]" wall clock in tz → UTC ISO string, or null when unparsable. */
export function localInputToUtcIso(local: string, tz: string): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(local)
  if (!m) return null
  const wall = Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] ?? 0))
  // Two passes settle the offset around DST changes.
  let utc = wall - tzOffsetMs(wall, tz)
  utc = wall - tzOffsetMs(utc, tz)
  return new Date(utc).toISOString().replace('.000Z', 'Z')
}

/** Calendar arithmetic on YYYY-MM-DD (no time zone involved). */
export function addDays(date: string, n: number): string {
  const [y, m, d] = date.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10)
}

export function isDate(s: unknown): s is string {
  return typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s))
}
