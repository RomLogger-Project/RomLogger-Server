// User analysis presets saved in the browser (localStorage). A preset stores UI
// choices only — parameter IDs and an optional tolerance — never data. Like the
// built-in presets, it is resolved against the parameters that exist; anything
// absent is shown as 未取得 and never synthesised.
import { tx } from '@/shared/i18n'
export interface UserPreset {
  id: string; name: string; parameter_ids: string[]
  /** scatter axes and pairing tolerance, when saved from the distribution view */
  x?: string; y?: string; tolerance_ms?: number
  created_at: string
}

export const STORAGE_KEY = 'romlogger-web:analysis:presets:v1'
export const MAX_PRESETS = 30
export const MAX_NAME = 40
const PID = /^[A-Za-z0-9_.:-]{1,64}$/

function valid(p: unknown): p is UserPreset {
  if (!p || typeof p !== 'object') return false
  const o = p as Record<string, unknown>
  return typeof o.id === 'string' && typeof o.name === 'string' && o.name.length > 0 && o.name.length <= MAX_NAME &&
    Array.isArray(o.parameter_ids) && o.parameter_ids.length <= 16 && o.parameter_ids.every((x) => typeof x === 'string' && PID.test(x)) &&
    (o.x === undefined || (typeof o.x === 'string' && PID.test(o.x))) &&
    (o.y === undefined || (typeof o.y === 'string' && PID.test(o.y))) &&
    (o.tolerance_ms === undefined || (typeof o.tolerance_ms === 'number' && o.tolerance_ms >= 0 && o.tolerance_ms <= 5000)) &&
    typeof o.created_at === 'string'
}

export interface Storage { getItem(k: string): string | null; setItem(k: string, v: string): void }
const ls = (): Storage | null => { try { return globalThis.localStorage ?? null } catch { return null } }

/** Saved presets; broken or foreign entries are dropped, never repaired by guessing. */
export function loadPresets(st: Storage | null = ls()): UserPreset[] {
  try {
    const raw = JSON.parse(st?.getItem(STORAGE_KEY) ?? '[]')
    return Array.isArray(raw) ? raw.filter(valid).slice(0, MAX_PRESETS) : []
  } catch { return [] }
}

function save(list: UserPreset[], st: Storage | null): void {
  try { st?.setItem(STORAGE_KEY, JSON.stringify(list)) } catch { /* private mode / quota: UI keeps working */ }
}

export class PresetError extends Error {}

/** Add or replace (same name) a preset. Returns the new list. */
export function savePreset(input: Omit<UserPreset, 'id' | 'created_at'>, st: Storage | null = ls(), now = new Date()): UserPreset[] {
  const name = input.name.trim()
  if (!name) throw new PresetError(tx('analysis.enterAName'))
  if (name.length > MAX_NAME) throw new PresetError(tx('analysis.theNameCanBeUp', { max: MAX_NAME }))
  const ids = [...new Set(input.parameter_ids)]
  if (!ids.length && !input.x) throw new PresetError(tx('analysis.thereAreNoParametersTo'))
  const list = loadPresets(st).filter((p) => p.name !== name)
  if (list.length >= MAX_PRESETS) throw new PresetError(tx('analysis.upToCanBeSaved', { max: MAX_PRESETS }))
  const p: UserPreset = { ...input, name, parameter_ids: ids, id: `${now.getTime().toString(36)}-${Math.random().toString(36).slice(2, 8)}`, created_at: now.toISOString() }
  if (!valid(p)) throw new PresetError(tx('analysis.containsParametersThatCannotBe'))
  const next = [p, ...list]
  save(next, st)
  return next
}

export function deletePreset(id: string, st: Storage | null = ls()): UserPreset[] {
  const next = loadPresets(st).filter((p) => p.id !== id)
  save(next, st)
  return next
}

/** Split a preset's IDs into those present for the current target and those not. */
export function resolveUserPreset(p: UserPreset, available: Set<string>): { found: string[]; missing: string[] } {
  return { found: p.parameter_ids.filter((id) => available.has(id)), missing: p.parameter_ids.filter((id) => !available.has(id)) }
}
