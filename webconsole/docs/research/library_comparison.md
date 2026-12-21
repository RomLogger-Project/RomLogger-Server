# ライブラリ比較（W0-A）: UI キット・グラフ・地図

- 調査日: 2026-12-20
- 前提（オーナー決定の第一候補）: FastAPI + psycopg / Vue 3 + TypeScript + Vite / 成熟した UI キット 1 つ（PrimeVue か Vuetify）/ Apache ECharts / Leaflet。外部 CDN・解析タグは使わない。外部タイルは既定 OFF。
- 表記: **【公式資料で確認】** = 公式サイト・公式リポジトリ・npm 配布物の LICENSE/README 等で確認。**【推測】** = 一般知識または未確認事項。実装時に `npm view` / lockfile で再確認してください。

---

## 0. 結論（先に結論）

| 区分 | 推奨 | 補足 |
| --- | --- | --- |
| UI キット | **Vuetify 4（MIT）を推奨に変更** | 依頼時の既定案は PrimeVue 4 だったが、下記 §1.1 の通り **PrimeVue 5 以降は OSS ではない「PrimeUI License」（ライセンスキー必須）** となり、MIT の 4.x 系は事実上の凍結状態とみられる。長期保守の観点で Vuetify 4 を推奨。オーナー判断事項として明記する。 |
| 代替案 | PrimeVue 4.5.x（MIT）をバージョン固定で使う | 機能は十分。ただし将来のセキュリティ修正が 4.x に来る保証がない【推測】。 |
| グラフ | **Apache ECharts 6 + vue-echarts 8** | LTTB サンプリング、`large` モード、dataZoom、axisPointer の連携、多軸 yAxis が揃う。 |
| 地図 | **Leaflet 1.9 系（安定版）、タイルは既定 OFF** | 2.0 は beta。MapLibre GL は WebGL・ベクタータイル前提で過剰。 |

---

## 1. UI キット: PrimeVue vs Vuetify

### 1.1 重要な発見: PrimeVue のライセンス変更

**【公式資料で確認】**
- `primevue@4.5.5` の `LICENSE.md` は **MIT**（"Copyright (c) 2018-2025 PrimeTek"）。
- `primevue@5.0.0`〜`5.0.4` の `LICENSE.md` は **"PrimeUI License"**。要点:
  - Community License（無償）は「個人・学生・非営利・非商用 OSS」または「年商 100 万 USD 未満・開発者 5 名未満・従業員 10 名未満・外部資金 300 万 USD 未満」の組織が対象。年次で資格確認の更新が必要。
  - **有効なライセンスキーが必要**。キーが無い・無効・期限切れの場合、ライセンス通知が表示されうる。ライセンス機構の除去は禁止。
  - コンパイル済みパッケージとして配布。リバースエンジニアリング・逆コンパイル・ソース抽出は禁止。
  - コンポーネントライブラリ・開発ツールとしての再配布は禁止（OEM ライセンスが別途必要）。
- GitHub の primevue Releases ページ上の "Latest" は 4.5.5（4 月付、年表記なし。取得時点 2026-11）。
- 二次情報（dev.to の ng-news 記事）: PrimeNG の将来メジャー版は OSS ではなくなり、PrimeNG の GitHub リポジトリは 2026-06-28 にアーカイブされたと報じられ、同じ変更が React/Vue 版にも及ぶとされる。

**【推測】**
- PrimeVue 4.x は今後新機能が入らず、修正も限定的になる可能性が高い（2026-04 以降の 4.x リリースを確認できなかったため）。
- 本プロジェクトは個人利用なので Community License の資格自体は満たしうるが、①ライセンスキー管理（年次更新）、②ソース非公開（不具合時に追えない）、③将来の条件変更リスク、④本リポジトリを公開・配布する場合の再配布制限、の 4 点で不適と判断。

### 1.2 比較表

