# 先行事例調査（W0-A）: 監視ダッシュボード・テレメトリー解析・GPS走行履歴

- 調査日: 2026-12-20
- 対象: RomLogger Web Console（読み取り専用・単一利用者・Cloudflare Access 配下）
- 範囲: 本書は調査のみです。アプリケーションコードは含みません。第三者のコード・CSS・画像は複製していません。
- 表記ルール:
  - **【公式資料で確認】** … 下記出典（公式サイト・公式リポジトリ・公式ドキュメント）で記述を確認したもの。
  - **【推測】** … 製品の一般的な挙動の知識や、出典本文が取得できなかった部分に基づく推定。実装前に再確認が必要です。

---

## 1. 結論の要約

| 観点 | 採用する方針 | 主な参照元 |
| --- | --- | --- |
| 時間範囲 | 相対（直近15分/1時間/24時間/7日）＋絶対（From/To）＋ズームアウト＋前後シフト。URL に `from`/`to`/`tz` を保持 | Grafana |
| 共有クロスヘア | 解析画面の全パネルで「共有クロスヘア」を既定、「共有ツールチップ」を切替可能に | Grafana |
| 鮮度表示 | 最新 `received_at` からの経過時間をバッジ表示（正常/遅延/停止）。「No data」と「古いデータ」を区別 | Grafana（now delay）、Zabbix（Item value 系） |
| 変数/フィルター | 車両・Run・プリセットを画面上部のセレクタに集約し URL へ反映 | Grafana template variables、Zabbix 7 のウィジェット間連携 |
| 解析 | 時系列＋XY 散布図（RPM×Boost 等）＋2D ヒストグラム表（セル平均・件数） | MegaLogViewer、PlotJuggler |
| 区間選択 | 時間範囲ドラッグで区間を確定し、統計（min/max/mean/p95）を算出 | MoTeC i2 / AiM の区間概念【推測】、PlotJuggler |
| 地図連動 | 地図上の現在位置マーカーとグラフのカーソルを双方向同期 | Motorsport 解析ツール【推測】、Traccar の Replay【推測】 |
| 欠損 | 欠損区間は線を結ばない（ECharts の `connectNulls: false` 相当、地図はポリラインを分割） | OwnTracks frontend、Dawarich の line 表示【推測】 |

---

## 2. 監視ダッシュボード（Grafana / Zabbix）

### 2.1 Grafana

**時間範囲ピッカー【公式資料で確認】**（time-range-controls）
- 相対範囲（"Last 30 minutes" など、`13h` のような直接入力も可）と絶対範囲（From/To の入力またはカレンダー選択、ミリ秒まで）を持つ。
- 半相対範囲（例: `now/d+8h`）で「今日の8時から現在まで」のような伸びる範囲を表現できる。
- ズームイン: 時系列パネル上で横方向にドラッグ、または `t+`。ズームアウト: アイコン、パネルのダブルクリック、または `t-`。
- タイムゾーンはダッシュボード設定または URL パラメータ `timezone` で指定。`from`/`to` は URL で相対値またはエポックミリ秒を受け付ける。
- 自動更新は既定で OFF、ドロップダウンで間隔を選択。
- 前後シフト（時間範囲を同じ幅で前後へ移動する矢印ボタン）は今回取得した本文には記載が見当たらなかった。Grafana UI に存在することは広く知られているが **【推測】** として扱う。

**ダッシュボード設定【公式資料で確認】**（modify-dashboard-settings）
- Graph tooltip: `Default`（共有しない）/ `Shared crosshair`（全グラフにクロスヘア）/ `Shared tooltip`（全グラフにクロスヘアとツールチップ）。
- Time zone: 既定・ブラウザ時刻・ISO 8601 タイムゾーン（UTC 含む）。
- `Now delay`: 「現在時刻」を遅らせて、集計遅延による null を避ける。→ RomLogger では受信遅延（`captured_at` と `received_at` の差）があるため、ライブ表示で末尾が欠ける問題に同じ考え方が使える。

