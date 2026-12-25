<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { store } from '@/shared/store'
import { fmtNum } from '@/shared/time'
import { icons } from '@/shared/icons'

const st = computed(() => store.status)
const LIMIT_LABEL: Record<string, string> = {
  series_max_params: '解析：同時に表示できる項目数',
  series_max_span_hours: '解析：1 回に表示できる長さ（時間）',
  series_max_points: '解析：グラフ 1 本の点数（超えると間引き）',
  series_break_seconds: '解析：線を切る間隔（秒）',
  runs_max_days: '記録の検索：期間（日）',
  export_max_rows: 'CSV：行数',
  export_max_span_days: 'CSV：期間（日）',
  gnss_break_seconds: '走行履歴：線を切る間隔（秒）',
  gnss_max_accuracy_m: '走行履歴：使用する測位の誤差の上限（m）',
  gnss_max_speed_mps: '走行履歴：異常とみなす速度（m/s）',
}
const limits = computed(() => Object.entries(st.value?.limits ?? {}).filter(([k, v]) => typeof v === 'number' && k in LIMIT_LABEL))
const ADMIN_LABEL: Record<string, string> = { disabled: '無効', ok: '利用可能', unavailable: '接続できません' }
// Test data is for development only: the switch appears with /info?dev=1 (or while it is on).
const route = useRoute()
const showDev = computed(() => store.testData || route.query.dev === '1')
</script>

<template>
  <v-row density="compact">
    <!-- settings -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-settings">
        <v-card-title class="text-subtitle-1">表示設定</v-card-title>
        <v-card-text>
          <div class="text-subtitle-2 mb-1">テーマ</div>
          <v-btn-toggle v-model="store.theme" mandatory density="compact" variant="outlined" data-test="info-theme">
            <v-btn value="light" size="small">ライト</v-btn>
            <v-btn value="dark" size="small">ダーク</v-btn>
            <v-btn value="system" size="small">OS設定</v-btn>
          </v-btn-toggle>

          <v-divider class="my-4" />
          <div class="text-subtitle-2 d-flex align-center ga-2"><v-icon :icon="icons.map" size="small" />背景地図</div>
          <v-switch v-model="store.tilesConsent" color="primary" density="compact" hide-details data-test="info-tiles-consent" label="走行履歴に背景地図を表示する" />
          <div class="text-body-2">
            OpenStreetMap（<span class="mono">{{ st?.map_tiles.provider_origin ?? '—' }}</span>）から地図の画像を読み込みます。
            表示している地域と IP アドレスが相手に伝わります。
          </div>

          <template v-if="showDev">
            <v-divider class="my-4" />
            <div class="text-subtitle-2">開発用</div>
            <v-switch v-model="store.testData" color="primary" density="compact" hide-details data-test="info-test-data" label="試験データ（合成データ）を表示する" />
          </template>
        </v-card-text>
      </v-card>
    </v-col>

    <!-- server status -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-status">
        <v-card-title class="text-subtitle-1">サーバーの状態</v-card-title>
        <v-card-text>
          <v-alert v-if="!st" type="error" variant="tonal" density="compact">サーバーの状態を取得できません{{ store.statusError ? '：' + store.statusError : '' }}</v-alert>
          <template v-else>
            <dl class="kv">
              <dt>バージョン</dt><dd class="mono" data-test="info-version">{{ st.version }}</dd>
              <dt>データベース</dt>
              <dd>
                <v-chip size="small" label variant="tonal" :color="st.contract.ok ? 'success' : 'error'" :prepend-icon="st.contract.ok ? icons.ok : icons.error" data-test="info-contract">
                  {{ st.contract.ok ? '正常' : '構成が合わないため表示停止中' }}
                </v-chip>
                <span class="mono text-caption ml-2">{{ st.contract.schema_version ?? '版不明' }}</span>
              </dd>
              <dt>計測・表示の変更</dt><dd data-test="info-admin-state">{{ ADMIN_LABEL[st.admin ?? 'disabled'] }}</dd>
              <dt>タイムゾーン</dt><dd class="mono">{{ store.displayTz }}</dd>
            </dl>
            <v-alert v-if="!st.contract.ok" type="error" variant="tonal" density="compact" class="mt-3" data-test="info-contract-problems">
              <div class="mono text-caption mb-1">{{ st.contract.code }}</div>
              <ul class="pl-4"><li v-for="p in st.contract.problems" :key="p">{{ p }}</li></ul>
            </v-alert>
          </template>
        </v-card-text>
      </v-card>
    </v-col>

    <!-- help -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-help">
        <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.help" size="small" />データの見方</v-card-title>
        <v-card-text>
          <ul class="pl-4 text-body-2 help-list">
            <li>グラフの線が切れている所は、データがない区間です。</li>
            <li>点の多いグラフは間引いて表示します。拡大して「この範囲を再取得」を押すと細かく表示できます。</li>
            <li>IMU の加速度・角速度は、スマホの向きを基準にした値です。車両の前後・左右の向きとは一致しません。</li>
            <li>「取得」は端末が計測した時刻、「受信」はサーバーに届いた時刻です。</li>
          </ul>
        </v-card-text>
      </v-card>
    </v-col>

    <!-- limits -->
    <v-col cols="12" lg="6">
      <v-card class="h-100" data-test="info-limits">
        <v-card-title class="text-subtitle-1">上限値</v-card-title>
        <v-table density="compact">
          <tbody>
            <tr v-for="[k, v] in limits" :key="k"><td>{{ LIMIT_LABEL[k] }}</td><td class="text-end">{{ fmtNum(v, 3) }}</td></tr>
            <tr v-if="!limits.length"><td colspan="2" class="text-medium-emphasis">取得できません</td></tr>
          </tbody>
        </v-table>
      </v-card>
    </v-col>
  </v-row>
</template>

<style scoped>
.kv { display: grid; grid-template-columns: max-content 1fr; gap: 8px 16px; margin: 0; align-items: center; }
.kv dt { opacity: 0.75; font-size: 0.875rem; }
.kv dd { margin: 0; min-width: 0; word-break: break-all; }
.help-list li { margin-bottom: 6px; }
@media (max-width: 600px) { .kv { grid-template-columns: 1fr; gap: 2px 0; } .kv dd { margin-bottom: 8px; } }
</style>
