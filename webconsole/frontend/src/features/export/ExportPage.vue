<script setup lang="ts">
// CSV export form. The file is downloaded by the browser through a plain link (no fetch),
// so the same session cookie is used and large files stream straight to disk.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, type DataClass, type Parameter, type RunItem } from '@/shared/api'
import { store } from '@/shared/store'
import { fmtDateTime, fmtDuration, fmtNum, localDate } from '@/shared/time'
import { icons } from '@/shared/icons'
import { exportAdvice, fetchEstimate, type ExportEstimate, type ExportFormat, type ExportTarget } from './estimate'

const route = useRoute()
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const POSITION_IDS = ['gnss.latitude', 'gnss.longitude']

const qRun = String(route.query.run ?? '')
const dataClass = ref<DataClass>(store.dataClass)
// Everything unless the page was opened for a run or a day.
const target = ref<ExportTarget>(qRun ? 'run' : route.query.from ? 'range' : 'all')
const format = ref<ExportFormat>('long')
const romraider = computed(() => format.value === 'romraider')
const runId = ref(UUID_RE.test(qRun) ? qRun : '')
const today = localDate(Date.now(), store.displayTz)
const from = ref(String(route.query.from ?? today))
const to = ref(String(route.query.to ?? today))
const selected = ref<string[]>([])
const includePosition = ref(false)
const includeMarkers = ref(true)

const maxDays = computed(() => store.status?.limits.export_max_span_days ?? 31)
const maxRows = computed(() => store.status?.limits.export_max_rows)

// ---- run choices
const runs = ref<RunItem[]>([])
const runsError = ref<string | null>(null)
const CLASS_LABEL: Record<string, string> = { real_only: '実測', synthetic_only: '合成のみ', mixed: '実測+合成', no_observations: '観測なし' }
const runItems = computed(() => {
  const items = runs.value.map((r) => ({
    value: r.run_id,
    title: `${fmtDateTime(r.first_captured_at, store.displayTz, false)}（${fmtDuration(r.duration_s)}・${CLASS_LABEL[r.data_class]}）`,
  }))
  if (runId.value && !items.some((i) => i.value === runId.value)) items.unshift({ value: runId.value, title: runId.value })
  return items
})
const selectedRun = computed(() => runs.value.find((r) => r.run_id === runId.value))
const classMismatch = computed(() => {
  const r = selectedRun.value
  if (target.value !== 'run' || !r) return false
  return (dataClass.value === 'real' ? r.real_observations : r.synthetic_observations) === 0
})

// ---- parameter choices
const params = ref<Parameter[]>([])
const paramsLoading = ref(false)
const paramsError = ref<string | null>(null)
const paramItems = computed(() => params.value.filter((p) => !p.is_position).map((p) => ({
  value: p.parameter_id,
  title: `${p.name ?? p.parameter_id}${p.unit ? ` [${p.unit}]` : ''}`,
  subtitle: `${p.parameter_id}・${p.sensor_kind.toUpperCase()}`,
})))
const hasPositionParams = computed(() => params.value.some((p) => p.is_position))

async function loadParams() {
  if (!store.vehicleId || target.value === 'all') return
  const rid = target.value === 'run' && runId.value ? runId.value : undefined
  paramsLoading.value = true; paramsError.value = null
  try {
    params.value = (await api.parameters(store.vehicleId, rid)).items
    const ids = new Set(params.value.map((p) => p.parameter_id))
    selected.value = selected.value.filter((id) => ids.has(id))
  } catch (e) { paramsError.value = (e as Error).message; params.value = [] } finally { paramsLoading.value = false }
}
onMounted(async () => {
  if (!store.vehicleId) return
  try { runs.value = (await api.runs(store.vehicleId, { data: 'all', limit: 100 })).items } catch (e) { runsError.value = (e as Error).message }
})
watch([target, runId], loadParams, { immediate: true })