**テンプレート変数・パネル種別・No data【推測】**
- Grafana のテンプレート変数はダッシュボード上部のドロップダウンで、URL では `var-<name>` として保持される（time-range ページの「`from`/`to` は `var-` 接頭辞を取らない」という記述から間接的に確認）。
- 代表的なパネル: Time series、Stat、Gauge、Table、Bar chart、Heatmap、Geomap、State timeline。
- データが無い場合はパネル中央に "No data" を表示し、パネル自体は残す。

### 2.2 Zabbix

**【公式資料で確認】**（What's new in 7.0.0 の目次）
- 7.0 で Gauge、Pie chart、Honeycomb、Top triggers、Item history、Host/Item navigator などのウィジェットが追加。
- 「ウィジェット間の通信フレームワーク」が追加され、あるウィジェットでの選択（ホスト等）を他のウィジェットへ伝播できる。
- Item value / Top hosts ウィジェットに集計用の時間範囲指定が追加。
- Zabbix 7.0 から **AGPL-3.0** ライセンスへ変更（同ページの節見出し）。

**【推測】**
- Zabbix の Item value 系表示は「最終値＋最終取得時刻」を併記し、閾値で色を変える。Latest data 画面では最終チェック時刻を列で示す。
- RomLogger のダッシュボードの「最終受信時刻＋経過時間＋色」表示は、Zabbix 利用者にとって馴染みのある形となる。

---

## 3. テレメトリー／ログビューア

### 3.1 RomRaider Logger
- **【推測】**（本リポジトリ群の既存知識による）: ライブのゲージ/グラフ/表表示が主で、記録済み CSV の解析機能は限定的。CSV の列順はプロファイルの記載順と一致しない（AGENTS.md §5 の既知事実）。→ Web Console では列名（parameter_id）で対応付ける。

### 3.2 MegaLogViewer HD（EFI Analytics、商用）
**【公式資料で確認】**（histograms ページ）
- 任意のログ項目を X/Y/Z 軸に割り当てて、統計付きのテーブル（2D ヒストグラム）を即時生成。行数・列数を指定でき、行数1で棒グラフ。
- 第2 Z 軸として 2 項目の差（例: 実 AFR − 目標 AFR）を表示できる。
- フィルターの ON/OFF でほぼ即時に再描画し、外れ値を除外できる。

**【推測】**: セルの値は平均、件数（hit count）を併記するのが一般的。散布図（XY）も提供される。
→ 採用: 「RPM × 負荷（またはブースト）を軸にした AFR/FBKC 平均表＋件数」をノック/燃調プリセットに入れる。ECU マップと同じ格子で見られることが調整者の慣習に合う。

### 3.3 PlotJuggler（OSS）
**【公式資料で確認】**（公式 README）
- ライセンス: MPL-2.0（Web 版 app.plotjuggler.io は Qt の WebAssembly プラグインを静的リンクしているため GPL-3.0）。
- 信号を時系列プロットや XY プロットへドラッグ＆ドロップ、ズーム、個別サンプルの確認。
- タブとドッキング可能なパネルで配置し、レイアウトを保存できる。
- 複数の記録を読み込み、タイムラインを揃えて重ね合わせ比較できる。
- 変換（ノイズフィルター、微分、積分、FFT、Lua/Python のカスタム変換）。

→ 採用: 「信号一覧からパネルへ追加」「レイアウトの保存（ローカル）」「Run 間の重ね合わせ（時刻を Run 開始からの経過秒に正規化）」。不採用: ユーザー定義スクリプト変換（安全性と保守コストのため W1/W2 では入れない）。

### 3.4 MoTeC i2 / AiM Race Studio（商用）
**【推測】**（公式資料の本文は今回取得していない）
- ラップ／区間（セグメント）単位で比較し、距離軸と時間軸を切り替えられる。
- 地図（走行ライン）とグラフのカーソルが同期し、グラフ上の位置が地図上の点として表示される。
- 数式チャンネル（計算項目）を定義できる。
→ 採用: 「地図↔グラフのカーソル同期」「区間選択」。不採用: ラップ自動判定（サーキット走行が前提ではないため）。距離軸は W2 以降の候補。

