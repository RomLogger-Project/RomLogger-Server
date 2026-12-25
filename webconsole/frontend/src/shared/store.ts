// Small global state (no Pinia needed). Persisted keys hold UI choices only — never data.
import { reactive, watch } from 'vue'
import { isOwner } from '@/shared/auth'
import { api, type Status, type Vehicle } from '@/shared/api'

const KEY = 'romlogger-web:ui:v1'

interface Persisted { vehicleId: string | null; tilesConsent: boolean; theme: 'light' | 'dark' | 'system'; layout: string }

function loadPersisted(): Persisted {
  const d: Persisted = { vehicleId: null, tilesConsent: false, theme: 'system', layout: 'stack' }
  try {
    // Named keys only: keys of older versions (e.g. the removed data switch) are dropped.
    const p = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    return Object.fromEntries(Object.entries(d).map(([k, v]) => [k, p[k] ?? v])) as unknown as Persisted
  } catch { return d }
}

export const store = reactive({
  ...loadPersisted(),
  displayTz: 'Asia/Tokyo',
  status: null as Status | null,
  statusError: null as string | null,
  vehicles: [] as Vehicle[],
  vehiclesError: null as string | null,
  loaded: false,
})

watch(() => ({ vehicleId: store.vehicleId, tilesConsent: store.tilesConsent, theme: store.theme, layout: store.layout }),
  (v) => { try { localStorage.setItem(KEY, JSON.stringify(v)) } catch { /* private mode */ } }, { deep: true })

let generation = 0

/**
 * Load server status and vehicles. Called only once a login session exists (App.vue);
 * nothing data-bearing is fetched before login. Results of a load that started before a
 * logout/re-login (resetData) are dropped.
 */
export async function bootstrap(): Promise<void> {
  const gen = ++generation
  store.loaded = false
  try {
    const st = await api.status()
    if (gen !== generation) return
    store.status = st
    store.displayTz = st.display_tz
    store.statusError = null
  } catch (e) {
    if (gen !== generation) return
    store.statusError = (e as Error).message
  }
  await loadVehicles(gen)
  if (gen === generation) store.loaded = true
}

/** Reload the vehicle selection (after a vehicle was removed or restored). */
export async function loadVehicles(gen = generation): Promise<void> {
  try {
    const items = (await api.vehicles()).items
    if (gen !== generation) return
    store.vehicles = items
    store.vehiclesError = null
    if (!store.vehicles.some((v) => v.vehicle_id === store.vehicleId)) store.vehicleId = store.vehicles[0]?.vehicle_id ?? null
  } catch (e) {
    if (gen !== generation) return
    store.vehiclesError = (e as Error).message
  }
}

/** Forget all server data (logout / expired session / user change). UI choices stay. */
export function resetData(): void {
  generation += 1
  store.status = null
  store.statusError = null
  store.vehicles = []
  store.vehiclesError = null
  store.loaded = false
}

/** Whether the user manages at least one vehicle, or the selected one. The server enforces it. */
export function canManage(which: 'any' | 'selected'): boolean {
  if (isOwner.value) return true
  const manages = (v: Vehicle | undefined) => v?.access.role === 'manager'
  return which === 'any' ? store.vehicles.some(manages) : manages(currentVehicle())
}

export function currentVehicle(): Vehicle | undefined {
  return store.vehicles.find((v) => v.vehicle_id === store.vehicleId)
}
