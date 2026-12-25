// Display helpers. Stored times are UTC ISO strings; everything shown uses the display TZ.
import { LANGUAGES, language, tx } from '@/shared/i18n'

const fmtCache = new Map<string, Intl.DateTimeFormat>()
function fmt(tz: string, opts: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const k = tz + JSON.stringify(opts)
  let f = fmtCache.get(k)
  if (!f) { f = new Intl.DateTimeFormat(LANGUAGES[language()].date, { timeZone: tz, hourCycle: 'h23', ...opts }); fmtCache.set(k, f) }
  return f
}

export function fmtDateTime(t: string | number | null | undefined, tz: string, withSeconds = true): string {
  if (t === null || t === undefined) return '—'
  const d = new Date(t)
  if (Number.isNaN(d.getTime())) return '—'
  return fmt(tz, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', ...(withSeconds ? { second: '2-digit' } : {}) }).format(d)
}

export function fmtTime(t: string | number | null | undefined, tz: string, ms = false): string {
  if (t === null || t === undefined) return '—'
  const d = new Date(t)
  const base = fmt(tz, { hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(d)
  return ms ? `${base}.${String(d.getUTCMilliseconds()).padStart(3, '0')}` : base
}

/** "start – end": the end shows only the time when both are on the same local day. */
export function fmtRange(from: string | number | null | undefined, to: string | number | null | undefined, tz: string): string {
  if (from === null || from === undefined || to === null || to === undefined) return `${fmtDateTime(from, tz)} – ${fmtDateTime(to, tz)}`
  return `${fmtDateTime(from, tz)} – ${localDate(from, tz) === localDate(to, tz) ? fmtTime(to, tz) : fmtDateTime(to, tz)}`
}

/** Local calendar date (YYYY-MM-DD) of an instant in tz. */
export function localDate(t: string | number | Date, tz: string): string {
  const parts = fmt(tz, { year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(t))
  const g = (type: string) => parts.find((p) => p.type === type)?.value ?? ''
  return `${g('year')}-${g('month')}-${g('day')}`
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '—'
  const s = Math.round(seconds)
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60
  if (h) return tx('common.hMin', { h, m: String(m).padStart(2, '0') })
  if (m) return tx('common.minS', { m, s: String(r).padStart(2, '0') })
  return tx('common.s', { s: r })
}

/** Age in a human form, e.g. "3日前". Used for freshness, never as an "online" claim. */
export function fmtAge(t: string | null | undefined, now: number = Date.now()): string {
  if (!t) return '—'
  const sec = Math.max(0, (now - new Date(t).getTime()) / 1000)
  if (sec < 90) return tx('common.sAgo', { n: Math.round(sec) })
  if (sec < 5400) return tx('common.minAgo', { n: Math.round(sec / 60) })
  if (sec < 129600) return tx('common.hAgo', { n: Math.round(sec / 3600) })
  return tx('common.daysAgo', { n: Math.round(sec / 86400) })
}

export function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  return v.toLocaleString(LANGUAGES[language()].number, { maximumFractionDigits: digits })
}

export function monthOf(dateStr: string): string { return dateStr.slice(0, 7) }

export function shiftMonth(month: string, delta: number): string {
  const [y, m] = month.split('-').map(Number)
  const d = new Date(Date.UTC(y, m - 1 + delta, 1))
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`
}

/** All dates of a month as a Monday-first grid (null = padding). */
export function monthGrid(month: string): (string | null)[] {
  const [y, m] = month.split('-').map(Number)
  const first = new Date(Date.UTC(y, m - 1, 1))
  const days = new Date(Date.UTC(y, m, 0)).getUTCDate()
  const lead = (first.getUTCDay() + 6) % 7
  const cells: (string | null)[] = Array(lead).fill(null)
  for (let d = 1; d <= days; d++) cells.push(`${month}-${String(d).padStart(2, '0')}`)
  while (cells.length % 7) cells.push(null)
  return cells
}
