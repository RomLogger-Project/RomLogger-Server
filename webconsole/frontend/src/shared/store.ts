// Small global state (no Pinia needed). Persisted keys hold UI choices only — never data.
import { reactive, watch } from 'vue'
import { api, type DataClass, type Status, type Vehicle } from '@/shared/api'

const KEY = 'romlogger-web:ui:v1'

interface Persisted { vehicleId: string | null; dataClass: DataClass; tilesConsent: boolean; theme: 'light' | 'dark' | 'system'; layout: string }

function loadPersisted(): Persisted {
  const d: Persisted = { vehicleId: null, dataClass: 'real', tilesConsent: false, theme: 'system', layout: 'stack' }
  try { return { ...d, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') } } catch { return d }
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

watch(() => ({ vehicleId: store.vehicleId, dataClass: store.dataClass, tilesConsent: store.tilesConsent, theme: store.theme, layout: store.layout }),
  (v) => { try { localStorage.setItem(KEY, JSON.stringify(v)) } catch { /* private mode */ } }, { deep: true })

export async function bootstrap(): Promise<void> {
  try {
    store.status = await api.status()
    store.displayTz = store.status.display_tz
  } catch (e) {
    store.statusError = (e as Error).message
  }
  try {
    store.vehicles = (await api.vehicles()).items
    if (!store.vehicles.some((v) => v.vehicle_id === store.vehicleId)) store.vehicleId = store.vehicles[0]?.vehicle_id ?? null
  } catch (e) {
    store.vehiclesError = (e as Error).message
  }
  store.loaded = true
}

export function currentVehicle(): Vehicle | undefined {
  return store.vehicles.find((v) => v.vehicle_id === store.vehicleId)
}
