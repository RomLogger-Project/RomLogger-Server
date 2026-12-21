// Helpers for GNSS tracks. Segments are never joined: a break stays a break.
import type { TrackPoint, Trip } from '@/shared/api'

export const TRIP_COLORS = ['#1f6feb', '#e36209', '#8250df', '#1a7f37', '#bf3989', '#0a7ea4']
export const tripColor = (i: number) => TRIP_COLORS[i % TRIP_COLORS.length]

export const kmh = (mps: number | null | undefined) => (mps === null || mps === undefined ? null : mps * 3.6)

/** Speed series [ms, km/h] with a null item between segments (line break). */
export function speedSeries(segments: TrackPoint[][]): ([number, number | null])[] {
  const out: [number, number | null][] = []
  segments.forEach((seg, i) => {
    if (i > 0 && seg.length && out.length) out.push([(out[out.length - 1][0] + seg[0][2]) / 2, null])
    for (const p of seg) out.push([p[2], kmh(p[3])])
  })
  return out
}

export interface TrackHit { trip: number; point: TrackPoint; dtMs: number }

/** Track point nearest in time to t across all trips; null when farther than maxDtMs. */
export function nearestByTime(trips: Pick<Trip, 'track'>[], t: number, maxDtMs = 10_000): TrackHit | null {
  let best: TrackHit | null = null
  trips.forEach((trip, ti) => {
    for (const seg of trip.track?.segments ?? []) {
      if (!seg.length || t < seg[0][2] - maxDtMs || t > seg[seg.length - 1][2] + maxDtMs) continue
      let lo = 0, hi = seg.length - 1
      while (lo < hi) { const mid = (lo + hi) >> 1; if (seg[mid][2] < t) lo = mid + 1; else hi = mid }
      for (const i of [lo - 1, lo]) {
        if (i < 0) continue
        const dt = Math.abs(seg[i][2] - t)
        if (dt <= maxDtMs && (!best || dt < best.dtMs)) best = { trip: ti, point: seg[i], dtMs: dt }
      }
    }
  })
  return best
}

/** Point of one segment nearest to a clicked position (plain degrees are enough at this scale). */
export function nearestByPosition(seg: TrackPoint[], lat: number, lon: number): TrackPoint | null {
  let best: TrackPoint | null = null, bd = Infinity
  const k = Math.cos((lat * Math.PI) / 180)
  for (const p of seg) {
    const d = (p[0] - lat) ** 2 + ((p[1] - lon) * k) ** 2
    if (d < bd) { bd = d; best = p }
  }
  return best
}
