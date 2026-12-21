<script setup lang="ts">
import { computed } from 'vue'
import { store } from '@/shared/store'
import { fmtNum } from '@/shared/time'
import { icons } from '@/shared/icons'

const st = computed(() => store.status)
const LIMIT_LABEL: Record<string, string> = {
  series_max_params: '解析: 同時に表示できる項目数',
  series_max_span_hours: '解析: 1回に取得できる時間幅（時間）',
  series_max_points: '解析: 1系列あたりの最大点数（超えると間引き）',
  series_break_seconds: '解析: この秒数以上あいたら線を切る',
  runs_max_days: 'run 検索: 最大期間（日）',
  export_max_rows: 'CSV: 最大行数',
  export_max_span_days: 'CSV: 最大期間（日）',
  gnss_break_seconds: '走行履歴: この秒数以上あいたら軌跡を切る',
  gnss_max_accuracy_m: '走行履歴: 採用する測位精度の上限（m）',
  gnss_max_speed_mps: '走行履歴: 異常とみなす速度（m/s）',
}
const limits = computed(() => Object.entries(st.value?.limits ?? {}))
const schemaVerified = computed(() => !!st.value?.contract.schema_version && st.value.verified_schema_versions.includes(st.value.contract.schema_version))
const FLOW = [
  { icon: icons.calendar, title: '日付', text: 'ログカレンダーで記録のある日を選ぶ' },
  { icon: icons.search, title: 'run', text: 'その日の run を選び、詳細で内容を確認' },
  { icon: icons.analysis, title: '解析', text: '項目を選んで時系列・統計を見る' },
  { icon: icons.trips, title: '走行履歴', text: 'GNSS の軌跡と区間を確認' },
  { icon: icons.export, title: 'CSV', text: '必要な範囲を CSV で保存' },
]
const ADMIN_LABEL: Record<string, string> = { disabled: '無効（未設定）', ok: '利用可能', unavailable: '停止中または接続不可' }
</script>