| 項目 | PrimeVue 4.5.x | PrimeVue 5.x | Vuetify 4.x |
| --- | --- | --- | --- |
| 最新版 | 4.5.5【公式資料で確認】 | 5.0.4 以降【公式資料で確認：LICENSE 配布物の存在】 | 4.4.1（2026-12-15）【公式資料で確認：endoflife.date】※4.1.4 README も確認 |
| ライセンス | MIT【確認】 | PrimeUI License（非 OSS、キー必須）【確認】 | MIT【確認：README】 |
| 保守 | 凍結傾向【推測】 | 有償/Community モデルで継続【確認】 | v4 は 2026-02-23 リリース、アクティブ・セキュリティ支援あり。v3 は 2026-07-27 にアクティブ支援終了、セキュリティ支援は 2027-07-27 まで【確認：endoflife.date】。各メジャーは最終マイナーから最低 18 か月の重要修正【確認：endoflife.date の記載】 |
| Tree-shaking | 可（コンポーネント単位 import）【推測】 | 同左【推測】 | Vite で自動 tree-shaking（vite-plugin-vuetify）【確認：README】 |
| バンドルサイズ | 使用コンポーネント次第。実測は W1 で `vite build` 後に記録【推測】 | 同左 | 同左。Material Design のスタイル分やや大きい傾向【推測】 |
| DataTable | DataTable（仮想スクロール・遅延ロード・ソート・フィルター）が非常に強力【推測：既存知識】 | 同左 | `v-data-table` / `v-data-table-server`（サーバー側ページング）/ `v-data-table-virtual`【推測：既存知識】 |
| 日付選択 | DatePicker（範囲選択・時刻）【推測】 | 同左 | `v-date-picker`（範囲選択 `multiple="range"`）、`v-date-input`【推測】。時刻ピッカーは v3.x で labs から昇格した経緯あり、v4 での位置づけ要確認 |
| ダークモード | デザイントークン＋CSS 変数で切替【推測】 | 同左 | `theme` 設定で light/dark 切替、システム設定追従【推測】 |
| 日本語ロケール | `locale` オブジェクトを自前定義（公式 ja 翻訳はコミュニティ提供）【推測】 | 同左 | 42 以上の言語に対応【確認：README】。`vuetify/locale` に `ja` を含む【推測：既存知識】 |
| 見た目 | 中立的・業務系。Grafana/Zabbix 風の密度に寄せやすい【推測】 | 同左 | Material Design。`density="compact"` で密度を上げられる【推測】 |

### 1.3 判断

- **推奨: Vuetify 4**。理由: MIT が継続、メジャー版の支援期間が公表されている、Vite での tree-shaking が公式手順、日本語ロケール同梱、データテーブル・日付範囲・ダークモードが揃う。
- 懸念: Material Design 調で Grafana 風の高密度レイアウトには `density="compact"` とテーマ調整が必要。DataTable の高機能さは PrimeVue に劣る場面がある【推測】が、本件のテーブル（Run 一覧・統計表）はサーバー側ページングで足りる。
- **オーナー判断が必要**: 依頼時の既定案（PrimeVue 4）からの変更であるため、W1 着手前に承認を得る。承認待ちの間に作業を止めない場合は、UI キット依存をレイアウト・テーブル・日付入力の薄いラッパーに閉じ込め、差し替え可能にしておく。

---

## 2. グラフ: Apache ECharts（＋vue-echarts）vs uPlot / Chart.js

### 2.1 ECharts / vue-echarts

**【公式資料で確認】**
- Apache ECharts 最新は **v6.1.0（2026-05-18）**、v6.0.0 は 2025-07-30（公式 changelog）。ライセンスは Apache-2.0（Apache Software Foundation のプロジェクト）。
- `vue-echarts@8.0.1`: MIT、peerDependencies は `echarts ^6.0.0`、`vue ^3.3.0`。リポジトリ github.com/ecomfe/vue-echarts。