// ---- validation and URL
const problem = computed(() => {
  if (!store.vehicleId) return '車両が選択されていません'
  if (target.value === 'all') return null
  if (target.value === 'run') return runId.value ? null : 'run を選択してください'
  if (!from.value || !to.value) return '開始日と終了日を入力してください'
  if (to.value < from.value) return '終了日は開始日以降にしてください'
  const n = Math.round((Date.parse(to.value) - Date.parse(from.value)) / 86400000) + 1
  return n > maxDays.value ? `期間は最大 ${maxDays.value} 日です（現在 ${n} 日）` : null
})
const url = computed(() => {
  if (problem.value || !store.vehicleId) return null
  if (romraider.value) {
    return api.exportRomRaiderUrl(store.vehicleId, {
      data: dataClass.value,
      ...(target.value === 'run' ? { run_id: runId.value } : target.value === 'range' ? { from_date: from.value, to_date: to.value } : {}),
    })
  }
  if (target.value === 'all') {
    return api.exportAllUrl(store.vehicleId, { data: dataClass.value, include_position: includePosition.value, include_markers: includeMarkers.value })
  }
  // Latitude/longitude are added only with the explicit checkbox.
  const ids = selected.value.length && includePosition.value ? [...selected.value, ...POSITION_IDS] : selected.value
  return api.exportUrl(store.vehicleId, {
    data: dataClass.value,
    ...(target.value === 'run' ? { run_id: runId.value } : { from_date: from.value, to_date: to.value }),
    parameter_ids: ids, include_position: includePosition.value, include_markers: includeMarkers.value,
  })
})
// ---- pre-check: row count and size for the current conditions (debounced)
const estimate = ref<ExportEstimate | null>(null)
const estimateError = ref<string | null>(null)
const estimating = ref(false)
let estimateTimer: ReturnType<typeof setTimeout> | undefined
let estimateAbort: AbortController | undefined
watch(url, (u) => {
  clearTimeout(estimateTimer); estimateAbort?.abort()
  estimate.value = null; estimateError.value = null; estimating.value = false
  if (!u) return
  estimateTimer = setTimeout(async () => {
    const ctl = (estimateAbort = new AbortController())
    estimating.value = true
    try {
      const e = await fetchEstimate(u, ctl.signal)
      if (!ctl.signal.aborted) estimate.value = e
    } catch (e) {
      if (!ctl.signal.aborted) estimateError.value = (e as Error).message
    } finally {
      if (!ctl.signal.aborted) estimating.value = false
    }
  }, 400)
}, { immediate: true })
onBeforeUnmount(() => { clearTimeout(estimateTimer); estimateAbort?.abort() })
const advice = computed(() => estimate.value
  ? exportAdvice(estimate.value, { target: target.value, selectedParams: selected.value.length, format: format.value }) : null)
// An over-limit request would only return an error, so the link is not offered.
const downloadUrl = computed(() => (advice.value?.level === 'over' ? null : url.value))
const downloadLabel = computed(() => (target.value === 'all' ? 'すべてダウンロード（ZIP）'
  : romraider.value ? 'ダウンロード（ZIP）' : 'CSV をダウンロード'))
const ADVICE_TYPE = { empty: 'info', ok: 'success', large: 'info', over: 'error', unknown: 'info' } as const

const COLUMNS = ['record_id', 'run_id', 'segment_id', 'record_kind', 'captured_at_utc', 'captured_at_local(TZ)', 'received_at_utc',
  'data_class', 'source_kind', 'sensor_kind', 'parameter_id', 'parameter_name', 'unit', 'value', 'event_type', 'profile_revision_id', 'sequence']
</script>

