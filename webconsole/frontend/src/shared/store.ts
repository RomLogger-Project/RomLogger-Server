// Small global state (no Pinia needed). Persisted keys hold UI choices only — never data.
import { reactive, watch } from 'vue'
import { api, type DataClass, type RunItem, type Status, type Vehicle } from '@/shared/api'

const KEY = 'romlogger-web:ui:v1'

/** testData: show test (synthetic) data. Off for normal use; every screen then shows real data only. */
interface Persisted { vehicleId: string | null; testData: boolean; dataClass: DataClass; tilesConsent: boolean; theme: 'light' | 'dark' | 'system'; layout: string }

function loadPersisted(): Persisted {
  const d: Persisted = { vehicleId: null, testData: false, dataClass: 'real', tilesConsent: false, theme: 'system', layout: 'stack' }
  try {
    const p: Persisted = { ...d, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') }
    return p.testData ? p : { ...p, dataClass: 'real' }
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

watch(() => ({ vehicleId: store.vehicleId, testData: store.testData, dataClass: store.dataClass, tilesConsent: store.tilesConsent, theme: store.theme, layout: store.layout }),
  (v) => { try { localStorage.setItem(KEY, JSON.stringify(v)) } catch { /* private mode */ } }, { deep: true })

watch(() => store.testData, (on) => { if (!on) store.dataClass = 'real' }, { flush: 'sync' })

/** `data` filter for run lists: runs that hold only test data are left out in normal use. */
export const runListData = (): DataClass | 'all' => (store.testData ? 'all' : 'real')

/** Runs in the same time span, without test runs in normal use. */
export const overlapsOf = (r: RunItem): string[] => (store.testData ? r.overlaps_with : r.real_overlaps_with)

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
  store.loaded = true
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

export function currentVehicle(): Vehicle | undefined {
  return store.vehicles.find((v) => v.vehicle_id === store.vehicleId)
}
