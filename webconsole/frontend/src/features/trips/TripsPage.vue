<script setup lang="ts">
// 走行履歴: tracks of one local day (?date=YYYY-MM-DD) or one run (?run=ID).
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, type Trip, type TripsResponse } from '@/shared/api'
import { store } from '@/shared/store'
import { fmtDateTime, fmtDuration, fmtNum, fmtTime, localDate, monthOf } from '@/shared/time'
import { icons } from '@/shared/icons'
import { addDays, isDate } from '@/shared/datetime'
import { kmh, nearestByTime, tripColor } from '@/features/trips/track'
import StateBlock from '@/shared/components/StateBlock.vue'
import DataClassChip from '@/shared/components/DataClassChip.vue'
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
    const own = days.filter((d) => (store.dataClass === 'real' ? d.real_observations : d.synthetic_observations) > 0)
    return (own.length ? own : days).map((d) => d.date).sort().pop() ?? t
  } catch { return t }
}

async function load() {
  const my = ++seq
  if (!vid) { loading.value = false; resp.value = null; return }
  loading.value = true; error.value = null
  try {
    if (!runId.value && !date.value) { setDate(await defaultDate()); return } // reloads through the query watcher
    const r = await api.trips(vid, runId.value ? { run_id: runId.value, data: store.dataClass } : { date: date.value, data: store.dataClass })
    if (my === seq) { resp.value = r; loading.value = false }
  } catch (e) {
    if (my === seq) { error.value = (e as Error).message; resp.value = null; loading.value = false }
  }
}
watch(() => [runId.value, date.value, store.dataClass], load, { immediate: true })