### 3.5 OBD ログアプリ（Torque、OBD Fusion 等）
**【推測】**: CSV エクスポートは横持ち（1行=1時刻、列=項目）が多く、単位は列名に埋め込まれる。
→ RomLogger は縦持ち（long format: `captured_at, parameter_id, value, unit`）を既定とし、単位を独立列にする。CSV インジェクション対策（`=`,`+`,`-`,`@`,TAB,CR で始まるセルの無害化）を行う。sigrok はロジックアナライザー用途で本件とは関連が薄いため調査対象外とした。

---

## 4. GPS 走行履歴

### 4.1 OwnTracks frontend
**【公式資料で確認】**（GitHub）
- ライセンス: MIT。Vue.js の SPA（Vue I18n）。
- 現在位置と精度円、履歴を点・線・両方で表示、ヒートマップ、日時範囲フィルター、利用者/端末フィルター、走行距離計算。
**【推測】**: 点間距離が閾値を超えると線を分割する設定がある（docs/config.md 未確認）。
→ 採用: 「点/線/両方の切替」「精度円」「距離計算」「ギャップで線を分割」。

### 4.2 Dawarich
**【公式資料で確認】**（GitHub README / 比較ページ）
- ライセンス: **AGPL-3.0**。Ruby on Rails 系（ファイル構成からの推定）。
- 地図レイヤー（ヒートマップ・点・線・Fog of War）、2時点間で Trip を作成し経路・距離・所要時間・メモを表示、年/月ごとの統計、タイムライン表示。
- Traccar との比較で「Dawarich は長期の位置履歴、Traccar はリアルタイム追跡中心」と説明。
→ 採用: 「日単位の走行サマリー（距離・時間・Run 数）」「年/月の統計」。不採用: Fog of War、写真連携（目的外）。

### 4.3 Traccar（traccar-web）
**【公式資料で確認】**（GitHub）: Apache-2.0。React + Material UI + MapLibre。ライブ地図、レポート、ジオフェンス、端末管理。
**【推測】**: Replay（再生）、Trips/Stops レポートを持つ。
→ 採用: 「Trip/Stop の自動区切り」の考え方（一定時間以上の停止や GNSS 欠損で区切る）。不採用: ジオフェンス・通知（読み取り専用コンソールの範囲外）。

### 4.4 GPSLogger（Android）/ Home Assistant の地図履歴
**【推測】**（今回本文未取得）
- GPSLogger は GPX/KML/CSV で記録し、精度・速度・方位を保持する。精度閾値でのフィルターが一般的。
- Home Assistant の Map カードは指定時間分の履歴を線で表示する。
→ 採用: 「精度（accuracy）閾値以下の点のみを距離計算に使う」。

---

## 5. 先行事例一覧表

| 製品 | URL | ライセンス | 採用するパターン | 採用しないパターンと理由 |
| --- | --- | --- | --- | --- |
| Grafana | https://grafana.com/docs/grafana/latest/dashboards/time-range-controls/ | AGPL-3.0（OSS 版）【推測：本調査では未確認】 | 相対/絶対時間範囲、ズームイン/アウト、URL に範囲保持、共有クロスヘア、Now delay、No data 表示 | パネル自由配置エディター（単一利用者には過剰。プリセットレイアウトで代替）、データソース抽象化 |
| Zabbix 7.0 | https://www.zabbix.com/documentation/7.0/en/manual/introduction/whatsnew700 | AGPL-3.0【公式資料で確認】 | 最終値＋最終時刻の併記、ウィジェット間の選択伝播、Honeycomb 的な状態一覧 | トリガー/アラート管理（読み取り専用・通知なし） |
| RomRaider Logger | https://github.com/RomRaider/RomRaider | GPL-2.0（AGENTS.md 記載） | パラメータ名・単位の表示慣習 | GUI 構成の模倣（デスクトップ前提） |
| MegaLogViewer HD | https://efianalytics.com/MegaLogViewerHD/histograms.html | 商用 | X/Y/Z 任意の 2D ヒストグラム表、差分 Z、フィルター即時再描画 | 編集可能な VE テーブル連携（ECU 書き込みは禁止事項） |
| PlotJuggler | https://github.com/facontidavide/PlotJuggler | MPL-2.0（Web 版 GPL-3.0）【公式資料で確認】 | 時系列＋XY、レイアウト保存、Run 重ね合わせ | Lua/Python 変換（安全性・保守性） |
| MoTeC i2 / AiM Race Studio | https://www.motec.com.au/ / https://www.aim-sportline.com/ | 商用 | 地図↔グラフのカーソル同期、区間選択【推測】 | ラップ自動判定、数式チャンネル（W2 以降で再検討） |
| Torque / OBD Fusion | （各アプリストア） | 商用 | CSV エクスポート機能そのもの | 横持ち CSV・列名に単位埋め込み（単位変更に弱い） |
| OwnTracks frontend | https://github.com/owntracks/frontend | MIT【公式資料で確認】 | 点/線切替、精度円、距離計算、日時範囲 | ライブ多端末表示（単一車両） |
| Dawarich | https://github.com/Freika/dawarich | AGPL-3.0【公式資料で確認】 | 日/月サマリー、Trip の距離・時間 | Fog of War、写真連携、国/都市統計（目的外・逆ジオコーディングが外部送信を伴う） |
| Traccar web | https://github.com/traccar/traccar-web | Apache-2.0【公式資料で確認】 | Trip/Stop の区切り概念、Replay【推測】 | ジオフェンス・通知・端末管理 |
| GPSLogger / Home Assistant | https://gpslogger.app/ / https://www.home-assistant.io/ | GPL-2.0 / Apache-2.0【推測】 | 精度閾値フィルター、期間指定の履歴線 | 外部地図サービス前提の表示 |