**【推測】**（ECharts の API として広く知られる機能。実装時に公式 option リファレンスで再確認）
- `series-line.sampling: 'lttb'`: 描画点数がピクセル数を超えるとき LTTB で間引き、形状を保つ。
- `series.large: true` / `largeThreshold`: 散布図・棒で大量点を高速描画。`progressive` で段階描画。
- `dataZoom`（`inside` と `slider`）で X 軸ズーム。複数グリッドの `xAxisIndex` をまとめて制御できる。
- `axisPointer.link` と `echarts.connect(group)` で複数チャート間のクロスヘア・ツールチップ同期（Grafana の Shared crosshair 相当）。
- `yAxis` を配列で複数定義し、`offset` で左右に並べる → 単位ごとの軸（rpm / kPa / °C / λ）を実現。
- `connectNulls: false`（既定）で `null` の箇所は線を切る → ギャップ表現。
- `dataset` + `encode` で列指向データを渡せる。
- tree-shaking: `echarts/core` から必要な Chart/Component/Renderer のみ `use()` する方式。

### 2.2 比較

| 項目 | ECharts 6 | uPlot | Chart.js 4 |
| --- | --- | --- | --- |
| ライセンス | Apache-2.0 | MIT【推測】 | MIT【推測】 |
| 大量時系列 | LTTB・large・progressive | 非常に高速・軽量（数十万点を Canvas で）【推測】 | decimation プラグインあり、ただし大量点では重い【推測】 |
| 散布図・ヒートマップ | 標準搭載（scatter, heatmap, 2D 表） | 散布は可能だがヒートマップは自前【推測】 | scatter あり、heatmap はプラグイン【推測】 |
| 多軸・連携 | 標準（axisPointer link, connect） | 同期カーソル（`cursor.sync`）あり【推測】 | 連携は自前実装【推測】 |
| Vue 連携 | vue-echarts（公式組織 ecomfe 配下） | 薄いラッパーを自作 | vue-chartjs 等 |
| サイズ | 大きい（tree-shaking 前提）【推測】 | 約 50KB 未満【推測】 | 中程度【推測】 |

**判断**: ECharts を採用。理由: 時系列・散布（RPM×Boost）・ヒートマップ表・ゲージを 1 ライブラリで賄え、連携と多軸が標準。uPlot は性能最優先時の代替（解析画面で 1 系列 100 万点以上を扱う場合に再検討）。Chart.js は大量点と連携の点で劣る。

---

## 3. 地図: Leaflet vs MapLibre GL、タイル利用方針

### 3.1 比較

| 項目 | Leaflet | MapLibre GL JS |
| --- | --- | --- |
| 版 | 1.9 系が安定版【推測：既存知識 1.9.4】。**2.0 は beta（2.0 beta 6 が 2026-12-03 公開）**【公式資料で確認：leafletjs.com】 | 5.x 系【推測】 |
| ライセンス | BSD-2-Clause【推測：既存知識】 | BSD-3-Clause【推測】 |
| 描画 | DOM/SVG/Canvas、ラスタータイル中心 | WebGL、ベクタータイル中心 |
| タイル無し運用 | 容易（背景なしでポリライン・マーカーのみ表示可） | スタイル JSON が前提で、背景なし運用は手間【推測】 |
| 適合 | 走行軌跡・マーカー・精度円には十分 | 3D・大規模ベクタースタイルが必要な場合 |

**判断**: Leaflet 1.9 系を採用（2.0 は安定版公開後に移行を検討。2.0 は ESM 化・`L` グローバル廃止などの破壊的変更あり【推測：MIGRATION.md の存在から】）。

### 3.2 OpenStreetMap 公式タイルサーバー利用方針

**【公式資料で確認】**（operations.osmfoundation.org/policies/tiles）
- **帰属表示（attribution）必須**。地図上に明確に表示（通常右下）。トグルの奥や画面外に隠してはならない。
- アプリ固有で安定した User-Agent を送る。ライブラリ既定値やブラウザ偽装は不可。Web サイトは正しい Referer を送り、制限的な Referrer-Policy を使わない。
- キャッシュを回避しない。キャッシュヘッダーに従うか、最低 7 日キャッシュ。
- 一括ダウンロード、プリフェッチ、範囲の事前取得、オフライン保存機能は禁止。表示中のビューポートのみ取得。
- HTTPS の URL のみ。サービスは best-effort で SLA なし。負荷を与えると予告なく遮断されうる。商用・寄付募集サービスは特に撤回されうる。