<template>
  <div>
    <div class="text-h6 mb-2">情報・設定</div>
    <v-row density="compact">
      <!-- settings -->
      <v-col cols="12" lg="6">
        <v-card class="h-100" data-test="info-settings">
          <v-card-title class="text-subtitle-1">表示設定（このブラウザに保存）</v-card-title>
          <v-card-text>
            <div class="text-subtitle-2 mb-1">テーマ</div>
            <v-btn-toggle v-model="store.theme" mandatory density="compact" variant="outlined" data-test="info-theme">
              <v-btn value="light" size="small">ライト</v-btn>
              <v-btn value="dark" size="small">ダーク</v-btn>
              <v-btn value="system" size="small">OS設定</v-btn>
            </v-btn-toggle>

            <v-divider class="my-4" />
            <div class="text-subtitle-2 d-flex align-center ga-2"><v-icon :icon="icons.map" size="small" />地図タイル（背景地図）</div>
            <v-switch v-model="store.tilesConsent" color="primary" density="compact" hide-details data-test="info-tiles-consent"
                      :label="store.tilesConsent ? 'ON: 背景地図を読み込む' : 'OFF: 背景地図を読み込まない（既定）'" />
            <div class="text-body-2">
              <p class="mb-1"><b>ON</b> にすると、走行履歴の背景として OpenStreetMap のタイル画像を提供元
                （<span class="mono">{{ st?.map_tiles.provider_origin ?? '—' }}</span>）から直接読み込みます。
                このとき、<b>表示している地図の範囲（＝走行した場所の位置情報）とあなたのIPアドレスが提供元に伝わります</b>。
                利用時は地図上に出典表記（© OpenStreetMap contributors）を表示します。</p>
              <p class="mb-0"><b>OFF</b>（既定）では外部へ一切アクセスせず、軌跡を背景地図なしで描画します。</p>
            </div>

            <v-divider class="my-4" />
            <div class="text-subtitle-2 mb-1">表示タイムゾーン</div>
            <div class="text-body-2"><span class="mono">{{ store.displayTz }}</span>（サーバー設定。保存は常に UTC で、表示・暦日の区切りだけこのタイムゾーンを使います）</div>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- server status -->
      <v-col cols="12" lg="6">
        <v-card class="h-100" data-test="info-status">
          <v-card-title class="text-subtitle-1">サーバー状態</v-card-title>
          <v-card-text>
            <v-alert v-if="!st" type="error" variant="tonal" density="compact">サーバー状態を取得できません{{ store.statusError ? '：' + store.statusError : '' }}</v-alert>
            <template v-else>
              <dl class="kv">
                <dt>Web Console バージョン</dt><dd class="mono" data-test="info-version">{{ st.version }}</dd>
                <dt>DB読み取り契約</dt>
                <dd>
                  <v-chip size="small" label variant="tonal" :color="st.contract.ok ? 'success' : 'error'" :prepend-icon="st.contract.ok ? icons.ok : icons.error" data-test="info-contract">
                    {{ st.contract.ok ? 'OK' : 'NG（表示停止中）' }}
                  </v-chip>
                  <span class="mono text-caption ml-2">{{ st.contract.code }}</span>
                </dd>
                <dt>DBスキーマ版</dt>
                <dd><span class="mono">{{ st.contract.schema_version ?? '不明' }}</span>
                  <v-chip size="x-small" label variant="tonal" class="ml-2" :color="schemaVerified ? 'success' : 'warning'">{{ schemaVerified ? '検証済み' : '未検証' }}</v-chip></dd>
                <dt>検証済みスキーマ版</dt><dd class="mono">{{ st.verified_schema_versions.join(', ') || '—' }}</dd>
                <dt>Cloudflare Access JWT 検証（任意）</dt>
                <dd><v-chip size="small" label variant="tonal" :color="st.access_jwt_verification ? 'success' : 'default'">{{ st.access_jwt_verification ? '有効' : '未使用' }}</v-chip>
                  <span class="text-caption text-medium-emphasis ml-2">外側の入口を追加する任意設定です。アプリのログインは常に必要です</span></dd>
              </dl>
              <v-alert v-if="!st.contract.ok" type="error" variant="tonal" density="compact" class="mt-3" data-test="info-contract-problems">
                <div class="mb-1">契約を満たしていない点:</div>
                <ul class="pl-4"><li v-for="p in st.contract.problems" :key="p">{{ p }}</li></ul>
                <div v-if="!st.contract.problems.length">（詳細なし）</div>
              </v-alert>
              <div class="text-caption text-medium-emphasis mt-3">
                fail closed: 起動時と利用時に、DBのスキーマ版・必要な表と列・読み取り専用権限が想定どおりかを確認します。
                1つでも合わない場合は、誤った値を表示しないよう、データ表示をすべて停止します（推測で表示を続けません）。
              </div>
            </template>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- limits -->
      <v-col cols="12" lg="6">
        <v-card class="h-100" data-test="info-limits">
          <v-card-title class="text-subtitle-1">上限値</v-card-title>
          <v-table density="compact">
            <thead><tr><th>項目</th><th class="text-end">値</th></tr></thead>
            <tbody>
              <tr v-for="[k, v] in limits" :key="k">
                <td>{{ LIMIT_LABEL[k] ?? k }}<div class="mono text-caption text-medium-emphasis">{{ k }}</div></td>
                <td class="text-end">{{ fmtNum(v, 3) }}</td>
              </tr>
              <tr v-if="!limits.length"><td colspan="2" class="text-medium-emphasis">取得できません</td></tr>
            </tbody>
          </v-table>
        </v-card>
      </v-col>

      <!-- help -->
      <v-col cols="12" lg="6">
        <v-card class="h-100" data-test="info-help">
          <v-card-title class="text-subtitle-1 d-flex align-center ga-2"><v-icon :icon="icons.help" size="small" />使い方</v-card-title>
          <v-card-text>
            <div class="text-body-2 mb-1">日付 → run → 解析 → 走行履歴 → CSV の順に進みます。</div>
            <div class="flow mb-3">
              <div v-for="(f, i) in FLOW" :key="f.title" class="flow-step">
                <span class="text-caption text-medium-emphasis">{{ i + 1 }}.</span> <v-icon :icon="f.icon" size="small" class="mr-1" /><b>{{ f.title }}</b>
                <div class="text-caption text-medium-emphasis">{{ f.text }}</div>
              </div>
            </div>
            <div class="text-subtitle-2 mb-1">データの見方</div>
            <ul class="pl-4 text-body-2 help-list">
              <li><b>欠測は 0 にしません。</b>値が無い区間は空白のままで、グラフの線もつなぎません。</li>
              <li><b>間引き表示は原本ではありません。</b>点数が多いグラフは表示用に間引いています。正確な値は範囲を狭めるか CSV で確認してください。</li>
              <li><b>合成と実測は混ぜません。</b>画面上部の切替でどちらか一方だけを表示し、統計・CSV も区分ごとです。合成データは試験用で、実際の走行ではありません。</li>
              <li><b>IMU は端末座標系です。</b>加速度・角速度は端末（スマホ等）の向きが基準で、車両の前後・左右とは一致しません。</li>
              <li>「最終受信」はサーバーがデータを受け取った時刻で、車両が現在接続中かどうかは分かりません。</li>
              <li>この Web Console は読み取り専用です。車両・ロガー・ECU を操作する機能はありません。</li>
            </ul>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- login / access -->
      <v-col cols="12">
        <v-card data-test="info-auth">
          <v-card-title class="text-subtitle-1">ログインと外部からのアクセス</v-card-title>
          <v-card-text class="text-body-2">
            <ul class="pl-4 help-list">
              <li><b>Web Console を使うには、常にこのアプリへのログインが必要です。</b>ログインしていない状態では、データ・状態・CSV・管理機能のどれにもアクセスできません（サーバー側で拒否します）。</li>
              <li>ログイン方法は、ユーザー名とパスワード（ローカル）、または組織の IdP による SSO（OIDC）です。どちらを使えるかはオーナーが「アクセス設定」で選びます。</li>
              <li>Cloudflare Access／Tunnel などは、外側に HTTPS の入口を追加したい場合に任意で組み合わせられます。必須ではなく、アプリのログインの代わりにもなりません。</li>
              <li>役割は<b>オーナー</b>（閲覧＋管理機能・アクセス設定）と<b>閲覧者</b>（閲覧のみ）です。</li>
              <li>MCP（AI 連携）は別のシステムで、接続設定や権限はこの Web Console では管理しません。SSO を使う場合も、IdP には Web Console 用と MCP 用のアプリ登録を別々に作成します。</li>
            </ul>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- management -->
      <v-col cols="12">
        <v-card data-test="info-admin">
          <v-card-title class="text-subtitle-1">管理機能（車両・端末、計測計画）</v-card-title>
          <v-card-text class="text-body-2">
            <p class="mb-2">状態：<b data-test="info-admin-state">{{ ADMIN_LABEL[store.status?.admin ?? 'disabled'] }}</b></p>
            <p class="mb-0 text-medium-emphasis">
              管理操作（車両の登録、ペアリングコードの発行、端末の失効、計測計画の承認・却下）はオーナーだけが行え、内部の Server 管理APIを経由して行います。
              Web Console は DB を直接書き換えません。認可・業務ルール・監査は管理API側で行い、管理APIが無効・停止中でも閲覧機能はそのまま使えます。
            </p>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>
  </div>
</template>

<style scoped>
.kv { display: grid; grid-template-columns: max-content 1fr; gap: 8px 16px; margin: 0; align-items: center; }
.kv dt { opacity: 0.75; font-size: 0.875rem; }
.kv dd { margin: 0; min-width: 0; word-break: break-all; }
.flow { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 6px; }
.flow-step { border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); border-radius: 6px; padding: 6px 10px; }
.help-list li { margin-bottom: 6px; }
@media (max-width: 600px) { .kv { grid-template-columns: 1fr; gap: 2px 0; } .kv dd { margin-bottom: 8px; } }
</style>