<template>
  <div>
    <div class="text-h6 mb-2">CSV エクスポート</div>
    <v-row density="compact">
      <v-col cols="12" lg="7">
        <v-card>
          <v-card-text class="d-flex flex-column ga-4">
            <div>
              <div class="text-subtitle-2 mb-1">1. データ区分</div>
              <v-btn-toggle v-model="dataClass" mandatory density="compact" variant="outlined" data-test="export-data-class">
                <v-btn value="real" size="small" :prepend-icon="icons.real">実測</v-btn>
                <v-btn value="synthetic" size="small" :prepend-icon="icons.synthetic">合成</v-btn>
              </v-btn-toggle>
              <div class="text-caption text-medium-emphasis mt-1">実測と合成は1つのファイルに混ぜません。<template v-if="!romraider">各行の data_class 列にも区分が入ります。</template></div>
            </div>

            <div>
              <div class="text-subtitle-2 mb-1">2. 対象</div>
              <v-radio-group v-model="target" inline hide-details density="compact" class="mb-2" data-test="export-target">
                <v-radio value="all" :label="romraider ? 'すべて' : 'すべて（ZIP）'" />
                <v-radio value="run" label="run を指定" />
                <v-radio value="range" label="期間を指定" />
              </v-radio-group>
              <div v-if="target === 'all'" class="text-caption text-medium-emphasis" data-test="export-all-note">
                <template v-if="romraider">この車両のすべての run の{{ dataClass === 'real' ? '実測' : '合成' }}の ECU 記録を出力します。</template>
                <template v-else>この車両の{{ dataClass === 'real' ? '実測' : '合成' }}の記録を、全項目まとめて 1 つの ZIP で出力します。中身は run ごとの CSV です（100 万行を超える run は分割）。</template>
              </div>
              <template v-else-if="target === 'run'">
                <v-autocomplete v-model="runId" :items="runItems" label="run" density="compact" variant="outlined" hide-details clearable
                                no-data-text="run がありません" data-test="export-run" @update:model-value="(v: string | null) => (runId = v ?? '')" />
                <div v-if="runId" class="text-caption text-medium-emphasis mono mt-1" style="word-break: break-all">{{ runId }}</div>
                <div v-if="runsError" class="text-caption text-error">run 一覧を取得できません：{{ runsError }}</div>
                <v-alert v-if="classMismatch" type="warning" variant="tonal" density="compact" class="mt-2" data-test="export-class-mismatch">
                  この run には{{ dataClass === 'real' ? '実測' : '合成' }}の観測がありません。観測値の行は出力されません。データ区分を切り替えてください。
                </v-alert>
              </template>
              <div v-else class="d-flex flex-wrap align-center ga-2">
                <v-text-field v-model="from" type="date" label="開始日" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="export-from" />
                <v-text-field v-model="to" type="date" label="終了日" density="compact" variant="outlined" hide-details style="max-width: 190px; min-width: 150px" data-test="export-to" />
                <span class="text-caption text-medium-emphasis">最大 {{ maxDays }} 日・{{ store.displayTz }} の暦日（保存はUTC）</span>
              </div>
            </div>

            <div>
              <div class="text-subtitle-2 mb-1">3. 形式</div>
              <v-radio-group v-model="format" inline hide-details density="compact" data-test="export-format-select">
                <v-radio value="long" label="標準（全データ）" />
                <v-radio value="romraider" label="RomRaider 形式（ECU のみ）" />
              </v-radio-group>
              <div v-if="romraider" class="text-caption text-medium-emphasis mt-1" data-test="export-romraider-note">
                RomRaider Logger のログと同じ並びの CSV を ZIP で出力します。計測項目が変わるごとにファイルが分かれます。GNSS・IMU・イベントは入りません。
              </div>
            </div>

            <div v-if="!romraider">
              <div class="text-subtitle-2 mb-1">4. 項目</div>
              <v-autocomplete v-model="selected" :items="paramItems" item-props multiple chips closable-chips clearable density="compact" variant="outlined"
                              v-if="target !== 'all'" label="パラメーター（未選択＝すべて）" :loading="paramsLoading" hide-details no-data-text="パラメーターがありません" data-test="export-params" />
              <div v-if="target === 'all'" class="text-caption text-medium-emphasis">全項目を出力します（緯度・経度は下のチェックで追加）。</div>
              <div v-else class="text-caption mt-1" :class="paramsError ? 'text-error' : 'text-medium-emphasis'">
                {{ paramsError ? 'パラメーター一覧を取得できません：' + paramsError
                  : selected.length ? `${selected.length} 項目を出力します。` : `未選択の場合は${target === 'run' ? 'この run の' : ''}全項目（緯度・経度を除く ${paramItems.length} 項目）を出力します。` }}
              </div>
              <v-checkbox v-model="includeMarkers" label="欠測(gap)・イベントの行を含める" density="compact" hide-details data-test="export-markers" />
            </div>

            <div v-if="!romraider" class="position-box pa-3">
              <v-checkbox v-model="includePosition" label="GNSS緯度・経度を含める（位置情報）" density="compact" hide-details color="warning" data-test="export-position" />
              <div class="text-caption" :class="includePosition ? 'text-warning' : 'text-medium-emphasis'">
                <v-icon :icon="icons.error" size="14" /> 緯度・経度は自宅や行き先が分かる位置情報です。既定では出力しません。
                チェックした場合のみ gnss.latitude / gnss.longitude を出力します。ファイルの保存先・共有先に注意してください。
                <span v-if="target !== 'all' && !paramsLoading && !hasPositionParams">（この対象には緯度・経度の定義がありません）</span>
              </div>
            </div>

            <div>
              <div class="mb-2" data-test="export-estimate">
                <div v-if="estimating" class="text-caption text-medium-emphasis">
                  <v-progress-circular indeterminate size="14" width="2" class="mr-1" />行数とサイズを確認しています…
                </div>
                <div v-else-if="estimateError" class="text-caption text-error">行数を確認できません：{{ estimateError }}</div>
                <v-alert v-else-if="advice" :type="ADVICE_TYPE[advice.level]" variant="tonal" density="compact" :data-level="advice.level">
                  <div>{{ advice.summary }}</div>
                  <ul v-if="advice.hints.length" class="pl-4 mt-1 text-caption">
                    <li v-for="h in advice.hints" :key="h">{{ h }}</li>
                  </ul>
                </v-alert>
              </div>
              <v-btn v-if="downloadUrl" :href="downloadUrl" download color="primary" size="large" :prepend-icon="icons.export" data-test="export-download">{{ downloadLabel }}</v-btn>
              <v-btn v-else disabled size="large" :prepend-icon="icons.export" data-test="export-download-disabled">{{ downloadLabel }}</v-btn>
              <div v-if="problem" class="text-caption text-error mt-1" data-test="export-problem">{{ problem }}</div>
              <div v-if="!romraider" class="text-caption text-medium-emphasis mt-2">
                1 つの CSV の上限は {{ maxRows !== undefined ? fmtNum(maxRows, 0) : '—' }} 行です。「すべて（ZIP）」には上限がありません。行数とサイズはダウンロード前の目安です。
              </div>
              <div v-if="downloadUrl" class="text-caption text-medium-emphasis mono mt-1" style="word-break: break-all" data-test="export-url">{{ downloadUrl }}</div>
            </div>
          </v-card-text>
        </v-card>
      </v-col>

      <v-col cols="12" lg="5">
        <v-card data-test="export-format">
          <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.help" size="small" />出力形式</v-card-title>
          <v-card-text class="text-body-2">
            <ul v-if="romraider" class="pl-4 fmt-list" data-test="export-format-romraider">
              <li><b>1 行＝ECU の 1 回の読み取り</b>、1 列＝1 項目です。先頭の列は <span class="mono">Time (msec)</span>（そのファイルの最初の行からの経過ミリ秒）、ほかの列名は「項目名 (単位)」です。</li>
              <li>ファイル名は <span class="mono">romraiderlog_日付_時刻.csv</span>（{{ store.displayTz }} の開始時刻）です。カンマ区切り、UTF-8（BOM なし）、改行は CRLF。</li>
              <li><b>計測項目が変わると新しいファイルに分かれます。</b>1 つのファイルの列は最後まで同じです。</li>
              <li>端末が交代で読む項目は、次に読むまで<b>直前の値を繰り返します</b>（最長 5 秒）。5 秒を超えて読めなかった項目があれば、その項目のない新しいファイルに分かれます。</li>
              <li>ファイルの最初の、まだ全項目がそろっていない行は出力しません。</li>
              <li>項目名と単位はこのシステムの登録どおりです。RomRaider の名称・単位（空燃比の Lambda など）と異なる場合があります。</li>
              <li>ZIP に <span class="mono">EXPORT_INCOMPLETE.txt</span> がある場合、出力は途中で中断されており不完全です。</li>
            </ul>
            <ul v-else class="pl-4 fmt-list">
              <li><b>long形式（1行＝1観測値）</b>。1レコードに複数項目がある場合は項目ごとに行が分かれます。欠測(gap)・イベントは value が空の行です。</li>
              <li>文字コードは <b>UTF-8（BOM付き）</b>、改行は CRLF。Excel でそのまま開けます。</li>
              <li>転送中は gzip で圧縮されます（保存されるのは通常の CSV）。1 時間・全項目で約 78 万行・約 250 MB が目安です。</li>
              <li>時刻は <b>UTC</b>（captured_at_utc / received_at_utc）と<b>ローカル</b>（captured_at_local、{{ store.displayTz }}）の両方を出力します。</li>
              <li>ECU / GNSS / IMU は非同期に記録されています。<b>時刻合わせ・補間は行いません</b>（それぞれの取得時刻のまま出力）。</li>
              <li>欠測は 0 で埋めません。行が無い＝値が無い、です。</li>
              <li>表計算ソフトで数式として解釈されうる文字列（= + - @ で始まる名称など）は<b>無害化</b>して出力します。</li>
              <li>ファイル末尾に <span class="mono">#EXPORT_INCOMPLETE</span> の行がある場合（ZIP では <span class="mono">EXPORT_INCOMPLETE.txt</span> がある場合）、出力は途中で中断されており不完全です。</li>
            </ul>
            <div v-if="!romraider" class="text-subtitle-2 mt-3 mb-1">列</div>
            <div v-if="!romraider" class="d-flex flex-wrap ga-1">
              <v-chip v-for="c in COLUMNS" :key="c" size="x-small" label variant="outlined" class="mono">{{ c }}</v-chip>
            </div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>
  </div>
</template>

<style scoped>
.position-box { border: 1px dashed rgba(var(--v-theme-warning), 0.8); border-radius: 6px; }
.fmt-list li { margin-bottom: 6px; }
</style>