const trips = computed<Trip[]>(() => [...(resp.value?.trips ?? [])].sort((a, b) => a.first_captured_at.localeCompare(b.first_captured_at)))
const hasTrack = computed(() => trips.value.some((t) => t.track))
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
        <v-btn icon size="small" aria-label="前日" data-test="trip-prev" @click="shift(-1)"><v-icon :icon="icons.prev" /></v-btn>
        <v-text-field :model-value="shownDate" type="date" :label="`日付（${store.displayTz}）`" density="compact" variant="outlined" hide-details
                      style="max-width: 200px" data-test="trip-date" @update:model-value="setDate" />
        <v-btn icon size="small" aria-label="翌日" data-test="trip-next" @click="shift(1)"><v-icon :icon="icons.next" /></v-btn>
        <v-btn size="small" @click="setDate(today())">今日</v-btn>
        <v-chip v-if="runId" size="small" color="info" variant="tonal" label closable @click:close="setDate(shownDate || today())">
          run 1件のみ表示中
        </v-chip>
        <v-spacer />
        <DataClassChip :value="resp?.data ?? store.dataClass" />
        <v-switch :model-value="store.tilesConsent" label="背景地図（外部タイル）" density="compact" hide-details color="primary" class="flex-grow-0"
                  data-test="tiles-toggle" @update:model-value="toggleTiles" />
      </v-card-text>
    </v-card>

    <StateBlock :loading="loading" :error="error" :empty="!trips.length"
                :empty-text="`この日に${store.dataClass === 'real' ? '実測' : '合成'}データの run はありません`">
      <v-card>
        <v-card-text>
          <template v-if="hasTrack">
            <TripMap :trips="trips" :tiles="store.tilesConsent" :tz="store.displayTz" :cursor="cursor" />
            <div class="text-caption text-medium-emphasis mt-1">
              線は連続した有効GNSS区間ごとに分けて描きます（区間や run の間は結びません）。緑＝開始、赤＝終了。線をクリックするとその点の時刻と速度を表示します。
              <span v-if="resp?.rules">区切り条件: {{ resp.rules.break_seconds }} 秒超の途切れ／水平精度 {{ resp.rules.max_accuracy_m }} m 超は除外。</span>
            </div>
            <div class="d-flex flex-wrap align-center ga-2 mt-3">
              <span class="text-subtitle-2">GNSS速度</span>
              <span class="text-caption text-medium-emphasis" data-test="trip-cursor">
                <template v-if="cursor">{{ fmtTime(cursor.t, store.displayTz) }}・{{ cursor.speed === null ? '速度未取得' : fmtNum(kmh(cursor.speed), 1) + ' km/h' }}（地図上の黄色の点）</template>
                <template v-else>グラフにカーソルを合わせると、地図上にその時刻の位置を表示します。</template>
              </span>
            </div>
            <SpeedChart :trips="trips" :tz="store.displayTz" @hover="(t) => (hoverT = t)" />
          </template>
          <v-alert v-else type="info" variant="tonal" data-test="trip-no-gnss">
            この日の run には位置情報がありません（グラフ解析は可能です）。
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
              <v-chip v-if="t.spans_midnight" size="x-small" color="info" variant="tonal" label data-test="trip-midnight">日付またぎ</v-chip>
              <DataClassChip :value="t.data_class" size="x-small" />
              <v-spacer />
              <v-btn size="small" :to="{ path: '/analysis', query: { run: t.run_id } }" :prepend-icon="icons.analysis" data-test="trip-analysis">解析</v-btn>
              <v-btn size="small" :to="{ path: '/export', query: { run: t.run_id } }" :prepend-icon="icons.export" data-test="trip-export">CSV</v-btn>
            </div>
            <div v-if="t.track" class="stat-grid">
              <div><div class="text-caption text-medium-emphasis">推定距離（連続した有効GNSS区間のみ）</div>
                <div class="text-body-1" data-test="trip-distance">{{ km(t.track.distance_m) }} km</div></div>
              <div><div class="text-caption text-medium-emphasis">最高速度（GNSS）</div>
                <div class="text-body-1">{{ t.track.speed_mps ? fmtNum(kmh(t.track.speed_mps.max), 1) + ' km/h' : '—' }}</div></div>
              <div><div class="text-caption text-medium-emphasis">平均速度（GNSS）</div>
                <div class="text-body-1">{{ t.track.speed_mps ? fmtNum(kmh(t.track.speed_mps.mean), 1) + ' km/h' : '—' }}</div></div>
              <div><div class="text-caption text-medium-emphasis">GNSS区間数</div>
                <div class="text-body-1">{{ t.track.segment_count }}<span class="text-caption text-medium-emphasis">（計 {{ fmtDuration(t.track.covered_s) }}）</span></div></div>
              <div><div class="text-caption text-medium-emphasis">GNSS点（使用／除外）</div>
                <div class="text-body-1">{{ fmtNum(t.track.fixes_used, 0) }} ／ {{ fmtNum(t.track.fixes_dropped, 0) }}</div></div>
            </div>
            <div v-else class="text-body-2 text-medium-emphasis" data-test="trip-no-position">位置情報なし（グラフ解析は可能）</div>
            <div v-if="t.spans_midnight && date" class="text-caption text-medium-emphasis mt-1">
              日付をまたぐ run です。地図と距離はこの日（{{ date }}）の分のみです。
            </div>
          </v-card-text>
        </v-card>
      </div>
    </StateBlock>

    <v-dialog v-model="confirmTiles" max-width="480">
      <v-card data-test="tiles-dialog">
        <v-card-title class="text-subtitle-1">背景地図を有効にしますか？</v-card-title>
        <v-card-text class="text-body-2">
          有効にすると、地図タイルを外部の提供元（{{ tileOrigin }}）から取得します。
          その際、表示している地域（タイルの位置とズーム）とこのブラウザのIPアドレスなどが提供元へ送信されます。
          走行データそのものは送信しません。この設定はこのブラウザに保存され、いつでも無効に戻せます。
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" data-test="tiles-cancel" @click="confirmTiles = false">キャンセル</v-btn>
          <v-btn color="primary" variant="flat" data-test="tiles-accept" @click="acceptTiles">有効にする</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.swatch { display: inline-block; width: 14px; height: 4px; border-radius: 2px; }
.stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px 16px; }
</style>
