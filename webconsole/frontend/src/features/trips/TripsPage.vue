<script setup lang="ts">
// 走行履歴: tracks of one local day (?date=YYYY-MM-DD) or one run (?run=ID).
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { REAL, api, type Trip, type TripsResponse } from '@/shared/api'
import { currentVehicle, store } from '@/shared/store'
import { fmtDateTime, fmtDuration, fmtNum, fmtTime, localDate, monthOf } from '@/shared/time'
import { icons } from '@/shared/icons'
import { addDays, isDate } from '@/shared/datetime'
import { kmh, nearestByTime, tripColor } from '@/features/trips/track'
import StateBlock from '@/shared/components/StateBlock.vue'
import TripMap from '@/features/trips/TripMap.vue'
import SpeedChart from '@/features/trips/SpeedChart.vue'

const route = useRoute()
const router = useRouter()
const vid = store.vehicleId
const runId = computed(() => (typeof route.query.run === 'string' && route.query.run ? route.query.run : undefined))
const date = computed(() => (isDate(route.query.date) ? route.query.date : undefined))
const today = () => localDate(Date.now(), store.displayTz)
const setDate = (d: string | null | undefined) => { if (isDate(d)) void router.replace({ query: { date: d } }) }

const resp = ref<TripsResponse | null>(null)
const loading = ref(true)
const error = ref<string | null>(null)
let seq = 0

/** Default day: the latest local date of this month that has GNSS (for the shown data class), else today. */
async function defaultDate(): Promise<string> {
  const t = today()
  try {
    const days = (await api.calendar(vid!, monthOf(t))).days.filter((d) => d.has_gnss && d.date <= t)
    const own = days.filter((d) => d.real_observations > 0)
    return own.map((d) => d.date).sort().pop() ?? t
  } catch { return t }
}

async function load() {
  const my = ++seq
  if (!vid) { loading.value = false; resp.value = null; return }
  loading.value = true; error.value = null
  try {
    if (!runId.value && !date.value) { setDate(await defaultDate()); return } // reloads through the query watcher
    const r = await api.trips(vid, runId.value ? { run_id: runId.value, data: REAL } : { date: date.value, data: REAL })
    if (my === seq) { resp.value = r; loading.value = false }
  } catch (e) {
    if (my === seq) { error.value = (e as Error).message; resp.value = null; loading.value = false }
  }
}
watch(() => [runId.value, date.value], load, { immediate: true })
/** Also reloads when today is already shown: recordings may have arrived since. */
function showToday() {
  if (!runId.value && date.value === today()) void load()
  else setDate(today())
}

const trips = computed<Trip[]>(() => (resp.value?.trips ?? []).filter((t) => t.data_class !== 'synthetic_only').sort((a, b) => a.first_captured_at.localeCompare(b.first_captured_at)))
const hasTrack = computed(() => trips.value.some((t) => t.track?.segments.length))
/** Date shown in the picker: the query date, or the local start date of the run being shown. */
const shownDate = computed(() => date.value ?? trips.value[0]?.local_start_date ?? '')
const shift = (n: number) => setDate(addDays(shownDate.value || today(), n))
const km = (m: number) => fmtNum(m / 1000, 2)

// ---- time cursor: speed chart → map ------------------------------------------------------
const hoverT = ref<number | null>(null)
const cursor = computed(() => {
  if (hoverT.value === null) return null
  const hit = nearestByTime(trips.value, hoverT.value)
  return hit ? { lat: hit.point[0], lon: hit.point[1], color: tripColor(hit.trip), t: hit.point[2], speed: hit.point[3] } : null
})

// ---- map tiles (opt-in) ------------------------------------------------------------------
const confirmTiles = ref(false)
function toggleTiles(v: boolean | null) {
  if (v) confirmTiles.value = true // consent is stored only after the dialog is accepted
  else store.tilesConsent = false
}
function acceptTiles() { store.tilesConsent = true; confirmTiles.value = false }
const tileOrigin = computed(() => store.status?.map_tiles.provider_origin ?? 'https://tile.openstreetmap.org')
</script>

