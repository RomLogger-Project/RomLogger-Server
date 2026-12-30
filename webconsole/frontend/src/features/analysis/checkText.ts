// Wording of the drive checks. The server decides; this file only says it in words.
import { tx, type MessageKey } from '@/shared/i18n'
import { fmtNum, fmtTime } from '@/shared/time'
import type { CheckKey, Finding, Limit } from './analysisApi'
import { fmtSeconds } from './quality'

interface Words { name: MessageKey; outside: MessageKey; meaning: MessageKey; next: MessageKey }
const WORDS: Record<CheckKey, Words> = {
  iam: { name: 'analysis.checkIam', outside: 'analysis.iamLow', meaning: 'analysis.meanIam', next: 'analysis.nextIam' },
  knock: { name: 'analysis.checkKnock', outside: 'analysis.knockOutside', meaning: 'analysis.meanKnock', next: 'analysis.nextKnock' },
  fine_knock: { name: 'analysis.checkFineKnock', outside: 'analysis.fineKnockOutside', meaning: 'analysis.meanFineKnock', next: 'analysis.nextKnock' },
  af_correction: { name: 'analysis.checkAfCorrection', outside: 'analysis.afCorrectionOutside', meaning: 'analysis.meanAfCorrection', next: 'analysis.nextFuel' },
  af_learning: { name: 'analysis.checkAfLearning', outside: 'analysis.afLearningOutside', meaning: 'analysis.meanAfLearning', next: 'analysis.nextFuel' },
  coolant: { name: 'analysis.checkCoolant', outside: 'analysis.coolantOutside', meaning: 'analysis.meanCoolant', next: 'analysis.nextCoolant' },
  boost_error: { name: 'analysis.checkBoostError', outside: 'analysis.boostErrorOutside', meaning: 'analysis.meanBoostError', next: 'analysis.nextBoost' },
}
export const checkName = (k: CheckKey): string => tx(WORDS[k].name)
const CONDITION: Record<string, MessageKey> = {
  rpm: 'analysis.engineSpeed', throttle: 'analysis.throttleOpening', pedal: 'analysis.condPedal', boost: 'analysis.condBoost', battery: 'analysis.condBattery',
  intake_temp: 'analysis.intakeAirTemperature', speed: 'analysis.vehicleSpeedEcu',
}
/** Name of a check or of a driving condition; undefined for anything else. */
export const roleName = (role: string): string | undefined => {
  const key = WORDS[role as CheckKey]?.name ?? CONDITION[role]
  return key && tx(key)
}

/** Units as people write them; "multiplier" (IAM) is a plain number. */
export function unitText(unit: string | null): string {
  const u = unit ?? ''
  return ({ multiplier: '', deg: '°', degrees: '°', c: '℃', f: '°F' } as Record<string, string>)[u.toLowerCase()] ?? u
}
/** Three significant places are enough to compare with a range. */
const num = (v: number | null) => fmtNum(v, v !== null && Math.abs(v) >= 10 ? 1 : 2)
const tidy = (s: string) => s.replace(/\s+/g, ' ').replace(/ (°|℃)/g, '$1').trim()
export const valueText = (v: number, unit: string | null): string => tidy(`${num(v)} ${unitText(unit)}`)

export function limitText(l: Limit, unit: string | null): string {
  const v = { min: num(l.min), max: num(l.max), unit: unitText(unit) }
  return tidy(tx(l.max === null ? 'analysis.limitMin' : l.min === null ? 'analysis.limitMax' : 'analysis.limitBoth', v))
}
export const rangeText = (min: number, max: number, unit: string | null): string =>
  min === max ? valueText(min, unit) : tidy(tx('analysis.rangeSeen', { min: num(min), max: num(max), unit: unitText(unit) }))

export const WHY: Record<string, string> = {
  not_measured: tx('analysis.whyNotMeasured'), unknown_unit: tx('analysis.whyUnknownUnit'), unusable_readings: tx('analysis.whyUnusable'),
  no_throttle: tx('analysis.whyNoThrottle'), no_full_throttle: tx('analysis.whyNoFullThrottle'), too_short: tx('analysis.whyTooShort'),
}

export interface FindingText { title: string; big: string; when: string; facts: string[]; meaning: string; next: string }
export function findingText(f: Finding, tz: string): FindingText {
  const w = WORDS[f.check]
  const time = (t: string) => fmtTime(t, tz)
  const facts = [limitText(f.limit, f.unit)]
  for (const r of f.related) {
    const seconds = Math.ceil((Date.parse(f.fall?.at ?? f.from) - Date.parse(r.from)) / 1000)
    facts.push(tidy(tx('analysis.relatedKnock', { seconds, name: checkName(r.check), count: r.count, worst: num(r.worst), unit: unitText(r.unit) })))
  }
  if (f.episode_count) facts.push(tx('analysis.timesLongest', { count: f.episode_count, duration: fmtSeconds(f.longest_seconds ?? 0) }))
  if (f.last !== undefined) facts.push(tx(f.recovered ? 'analysis.recoveredValue' : 'analysis.lastValue', { value: valueText(f.last, f.unit) }))
  return {
    title: tx(f.kind === 'fell' ? (f.related.length ? 'analysis.iamFellAfterKnock' : 'analysis.iamFell') : w.outside),
    big: f.fall ? `${fmtNum(f.fall.before, 2)} → ${fmtNum(f.fall.after, 2)}` : valueText(f.worst, f.unit),
    when: f.fall ? tx('analysis.fellAt', { time: time(f.fall.at) }) : tx('analysis.atTime', { from: time(f.from), to: time(f.to) }),
    facts, meaning: tx(w.meaning), next: tx(w.next),
  }
}

/** Position (percent) of the usual range and of the values seen, for the bar of a check. */
export function barOf(limit: Limit, min: number, max: number): { usual: [number, number]; seen: [number, number] } {
  const known = [limit.min, limit.max, min, max].filter((v): v is number => v !== null)
  let lo = Math.min(...known), hi = Math.max(...known)
  const pad = (hi - lo || Math.abs(hi) || 1) * 0.15
  lo -= pad; hi += pad
  const at = (v: number) => ((v - lo) / (hi - lo)) * 100
  return { usual: [limit.min === null ? 0 : at(limit.min), limit.max === null ? 100 : at(limit.max)], seen: [at(min), at(max)] }
}