### 3.3 外部タイルを既定 OFF にする理由

1. **プライバシー**: タイル要求の URL（z/x/y）は表示範囲そのもので、走行履歴を開くたびに自宅・勤務先・走行経路の位置がタイル提供者へ送られる。Referer で Web Console の存在も伝わる。Cloudflare Access で守っても、ブラウザから第三者へ直接出る通信は守れない。
2. **方針整合**: 外部 CDN・解析を使わない方針（本プロジェクトの前提）と同じ考え方。
3. **規約遵守コスト**: OSM 公式タイルは帰属表示・User-Agent/Referer・キャッシュ・禁止事項の遵守が必要で、利用継続の保証もない。

**既定動作の提案**: 背景なし（無地＋緯度経度グリッド程度）で軌跡を描く。設定画面で「外部タイルを有効化」を明示的に ON にしたときだけ、帰属表示付きでタイル層を追加する。ON の状態はブラウザのローカル設定に保存し、画面上に「外部地図サービスへ位置範囲が送信されます」と常時表示する。将来、自己ホストのタイル（例: 自前でレンダリングした地域限定タイル）を置く選択肢も残す【推測：W2 以降】。

---

## 4. 実装時の確認チェックリスト（W1 着手時）

- [ ] `npm view vuetify version license`、`npm view echarts version license`、`npm view vue-echarts version license peerDependencies`、`npm view leaflet version license` を実行し、本書の版・ライセンスと照合して lockfile をコミット。
- [ ] `vite build` 後のチャンクサイズを記録（UI キット・ECharts を個別チャンクに分離）。
- [ ] Vuetify の `ja` ロケールと日付範囲入力の挙動（週の開始日・Asia/Tokyo 表示）を確認。
- [ ] ECharts の `sampling: 'lttb'`、`connectNulls`、`axisPointer.link`、多軸の挙動を合成データで確認。
- [ ] 外部ネットワーク要求がゼロであること（タイル OFF 時）をブラウザの Network パネルまたは自動試験で確認。

---

## 5. 出典（アクセス日: 2026-12-20）

- PrimeVue Releases: https://www.github.com/primefaces/primevue/releases
- PrimeVue 4.5.5 LICENSE: https://unpkg.com/primevue@4.5.5/LICENSE.md
- PrimeVue 5.0.4 LICENSE（PrimeUI License）: https://unpkg.com/primevue@5.0.4/LICENSE.md
- PrimeVue Roadmap: https://primevue.org/roadmap
- 二次情報: ng-news 26/17（dev.to）: https://dev.to/playfulprogramming-angular/ng-news-2617-primengs-new-licensing-and-a2ui-for-angular-4eik
- Vuetify README（4.1.4）: https://unpkg.com/vuetify@4.1.4/README.md
- Vuetify サポート期間: https://endoflife.date/vuetify 、Releases: https://www.github.com/vuetifyjs/vuetify/releases
- Apache ECharts changelog: https://echarts.apache.org/changelog.html 、v6 新機能: https://echarts.apache.org/handbook/en/basics/release-note/v6-feature
- vue-echarts package.json（8.0.1）: https://cdn.jsdelivr.net/npm/vue-echarts@8.0.1/package.json 、リポジトリ: https://github.com/ecomfe/vue-echarts
- Leaflet: https://leafletjs.com/ 、2.0 移行ガイド: https://unpkg.com/leaflet@2.0.0-beta.6/MIGRATION.md
- OSM Tile Usage Policy: https://operations.osmfoundation.org/policies/tiles/
- Context7 MCP は今回使用していません（Web の公式配布物で版・ライセンスを確認）。