<template>
  <div class="d-flex flex-column ga-3">
    <v-card>
      <v-card-text class="d-flex flex-wrap align-center ga-2">
        <v-btn icon size="small" :aria-label="tx('trips.previousDay')" data-test="trip-prev" @click="shift(-1)"><v-icon :icon="icons.prev" /></v-btn>
        <v-text-field :model-value="shownDate" type="date" :label="tx('trips.date')" density="compact" variant="outlined" hide-details
                      style="max-width: 200px" data-test="trip-date" @update:model-value="setDate" />
        <v-btn icon size="small" :aria-label="tx('trips.nextDay')" data-test="trip-next" @click="shift(1)"><v-icon :icon="icons.next" /></v-btn>
        <v-btn size="small" data-test="trip-today" @click="showToday">{{ tx('trips.today') }}</v-btn>
        <v-chip v-if="runId" size="small" color="info" variant="tonal" label closable @click:close="setDate(shownDate || today())">
          {{ tx('trips.showingOneRecording') }}
        </v-chip>
        <v-spacer />
        <v-switch :model-value="store.tilesConsent" :label="tx('common.backgroundMap')" density="compact" hide-details color="primary" class="flex-grow-0 ml-2"
                  data-test="tiles-toggle" @update:model-value="toggleTiles" />
      </v-card-text>
    </v-card>

    <StateBlock :loading="loading" :error="error" :empty="!trips.length" :empty-text="tx('trips.vehicleHasNoRecordingsOnThisDay', { vehicle: currentVehicle()?.display_name ?? '' })">
      <v-card>
        <v-card-text>
          <template v-if="hasTrack">
            <TripMap :trips="trips" :tiles="store.tilesConsent" :tz="store.displayTz" :cursor="cursor" />
            <div class="text-caption text-medium-emphasis mt-1">
              {{ tx('trips.greenIsTheStartAnd') }}
              <span v-if="resp?.rules">{{ tx('trips.linesBreakWhereDataStops', { seconds: resp.rules.break_seconds, meters: resp.rules.max_accuracy_m }) }}</span>
            </div>
            <div class="d-flex flex-wrap align-center ga-2 mt-3">
              <span class="text-subtitle-2">{{ tx('trips.speedGnss') }}</span>
              <span class="text-caption text-medium-emphasis" data-test="trip-cursor">
                <template v-if="cursor">{{ tx('trips.yellowPointOnTheMap', { time: fmtTime(cursor.t, store.displayTz), speed: cursor.speed === null ? tx('trips.noSpeed') : fmtNum(kmh(cursor.speed), 1) + ' km/h' }) }}</template>
                <template v-else>{{ tx('trips.pointAtTheChartTo') }}</template>
              </span>
            </div>
            <SpeedChart :trips="trips" :tz="store.displayTz" @hover="(t) => (hoverT = t)" />
          </template>
          <v-alert v-else type="info" variant="tonal" data-test="trip-no-gnss">
            {{ resp && !resp.show_position ? tx('trips.positionNotShared') : tx('trips.noPositionData') }}
          </v-alert>
        </v-card-text>
      </v-card>

      <div class="d-flex flex-column ga-2 mt-3" data-test="trip-list">
        <v-card v-for="(t, i) in trips" :key="t.run_id" data-test="trip-item">
          <v-card-text>
            <div class="d-flex flex-wrap align-center ga-2 mb-2">
              <span class="swatch" :style="{ background: t.track ? tripColor(i) : 'transparent' }" />
              <span class="text-subtitle-2">
                {{ fmtDateTime(t.first_captured_at, store.displayTz, false) }} – {{ fmtDateTime(t.last_captured_at, store.displayTz, false).slice(t.spans_midnight ? 5 : 11) }}
              </span>
              <span class="text-body-2 text-medium-emphasis">{{ fmtDuration(t.duration_s) }}</span>
              <v-chip v-if="t.spans_midnight" size="x-small" color="info" variant="tonal" label data-test="trip-midnight">{{ tx('common.crossesMidnight') }}</v-chip>
              <v-spacer />
              <v-btn v-if="!runId && (trips.length > 1 || t.spans_midnight)" size="small" variant="text" :to="{ path: '/trips', query: { run: t.run_id } }" data-test="trip-only">{{ t.spans_midnight ? tx('trips.showWholeRecording') : tx('trips.showOnlyThisRecording') }}</v-btn>
              <v-btn size="small" color="primary" :to="{ path: '/analysis', query: { run: t.run_id } }" :prepend-icon="icons.analysis" data-test="trip-analysis">{{ tx('common.analysis') }}</v-btn>
              <v-btn size="small" :to="{ path: '/export', query: { run: t.run_id } }" :prepend-icon="icons.export" data-test="trip-export">CSV</v-btn>
            </div>
            <div v-if="t.track" class="stat-grid">
              <div><div class="text-caption text-medium-emphasis">{{ tx('trips.estimatedDistance') }}</div>
                <div class="text-subtitle-1" data-test="trip-distance">{{ km(t.track.distance_m) }} km</div></div>
              <div><div class="text-caption text-medium-emphasis">{{ tx('trips.topSpeed') }}</div>
                <div class="text-subtitle-1">{{ t.track.speed_mps ? fmtNum(kmh(t.track.speed_mps.max), 1) + ' km/h' : '—' }}</div></div>
              <div><div class="text-caption text-medium-emphasis">{{ tx('trips.averageSpeed') }}</div>
                <div class="text-subtitle-1">{{ t.track.speed_mps ? fmtNum(kmh(t.track.speed_mps.mean), 1) + ' km/h' : '—' }}</div></div>
              <div><div class="text-caption text-medium-emphasis">{{ tx('trips.tracks') }}</div>
                <div class="text-subtitle-1">{{ t.track.segment_count }}<span class="text-caption text-medium-emphasis">{{ tx('trips.inTotal', { duration: fmtDuration(t.track.covered_s) }) }}</span></div></div>
              <div><div class="text-caption text-medium-emphasis">{{ tx('trips.positionPointsUsedLeftOut') }}</div>
                <div class="text-subtitle-1">{{ tx('trips.joinUsedExcluded', { used: fmtNum(t.track.fixes_used, 0), excluded: fmtNum(t.track.fixes_dropped, 0) }) }}</div></div>
            </div>
            <div v-else class="text-body-2 text-medium-emphasis" data-test="trip-no-position">{{ tx('trips.noPosition') }}</div>
            <div v-if="t.spans_midnight && date" class="text-caption text-medium-emphasis mt-1">
              {{ tx('trips.thisRecordingCrossesMidnightThe', { date }) }}
            </div>
          </v-card-text>
        </v-card>
      </div>
    </StateBlock>

    <v-dialog v-model="confirmTiles" max-width="480">
      <v-card data-test="tiles-dialog">
        <v-card-title class="text-subtitle-1">{{ tx('trips.turnOnTheBackgroundMap') }}</v-card-title>
        <v-card-text class="text-body-2">
          {{ tx('trips.mapImagesAreLoadedFrom', { origin: tileOrigin }) }}
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" data-test="tiles-cancel" @click="confirmTiles = false">{{ tx('common.cancel') }}</v-btn>
          <v-btn color="primary" variant="flat" data-test="tiles-accept" @click="acceptTiles">{{ tx('trips.turnOn') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.swatch { display: inline-block; width: 14px; height: 4px; border-radius: 2px; }
.stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px 16px; }
</style>