いずれも UX パターンの参照のみで、コード・CSS・画像は取り込みません（AGPL/GPL 製品のコードを取り込まないことは特に重要です）。

---

## 6. RomLogger への適用メモ（設計への入力）

1. **鮮度の3状態**: `fresh`（例: 最終受信から 10 秒以内）、`stale`（10 秒〜5 分）、`offline`（5 分超または Run 終了）。閾値は設定値とし、Zabbix 利用者向けに色（緑/黄/灰）＋文字で示す（色だけに頼らない）。閾値の数値は **【推測】** による初期値です。
2. **No data と欠損の区別**: 範囲内にレコードが無い場合は「No data（この期間に記録なし）」、レコードはあるが項目が欠けている場合は `missing_reason` を表示。値を補完しない（MCP の方針と同じ）。
3. **時間の表示**: DB は UTC、表示は既定 Asia/Tokyo。ツールチップに `captured_at`（車両側時刻）と `received_at`（サーバー受信時刻）の両方を出せるようにする。
4. **ギャップ処理**: 連続する2点の間隔がしきい値（例: サンプル周期の数倍、または 5 秒）を超えたら、グラフは線を切り、地図はポリラインを分割する。距離は有効な GNSS 点（accuracy 閾値以下）の連続区間内でのみ積算する。
5. **共有クロスヘア**: 解析画面・走行履歴画面ではすべてのグラフと地図マーカーを同期。ダッシュボード画面では既定 OFF（Grafana の Default 相当）。

---

## 7. 出典（アクセス日: 2026-12-20）

- Grafana Time range controls: https://grafana.com/docs/grafana/latest/dashboards/time-range-controls/
- Grafana Modify dashboard settings: https://grafana.com/docs/grafana/latest/visualizations/dashboards/build-dashboards/modify-dashboard-settings/
- Zabbix 7.0 What's new: https://www.zabbix.com/documentation/7.0/en/manual/introduction/whatsnew700
- MegaLogViewer HD histograms: https://efianalytics.com/MegaLogViewerHD/histograms.html
- PlotJuggler README: https://github.com/facontidavide/PlotJuggler （README 取得元 https://cdn.jsdelivr.net/gh/facontidavide/plotjuggler@main/README.md）
- OwnTracks frontend: https://github.com/owntracks/frontend
- Dawarich: https://github.com/Freika/dawarich 、比較ページ https://dawarich.app/docs/comparisons/vs-traccar/
- Traccar web: https://github.com/traccar/traccar-web
- 本文を取得していない参照（【推測】の根拠は一般知識）: MoTeC https://www.motec.com.au/ 、AiM https://www.aim-sportline.com/ 、GPSLogger https://gpslogger.app/ 、Home Assistant https://www.home-assistant.io/
