# Product v1 CHANGELOG

設計と実装の両方を追跡する。GitHub PRとCI結果、未着手の機能の正本は[実装進捗](../docs/implementation_progress.md)。

## [概要] 長く使っていない後の1回目の時間切れを直す（2026-12-30、未反映）

### Fixed
- 最近の5つの記録の欠測・イベントを数えるとき、前後1日の同じ範囲を記録ごとに読み直し、ディスクから1か所ずつ順に読んでいた。重なる範囲は1回だけ、並行して読む。一覧と記録の詳細も同じ。返す内容は同じ。DB の変更なし
- 走行ログのカレンダー（その月の欠測・イベントを全部読む）と、走行履歴の地図（その日の位置を全部読む）も、並行して読む
- Web の読み取りでは JIT を使わない。本番のカレンダー約2秒のうち、1.3〜2.0秒が JIT の準備だった
- 記録の詳細は、欠測・イベントを探すのに過去の記録の分まで読んでいた。その記録の期間（前後1日の欠測・イベントを含む）だけを読む。それより後に付いたイベントは、件数と同じく一覧にも出ない
- カレンダーは、日付をまたぐ区間の件数を索引だけから数え、欠測・イベントを2回読んでいたのを1回にする

## [エクスポート] 長く使っていない後の1回目が遅い問題を直す（2026-12-30、未反映）

### Fixed
- 値を `v1_values` から記録ごとに引いていたため、メモリーに残っていないと、1時間分の出力に約6分かかっていた。`v1_records` の受信内容から読む（標準・RomRaider 形式とも）。DB の変更なし。出力の内容は同じ（負のゼロ `-0.0` だけは `0.0` になる）

## [点検] 長い記録の点検を速くする（2026-12-30、未反映）

### Fixed
- 値ごとに1行で DB から受け取っていたため、79分の記録では約3万記録が約35万行になり、受け渡しと計算に時間がかかっていた。1記録を1行で受け取り、判定に使わない項目の計算を省く。この読み取りの間だけ、DB の JIT（SQL のコンパイル。本番で約0.4秒）を使わない。返す内容は同じ。DB の変更なし

## [点検] 読み損ねた記録の見落としと、長い記録の遅さを直す（2026-12-26、未反映）

### Fixed
- 点検で見ている項目がありえる値のままだと、吸気温 215 ℃・車速 255 km/h のような読み損ねた記録を見つけられず、同時に入ったスロットル 100 % やノック補正を判定に使っていた。吸気温と車速も見て、その記録を判定から外し、「正しく読み取れていない値」に出す
- 元の記録を読む区間が多いと遅かった。値を `v1_values` ではなく `v1_records` の受信内容から読む。DB の変更なし
- AI 用ツールの読み取りも、Web と同じくディスクの複数の場所を並行して読む（`effective_io_concurrency=100`、読み取りの間だけ）。再起動直後の `find_moments` が5秒の制限に近かった
- `list_measurement_runs` は、期間や件数を絞っても毎回その車両の全記録を数えていたため、記録が増えると時間切れになった。区間ごとの集計 `v1_segment_summary` から求める。返す内容は同じ。続きのページは、最初のページより後に受信した分を含めない（従来と同じ）

## [解析] 条件に合う場面が多いときの `find_moments` の時間切れを直す（2026-12-26、未反映）

### Fixed
- 条件に合う場面が多いと、全期間の値が混ざって並ぶ `v1_values` を1件ずつ引くため、メモリーに残っていないとディスクの広い範囲を読み、5秒を超えていた。値を `v1_records` の受信内容から読み、記録は10秒ごとの範囲で索引から引く。返す内容は同じ。DB の変更なし

## [概要] 車両の概要画面が時間切れになる不具合を修正（2026-12-26）

### Fixed
- 実測と合成のうち、記録がないほうの最新時刻を探すために、7日分の記録を読み切っていた。`v1_segment_summary` から求める。DB の変更なし
- ECU の実測と合成の両方がある車両で、片方の最新時刻しか出ないことがあった。両方を返す
- 最新の計測時刻が同じ記録が複数あるときの受信時刻は、その中で一番遅いものにした（以前はどれか1件）

## [点検] 間引いて読む項目の回数を正しく数える（2026-12-26、未反映）

### Fixed
- 記録の途中で項目を増やすと、IAM など間引いて読む項目が約10秒ごとに途切れたと数えられ、回数が多く、最長の継続時間が短く出ていた。読み取り間隔を記録全体の1つの値ではなく、計測区間ごとに求める。判定（`level`）の条件と DB の変更はない

## [解析] AI 用ツールの時間切れを直す（2026-12-25、未反映）

### Fixed
- `find_moments` の前後の値と、点検で読む記録は、時間の範囲ごとに索引で引く。車両の全記録を読む実行計画が選ばれ、5秒の時間切れになることがあった
- `list_vehicles` の最終受信時刻は `v1_segment_summary` から読む。合成データだけの車両では、実測を探して全記録を読んでいた
- どちらも返す内容は同じ。DB の変更なし

## [点検] 目安の範囲から外れた値をサーバー側で検出する（2026-12-25、未反映）

### Added
- MCP `check_drive` と Web「解析 → 点検」：1回の記録を、公開の目安と走行条件に当てはめ、確認が必要な項目・範囲内の項目・判定できなかった項目・正しく読み取れていない値に分ける。AI は使わない。契約は [drive_checks_v1](../docs/interfaces/drive_checks_v1.md)

### Changed
- Web の時系列は `/analysis/series` に移した。Web のロールは `v1_value_buckets` も読む（migration はない。`web-role-setup` が必要）

## [解析グラフ] しばらく使わなかった後の1回目が時間切れになる不具合を修正（2026-12-25）

### Fixed
- 1つの記録のグラフを出すのに、受信した内容の全文が入った `v1_records` を広く読んでいた。メモリーに残っていないとディスクから数百 MB を読み、5秒を超えることがあった。グラフに必要な列だけの索引を足した。返す内容は同じ
- 計測値も、全期間の値が混ざって並ぶ `v1_values` を広く読んでいた。その記録の `v1_records` に入っている値から計算し、読む量が過去の記録の量に左右されないようにした。Web の読み取りでは、ディスクの複数の場所を並行して読む。走行履歴の地図、比較、分布、相関、品質も同じ読み方にした

### Migration
- `0022_run_time_index`（索引 `v1_records_run_time` と、`v1_records`・`v1_values` の autovacuum の設定。表のデータは不変）。新しい権限はない。DB の設定ファイルの変更と再起動は不要

## [カレンダー] 記録の多い月が時間切れになる不具合を修正（2026-12-25）

### Fixed
- 月の全記録を読んで日ごとに数えていた。`v1_segment_summary` から数え、日をまたぐ区間だけ記録を読む。返す内容は同じ。DB の変更なし

## [記録の一覧] 一覧と、記録の開始・終了時刻の表示を速くする（2026-12-25）

### Fixed
- 記録の一覧と解析画面は、開くたびに全記録を読んで件数と時刻を数えていた。受信時に更新する区間ごとの集計 `v1_segment_summary` から読む。返す内容は同じ

### Migration
- `0021_segment_summary`（1表と gap/event 用の索引を追加し、既存の記録から1回だけ埋める。既存の表は不変）。`db_roles apply` と、本番の構成では `web-role-setup` が必要

## [解析] 走行全体を少ない呼び出しで解析する（2026-12-25、未反映）

### Added
- MCP `get_drive_report`：走行（run）全体を1回で要約する。項目ごとの件数・最小・最大・平均と時間ごとの推移、計測項目が変わった時刻
- MCP `find_moments`：条件に合う場面（例：ノック補正 < 0）を探し、その前後のほかの項目の値を返す
- 契約は [read_model_v1 §8](../docs/interfaces/read_model_v1.md)

### Fixed
- `get_telemetry_stats` が長い run や複数日の範囲で5秒の時間切れになっていた。10秒ごとの集計 `v1_value_buckets` を受信時に更新し、そこから計算する。返す内容は同じ（範囲の端の10秒に満たない部分だけ元の記録を読む）

### Migration
- `0020_value_buckets`（1表を追加し、既存の記録から1回だけ埋める。既存の表は不変）。`db_roles apply` が必要

## [解析画面] 表示を速くし、データがない範囲を灰色にする（2026-12-25）

### Changed
- `/series` は、項目ごとに読んでいた記録を全項目まとめて最大3文で読む。返す形式は同じ。DB の変更なし
- 時系列のグラフから欠測・イベントの縦線と文字をなくし、5秒を超えてデータがない範囲を灰色にした（[analysis.md](../webconsole/docs/analysis.md)）

## [権限] 利用者に車両を共有し、車両ごとにできることを分ける（2026-12-25、#192）

契約は [vehicle_access_v1](../docs/interfaces/vehicle_access_v1.md)。

### Added
- 車両ごとの役割：管理者と閲覧者。共有1件ごとに、位置情報・AI・期限を決める
- Web：車両の詳細に「共有」。権限のない車両と操作は表示しない
- 管理 API：車両の共有と解除。車両の管理者も、自分の車両について呼び出せる

### Changed
- オーナー以外の利用者は、共有された車両だけを使える。**更新直後は、共有するまで何も見えない**
- オーナー以外の AI 接続は `v1_mcp_*` の付与ではなく、車両の共有で決まる

### Migration
- `0019_vehicle_access`（1表と2列を追加）。`db_roles apply` と、本番の構成では `web-role-setup` が必要

## [車両・端末] Web Console で車両を削除・復元し、端末に名前を付ける（2026-12-25）

### Added
- 管理 API：車両の削除・削除した車両の一覧・復元（[admin_api_v1 §3.4.1](../docs/interfaces/admin_api_v1.md)）。削除は一覧と MCP から外して端末を失効させるだけで、記録は消さない
- 管理 API：端末名の登録・変更・消去（[§4.4](../docs/interfaces/admin_api_v1.md)）
- Web：端末名を登録でき、端末 ID を出していた画面に名前を表示。車両の一覧からも表示名を変更できる
- Web：車両の一覧と詳細に「削除」、一覧に「削除した車両」と「元に戻す」

### Migration
- `0018_vehicle_device_admin`（`v1_vehicles.removed_at` と `v1_devices.display_name` を追加）。`db_roles apply` と、本番の構成では `web-role-setup` が必要

## [管理 API] 計測計画の詳細で、確認済みの項目も「不明」と表示される不具合を修正（2026-12-25）

### Fixed
- 計画の詳細（`GET /admin/v1/plans/{id}`）の `parameters[]` に `availability` と `verified` を加えた。保存した計画には無い値なので、作成時に検証した能力情報から補う。計画の内容とハッシュは変わらない

## [単独構成] `docker compose up` だけで動き、設定はブラウザーで行う（2026-12-25、#141・#122・#163）

### Added
- `compose.yaml` を製品の単独構成にした。`.env` なしで起動し、鍵は自動生成、入口は1ポート・1ドメイン。手順は [standalone](../docs/ops/standalone.md)
- 管理 API：サーバー設定、AI の権限、端末ごとの遠隔変更の許可（[admin_api_v1](../docs/interfaces/admin_api_v1.md) 0.4）
- Web：ブラウザーでの初期設定、利用者と SSO の管理、サーバー設定、AI 接続の画面（[web_auth_v1](../docs/interfaces/web_auth_v1.md) v1.3）
- MCP：Web Console の利用者でログインする `MCP_AUTH_PROVIDER=local`（外部 IdP 不要）と、設定を DB から読む `MCP_SETTINGS=db`

### Changed
- 旧PoC の `compose.yaml` を `compose.poc.yaml` に改名（プロジェクト名と volume は同じ）
- `product_mcp.admin show` は `--actor` なしで動く。変更系は、OS のユーザー名が引けなければ案内を出して止まる（#163）
- `romlogger_admin` ロールは、サーバー設定、MCP の付与、端末の遠隔変更の許可を変更できる

### Migration
- `0016_server_settings`（1表を追加。既存の表は不変）。`db_roles apply` が必要

### Compatibility
- `compose.production.yaml` の環境は、環境変数の値が優先し、動きは変わらない。端末 API の形も不変

## [読み取り] 項目一覧と現在値の時間切れを解消（2026-12-24、PR #179、2026-12-24 17:13 JST に本番反映 `88d52c2`）

### Fixed
- 記録が約30万件の車両で、`list_parameters` と、値のない項目を指定した `get_vehicle_status` が5秒の時間切れになっていた。項目ごとに車両の全記録をさかのぼっていたため。項目ごとの最新値の場所を受信時に `v1_latest_values` へ記録し、そこから読むようにした。返す内容は同じ

### Migration
- `0014_latest_values`（1表を追加し、既存の記録から1回だけ埋める。既存の表は不変）。`db_roles apply` が必要

## [記録開始] Lab 検証で見つかった点の修正（2026-12-24、PR #178、2026-12-24 17:13 JST に本番反映 `88d52c2`）

### Fixed
- `product-mcp` が DB の版を確かめずに起動していた。版が違えば、`api-v1` と同じく起動しない
- Web から計測変更に連動する表示を頼むと、計画が24時間待つ場合でも1時間で切れていた。期限の既定を「自動」（Server が決める）にした
- Web の計画の画面で、次の記録を待っている計画を「記録待ち」と表示する

### Compatibility
- API・DB・環境変数の変更なし

## [記録開始] AI からの記録開始と、計測計画の待機（2026-12-24、PR #177 で main に統合 `117fb00`、2026-12-24 17:13 JST に本番反映 `88d52c2`）

### Added
- 記録開始の指示：`POST /api/agent/v1/recording/claim`・`/recording/{id}/reports`、MCP `start_recording`・`get_recording_status`。契約は [recording_start_v1](../docs/interfaces/recording_start_v1.md)
- 状態報告の任意キー `logger_state_reason`（本人が停止・ECU待ち）
- migration `0013_recording_requests`（2表の追加。既存の表は不変、自動の down なし）

### Changed
- 計測計画は、端末の現在の run で ECU の値を直近30秒以内に受信しているときだけ渡す。それ以外は配送待ちのまま（`outcome` は `waiting_for_recording`）
- 直接の計測変更の期限：省略時は、ECU を計測中なら15分、それ以外は24時間。上限を1時間から24時間にした
- 計画に連動する表示は、期限を省略すると計画の期限まで待つ

### Compatibility
- 既存の端末 API の形は不変。端末の更新なしで計画の待機が効く。記録開始は対応する版の端末だけが取得する
- 状態や観測を送らずに計画だけを取得する端末には、計画が渡らなくなる
- DB の版が変わるため、`api-v1`・`product-mcp`・`admin-api`・`web` と DB を同じ更新窓で入れ替える

## [表示契約 1.2] 内蔵の表示に monitor を追加（#94、2026-12-23、PR #175）

### Added
- 遠隔で選べる内蔵の表示に `monitor`（過給圧、A/F、ノック補正、IAM、点火時期、吸気温）を加えた。定義は Android rc.4（`54aefbf`）の版 1 と同じ。MCP `apply_display_preset`、管理 API、Web の選択肢に出る。契約は [display_delivery_v1](../docs/interfaces/display_delivery_v1.md)

### Compatibility
- migration・環境変数の追加なし。API・JSON の形・状態・エラーコードは不変。既存の4種と、項目指定の省略値も変わらない
- Android rc.3 以前は `monitor` を持たないので、`rejected`（`display_preset_invalid`）を報告して元の表示を続ける

## [計測計画] ECU 項目数と周期の上限、容量計算の見直し（2026-12-23、PR #168 で main に統合 `1488f52`）

### Changed
- 計測計画の上限を ECU 20項目・10 Hz から 64項目・20 Hz、合計50から79項目にした（Android rc.4 と同じ値）。根拠と守り方は [measurement_plan_v1 §2.1](../docs/interfaces/measurement_plan_v1.md)
- K-Line の容量計算を、実車の測定に合わせた Android rc.4 の式にした（待ち 25 → 8 ms、余裕 80 → 90%。40番地を超える分は要求を分け、1要求ごとに 35.1 ms を加える）
- 読み出しの `parameter_ids` と「現在値」の自動選択を50から80件にした。全項目の計画でも、GPS・IMU が省かれない
- 能力情報の ID・単位の付け方を明記した。受信時の検査は変えていない

### Compatibility
- migration なし。JSON の形・エラーコードは不変
- Android rc.3 以前は、20項目を超える計画と自分の容量計算を超える計画を断り、いまの計測を続ける

## [wire v1 1.4.1] gzip の通知を止める設定（#148、2026-12-23、PR #172 で main に統合 `38b9dcc`）

### Added
- `ROMLOGGER_ANNOUNCE_GZIP`（既定は通知あり）。`false` で応答ヘッダーを付けなくなり、版を戻さずに全端末を非圧縮へ戻せる。gzip の受信は続ける

### Compatibility
- 設定しなければ動作は 1.4.0 と同じ。migration なし

## [運用] バックアップに容量の上限と空き容量の確認を追加（2026-12-23、PR #169 で main に統合 `5926d3d`）

### Added
- `scripts/ops/romlogger_backup.sh`：空きが `MIN_FREE_GB`（既定 5）を下回る見込みのとき、または2世代で `MAX_TOTAL_GB`（既定 10）を超えるときは、新しいバックアップを取らずに `ALERT:` と exit 3 で知らせる。成功後は合計が上限に収まるまで古い世代を削除する（新しい2世代は残す）。設定の推奨値は [production_readiness §7.1](../docs/ops/production_readiness.md)

### Compatibility
- migration・API・イメージの変更なし。既存の呼び出し方はそのまま使える

## [wire v1 1.4.0] 計測データの gzip 受信（#148、2026-12-23、PR #170 で main に統合 `0b11551`）

### Added
- `POST /telemetry/batches` が gzip の要求本文を任意で受け付ける。対応は応答ヘッダー `Accept-Encoding: gzip` で知らせる。契約は [server_agent_wire_v1 §4.6](../docs/interfaces/server_agent_wire_v1.md)。展開後 512 KiB で打ち切り、破損は 400 `INVALID_CONTENT_ENCODING`、gzip 以外は 415 `UNSUPPORTED_CONTENT_ENCODING`

### Compatibility
- 圧縮しない要求は不変で、期限なしに受け付ける。migration・環境変数・依存の追加なし
- 以前は無視していた gzip・identity 以外の `Content-Encoding` は 415 になる（対象はこの URL だけ）

## [計測計画] 周期の省略を最大の速さとして端末へ届ける（2026-12-23、PR #167 で main に統合 `37c44d1`）

### Changed
- 直接の計測変更で ECU の `rate_hz` をすべて省略すると、Server は 5 Hz を補わず `null` のまま送る。端末は読める最大の速さで読む。一部だけ指定した要求と、指定した周期の検査は不変。契約は [measurement_plan_v1 §0](../docs/interfaces/measurement_plan_v1.md)

### Compatibility
- migration なし。API・JSON の形・`schema`・エラーコードは不変
- Android rc.4 より古い版は `null` を 5 Hz と読む。5 Hz に収まらない多項目の計画は、端末が失敗を報告して計測を続ける（以前は Server が周期を下げていた）

## [表示契約 1.1] 停車を待たずに表示を反映（#76 / #94、2026-12-23、PR #166 で main に統合 `c0a7a4d`）

### Changed
- 端末は走行中でも表示をそのまま切り替える。契約 [display_delivery_v1](../docs/interfaces/display_delivery_v1.md) を 1.1 に改め、MCP の説明・応答文、Web の説明を合わせた。実際の動作は、対応する Android 版から変わる

### Compatibility
- migration なし。API・JSON・状態・エラーコードは不変。古い版の端末が送る `held` は引き続き受け付ける

## [定義XML] ロガー定義XMLの登録と端末への配送（2026-12-22、PR #164 で main に統合 `1211945`）

### Added
- 所有者が車両ごとに RomRaider のロガー定義XMLを登録し、ペアリング済みの端末が取得する。契約は [logger_definition_delivery_v1](../docs/interfaces/logger_definition_delivery_v1.md)。端末 API `logger-definition/check`・`logger-definition/{sha256}/content`、管理 API `/admin/v1/vehicles/{id}/logger-definition`、CLI `python -m product_v1.logger_definition`、Web「車両・端末」の登録欄
- `0012_logger_definitions`（down=0011、1表の追加のみ、自動 down なし）。置き換え・削除で前の版の本文を消し、履歴だけを残す

### Compatibility
- 既存の端末 API・計測・表示の配送は不変。旧端末は新しい API を呼ばないので影響を受けない
- 新しい環境変数はない。`store.SCHEMA_VERSION` は 0012。DB と全イメージを同じ更新窓で入れ替え、`db_roles apply` を実行する

## [Unreleased] テレメトリ受信の高速化（2026-12-22、PR #165 で main に統合 `6752bc3`）

### Changed
- `ingest_batch` の DB 往復を、1件ごとからバッチごとにまとめた。実車確認で、128件の応答に中央値約2秒かかり、端末の未送信（最大174秒の遅れ）が減らなかったため
- 重複・競合の照会と profile の取得は1回ずつ、`ingest_seq` は件数分をまとめて採番、`v1_values` は1文で登録する

### Compatibility
- migration なし、API・エラーコード・検査の順序・`ingest_seq` の並びは不変。バッチ全体の原子性と車両単位の直列化もそのまま

## [S13-F] 結果報告・復旧の整合（#144 / #145 / #150 / #151 / #154、2026-12-22、PR #159 で main に統合 `624a7b1`）

### Fixed
- `reconcile` でも期限切れのリースを `unknown` にする。`aligned` の後にだけ claim する端末（Android）では、取得の応答を失うと `leased` のまま残り、`resolve-unknown` も拒否していた
- `quality` の観測の下限を「適用報告の受信」から「命令の発行」（Server 時計）に変更。圏外復旧で計測記録が報告より先に届いても数える

### Added
- `docs/interfaces/measurement_plan_recovery_v1.md`（場面ごとの報告と応答）と復旧試験

### Compatibility
- migration なし（0010 のまま）。wire v1 の JSON・エラーコード・状態は不変

## [S11-B] 能力情報の選択を端末ごとに（#71 / #154、2026-12-22、PR #158 で main に統合 `07e4ffc`）

### Fixed
- 計測変更の検証と一覧が、車両内の別の端末や失効した端末の能力情報を使うことがあった。適用する端末自身の一覧だけを使う
- 進んだ時計で送られた1件が、以後の能力情報を隠し続けることがあった。受信時刻より後の `observed_at` は受信時刻とみなす

### Changed
- `apply_measurement_plan`：指定端末が対象外、または許可端末が複数で決められないときは項目の検証より先に断る。能力情報が未登録なら `suggestions` で知らせる

### Compatibility
- migration なし（0010 のまま）。API・JSON・エラーコードは不変。OpenAPI に既存の長さ・件数の上限を明記。契約は [capability_snapshot_v1](../docs/interfaces/capability_snapshot_v1.md)

## [S12-C] 表示設定の配送（#76 / #94、2026-12-22、PR #157 で main に統合 `1f9fb5e`）

### Added
- 車載端末の表示を変える要求・配送・結果報告。契約は [display_delivery_v1](../docs/interfaces/display_delivery_v1.md)。端末 API `display/claim`・`display/{id}/reports`、管理 API `/admin/v1/display/*`、MCP `apply_display_preset`・`get_display_status`、Web「車載表示」
- `0011_display_requests`（down=0010、2表の追加のみ、自動 down なし）

### Compatibility
- 既存の端末 API・計測の配送は不変。旧端末は新しい API を呼ばないので影響を受けない
- 新しい環境変数はない。計測配送のスイッチと端末許可を表示にも使う
- `store.SCHEMA_VERSION` は 0011。DB と全イメージを同じ更新窓で入れ替える

## [M3] 承認済み読取計画の常設配送（#151 / #150、2026-12-22、PR #152 で main に統合 `bfb6eae`）

### Added
- 本番 Compose の `ROMLOGGER_PLAN_DELIVERY`（既定 `false`）。api-v1 の claim／計画配送の2フラグをまとめて切り替え、admin-api にも表示用に渡す

### Changed
- #150：apply の `received` 報告で承認・最新改訂・端末許可・配送フラグを再確認し、無効なら 409 `COMMAND_STATE_CONFLICT`、状態は `unknown`。`unknown` からの `expired` 報告を受け付ける
- 一度も lease されず期限切れになった `queued` を状態表示で `expired` とし、同じ計画・端末へ再発行できるようにした
- 管理 API の計画詳細から `delivery.real_vehicle_delivery` を廃止。Web の「模擬端末」表記を「配送を許可した端末」に変更

### Compatibility
- migration なし（0010 のまま）。wire v1 の JSON・エラーコードは不変。配送の既定は無効のまま

## [M3] 遠隔計測計画の契約完成（#146 / #145 / #144、2026-12-21、Draft PR／未マージ）

### Added
- #146：claim の任意 `applied_plan_revision_id`（キーなし＝従来、null＝未適用、UUID＝同計画の apply を再配送しない）。apply 以外は `current_plan_revision_id` で照合
- #145：apply report の任意 `observed_profile_revision_ids`（1〜3件、同端末・同車両、sensor_kind ごと1件）。quality は同一 run 内で全項目がそろったときだけ observed、`per_sensor`／`run_id` を追加。新 422 `OBSERVED_PROFILE_SENSOR_DUPLICATE`／`OBSERVED_PROFILE_MISMATCH`
- #144：CLI `resolve-unknown`（unknown と、期限後も received/applying/applied_unverified のまま沈黙したコマンドが対象）と `0010_command_resolutions`（down=0009、追加のみ、追記専用表）。`get_plan_status.commands[].resolution`
- OpenAPI 1.3.0-draft、wire v1 1.3.0

### Changed
- apply report の単数 `observed_profile_revision_id` も同車両の登録を要求（従来は同端末のみ）。quality は単数キーの ECU 計画でも sensor_kind・unit 一致と同一 run を要求（安全側）
- `store.SCHEMA_VERSION`、head 期待値（3試験）、Web の `KNOWN_SCHEMA_VERSIONS` を 0010 に更新。DB 0010 と api-v1／product-mcp の新イメージは同じ更新窓で入れ替える（旧イメージは 0010 の DB で起動を拒否）

## [129] 管理 API：車両・端末・ペアリング（W3-A、2026-12-21、Draft PR／未マージ）

### Added
- 契約 `docs/interfaces/admin_api_v1.md`：`/admin/v1/vehicles`（一覧・取得・作成・表示名変更）、`/admin/v1/devices`（一覧・失効）、`/admin/v1/enrollment-codes`（発行）、`/admin/v1/vehicles/{id}/enrollment-codes`（状態・取消）、`/admin/v1/me` に `features.enrollment`
- `product_v1/admin_api/routers/{vehicles,devices,enrollment,common}.py`：既存 `enrollment` / `credentials` を呼ぶだけの薄い層。端末失効は確認 ID の再入力を要求
- `product_v1/vehicles.py`：車両一覧・作成（ID はサーバー採番）・表示名変更、端末一覧（トークンハッシュは読まない）
- `product_v1/admin_api/audit.py` と `0009_admin_audit`（down=0008、追加のみ）：追記専用の監査表 `v1_admin_audit`（subject は SHA-256、値の形を CHECK で制限、UPDATE/DELETE はトリガーで拒否）
- `db_roles`：任意の第3ロール `romlogger_admin`（`--admin-role`、`ROMLOGGER_ADMIN_DB_PASSWORD` 設定時に作成、存在すれば `check` 対象）。列単位 SELECT（`COLUMN_SELECT`）で `token_sha256`・`code_hmac` を除外。W4-A の計画承認・模擬配送に必要な権限を含む

### Compatibility
- 既存 API・MCP・ingest・Android 登録 v1.0 は不変。`store.SCHEMA_VERSION` と head 期待値（3試験）を 0009 に更新
- `db_roles apply/check --app-role --mcp-role` の既存呼び出し（本番 Compose）は管理ロール無しで従来どおり

## [101] 車載端末ペアリング登録（2026-12-20、Draft PR／未マージ）

### Added
- 契約 `docs/interfaces/device_enrollment_v1.md` v1.0：`POST /api/agent/v1/enrollment/exchange`（`{"code":"8桁"}` → 201、device_id/vehicle_id/vehicle_display_name/device_token）
- `0008_device_enrollment`（down=0007、追加のみ）：`v1_enrollment_codes`（HMAC照合値のみ、既存車両に束縛、単回使用）、`v1_enrollment_attempts`（DB共有の試行計数）
- `product_v1/enrollment.py`：発行CLI（issue/status/revoke/reset-rate-limit）と交換処理。`ROMLOGGER_ENROLLMENT_SECRET` 未設定で無効、HTTPS 必須、信頼済みプロキシ以外の転送ヘッダーは無視、送信元10回・全体30回／10分
- `product_v1.admin --vehicle-only`（端末を作らず車両だけ作成）
- runbook `docs/ops/device_enrollment.md`

### Compatibility
- 既存 Bearer 認証・既存トークン・PoC・MCP 認証は不変。`store.SCHEMA_VERSION` と head 期待値（3試験）を 0008 に更新
- wire v1 の7操作の照合試験では交換APIを別契約として除外
- S5 統合後追従：`db_roles` POLICY に `v1_enrollment_codes`（app: SELECT＋UPDATE(consumed_at,device_id)）・`v1_enrollment_attempts`（app: SELECT/INSERT＋UPDATE(attempts)）・app の `v1_devices` INSERT を追加（mcp は新表アクセス無し、app に DELETE 無し。試行計数の掃除は owner CLI へ移動）。`compose.production.yaml`／`.env.production.example` に `ROMLOGGER_ENROLLMENT_SECRET`・`ROMLOGGER_TRUSTED_PROXIES`（api-v1、ops は秘密鍵のみ、ALLOW_HTTP は false 固定）

## [PR88-review] 最終統合レビュー対応（2026-12-20）

### Fixed
- P1 計測計画 `quality`：命令の車両・端末、適用報告の observed profile（計画項目をすべて含む）、適用報告後の受信かつ端末時計で報告後の取得、をすべて満たす観測だけで判定。旧profile・適用前取得の後着再送で `observed` にならない。判定不能は `unverifiable`。`source_kinds`／`synthetic` を付与
- P2 `get_plan_status`：未リース・未報告で取消/失効した命令は `delivery=not_delivered`
- P2 `get_vehicle_status`：Server 時刻より未来の `captured_at` は `stale=true`・`future_timestamp=true`（原本は不変）

## [S3B-70] 認証付き製品MCPの付与表（2026-12-20、Draft PR／未マージ）

### Added
- `0007_mcp_authz`：`v1_mcp_subjects`／`v1_mcp_role_grants`／`v1_mcp_vehicle_grants`／`v1_mcp_grant_audit`（追加のみ、既存表・制約は不変）。down_revision=0006（共有契約 v0.3）
- `store.SCHEMA_VERSION` と head 期待値を 0007 に更新（v0.3 で統括が許可）
## [S2-69] 製品DB参照層 MVP（2026-12-20、Draft PR／base=sprint/server-s2-s4、未マージ）

### Added
- `product_v1/read_model/`：共有契約 v0.2 §3 の6関数（list_vehicles／get_vehicle_status／list_parameters／list_measurement_runs／query_telemetry／get_telemetry_stats）を PostgreSQL `v1_*` 上に実装。固定SQL＋binding、READ ONLY・REPEATABLE READ・statement_timeout 5秒、Principal の reader 役割と車両スコープを全関数で検査（他車両・不存在は同じ not_found）
- 最新値は captured_at＋ingest_seq で決定（古い後着が上書きしない）、単位ごとの統計（異単位を合算しない）、欠測種別（not_measured／not_in_profile／no_data）、合成の既定除外と明示時のフラグ、旧 sensor_kind NULL＝ecu
- HMAC 署名 cursor（`READ_CURSOR_SECRET`）：主体・車両・条件・snapshot（ingest_seq 境界）・解決済み時間窓・期限に束縛。応答 1 MiB 予算でページを早期に切る
- `MockReadModel`（`fixtures.py`、架空UUID・海上座標）：同じ引数検証・結果キー・cursor
- 詳細境界 `docs/interfaces/read_model_v1.md`、計測スクリプト `scripts/read_model_bench.py`
- 試験 `tests/test_product_v1_read_model.py`（実PG16）、`tests/test_product_v1_read_model_mock.py`

### Compatibility
- migration なし（`0005_read_indexes` は不要と判断）。既存 ingest・PoC・受信契約・store.SCHEMA_VERSION は不変

## [S3-C-71] 計測計画の作成・明示承認・模擬配送（2026-12-20、Draft PR／未マージ、base=`sprint/server-s2-s4`）

### Added
- `0006_measurement_plans`（子ブランチでは down_revision=0004、統合時に統括が連結）：`v1_measurement_plans`、`v1_plan_decisions`（追記専用）、`v1_devices.plan_delivery_mode`（`simulated`のみ）、計画revision不変トリガー
- `product_v1/measurement/`：共有契約§4の3関数（`list_plannable_parameters`／`create_plan_draft`／`get_plan_status`）、`approval.py`（承認・却下・失効・発行、MCP非公開）、管理CLI `python -m product_v1.measurement.cli`、`MockPlanService`
- claim/report 最小拡張：`apply_measurement_plan` を模擬端末＋`ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true`＋人の承認ありの場合だけ配送、lease に任意`measurement_plan`、適用報告の観測profile必須
- 試験 `tests/test_product_v1_measurement.py`、`tests/test_product_v1_measurement_delivery.py`（模擬端末一周、未承認・期限・別端末・過大・未知ID・再配送・再起動・失敗・旧版）

### Compatibility
- 既存 migration・PoC・既存 action の配送/報告は不変。`DELIVERABLE_ACTIONS` は `suspend_ai_changes` のみのまま
- `store.SCHEMA_VERSION` と head 期待値（2試験）を 0006 に更新（子CI用。統合時に統括が 0007 等へ再調整）
- OpenAPI 1.2.0-draft（追加のみ）、wire v1 §6 追記、[計測計画 v1](../docs/interfaces/measurement_plan_v1.md)

## [S1-68] GNSS/IMU optional observations（2026-12-19、Draft PR／未マージ）

### Added
- `0004_sensor_observations`：`v1_records.sensor_kind`（NULL許容・既定値なしで既存行を書換えない）、`source_kind=device_sensor`、種別と出所の組合せをDB CHECKで強制。既存CHECKは定義一致を確認してから置換（不一致なら移行失敗）
- `PUT profile-revisions` の任意`sensor_kind`（省略=ecu）。GNSS/IMUの固定項目表・単位・範囲検証（`product_v1/sensors.py`）
- 診断`telemetry/recent`へ`sensor_kind`／`segment_id`／`profile_revision_id`を追加（追加のみ）
- `tests/test_product_v1_sensors.py`：混在・異周期・後着・欠測・再送・不正値・他端末・原子的rollback・0004移行の既存行保全を実PG16で試験。CI対象へ追加

### Compatibility
- 旧Agentのprofile登録本文と内容ハッシュは不変（`exclude_none`）。旧ECU観測の要求・応答・保存は不変
- 0004以前に保存済みのprofileが`gnss.`/`imu.`接頭辞を使っていても、同一ID・同一内容・同一所有者の再登録は`already_registered`（新規・内容違いは新規則で422）

### Fixed（レビュー指摘、未配備の0004を修正）
- P1：GNSS/IMU分岐のCHECKが`sensor_kind IS NULL`でUNKNOWNとなり`device_sensor`行を通していた。`sensor_kind IS NOT NULL`を追加し、実PGの直接INSERTでNULL＋device_sensor拒否、NULL＋ecu/synthetic維持を試験
- OpenAPI 1.1.0-draft（追加のみ）。wire仕様§4.5、ADR-032

## [2.1-D2a] Phase 2.1-D2a — incremental Agent/PostgreSQL E2E（2026-10-13）

### Added
- Agent main commit `668ad5230e7e3db4fc592311c857906f43802ad3` の本物のJava7ファイルをテスト専用の原本Git blob SHA検査付きpinへ更新
- `IncrementalTsvBridge`で不完全行、再起動、追記、保存済みカーソルからの続き取得、3観測のServer送信と別SQLiteでの重複再送を使い捨てPostgreSQL16へ検証
- [Agent test source PR #9](https://github.com/zawa356/RomRaider_agent/pull/9)、[Server PR #24](https://github.com/zawa356/RomRaiderServer/pull/24)

### Verification
- [実Java/PostgreSQL CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38349855164)：Agent原本SHA検査、Java8互換コンパイル、TSV途中行・再起動、3観測の送信／完全ACK／別SQLite再送とPostgreSQL直接検証がすべてPASS
- [Server契約CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38349855179)と[旧PoC回帰CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38349855161)も全ジョブPASS。ECU実機、32bit Windows、旧Queue drop、常駐送信は未検証

## [2.1-C2a] Pinned Java Agent → real PostgreSQL E2E（2026-10-13）

### Added
- Private Server CIへAgent Java実ソース（commit `6dd46835...`）のテスト専用、SHA証明付きpinを追加。製品runtimeには含めない
- Ubuntu ActionsのPostgreSQL16サービスと実FastAPIを使い、AgentのSQLite/HTTP/ACK経路の合成E2Eをテスト
- Profile登録・2件一括commit・同一原本の別SQLiteからの冪等再送・DB生行数／synthetic出所を検証

### Verification
- [初回PASS GitHub Actions](https://github.com/zawa356/RomRaiderServer/actions/runs/38346035656) ：Agent fixture SHA／Java8互換コンパイル／実Server E2E／DB照合すべて成功
- Agentの最新版自動追従、Windows X270実ECU・電源断・HTTP外部TLS／LLM/MCPは未検証。旧PoCのデータ欠損問題は未解決
- [Pinned fixture運用書](../tests/e2e/agent_v1_snapshot/README.md)

## [1.2-B] Phase 1.2-B（2026-10-13）

### Added
- Server–Agent wire v1のOpenAPIとFastAPIの7 API／トップレベル必須フィールド／パラメーター値の定義を機械照合するテスト
- 実レスポンスをJSON Schemaで検証し、契約の変更漏れを検出

### Fixed
- 状態報告のoptional ECU状態／通信エラー数を保存できるようにし、取得Hz・観測時刻の検証を強化
- 不正なプロトコルmajor版は422ではなく426を返す

### Verification
- [PR #17](https://github.com/zawa356/RomRaiderServer/pull/17)／[Product CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38334888281)：**48件PASS**、Docker起動成功。[PoC CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38334888242)を実行。Agent接続、実ECU試験、本番CDは未実施

## [1.2-A] Phase 1.2-A（2026-10-13）

### Fixed
- PostgreSQL接続失敗／commit確認不能な場合は機密情報を含まない`503 STORAGE_UNAVAILABLE`と再送可能フラグを返す

### Tested
- PostgreSQLトリガーによる実DBトランザクション途中失敗の原子的rollback
- commit後HTTP応答喪失の模擬とrecord ID不変の冪等再送
- 複数バッチの並列同一payload・衝突payloadにおける保存一意性とACK数
- 古い端末状態が新しい状態を上書きしないこと
- 検証はsynthetic CIの範囲。実ECU／Agent現車動作は未検証

### Verification
- [PR #16](https://github.com/zawa356/RomRaiderServer/pull/16)／[Product CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38334387914)：**34件PASS**。 [PoC CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38334387951)：全ジョブPASS

## [1.1-D] Phase 1.1-D（2026-10-13）

### Added
- `0003_commands`で計測タスク・計画版・承認範囲・操作台帳・レポート履歴・再照合履歴を追加
- Server–Agent v1のclaim／report／reconcile API。操作要求発行APIは**追加しない**
- 操作配送の期限、最新版照合、承認失効、配送lease、ID冪等、未知状態の保全
- SQLite/実車なしのPostgreSQL合成fixture＋GitHub Actions契約試験

### Safety
- `ROMLOGGER_ENABLE_COMMAND_CLAIM=true`を明示しない限り一切配信しない
- enabledでも`suspend_ai_changes`のみ（apply_measurement_plan等は無効）
- lease期限切れは実行済みかもしれないため`unknown`扱い。勝手に新IDへ再配送しない
- 実行成功とされる`verified`はAgentの状態報告だけから取得。サーバー側で推定しない

### Verification
- [PR #15](https://github.com/zawa356/RomRaiderServer/pull/15)／[Product CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38330361959)：**28件PASS**、Docker起動成功。 [PoC CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38330362074)：2ジョブPASS。実車試験・実装済みAgentへの適用は未実施\n- 追加修正：承認取消／計画新版でのlease再取得拒否、不明ローカル台帳時のclaim拒否、過去reported_atの拒否、API本文上限

## [1.1-C] Phase 1.1-C（2026-10-13）\n\n### Added\n- Alembic `0002_capabilities`：不変なLogger/ECU Capability Snapshotとparameter availability索引\n- 端末認証付き`PUT /api/agent/v1/capability-snapshots/{snapshot_id}`の登録・再送冪等・衝突拒否\n- 保存時の能力状態`defined/possibly_supported/verified_readable/unsupported/unknown`の区別\n- Synthetic PostgreSQL結合試験（実ECUからの能力検出は未実施）\n\n### Verification\n- [PR #14](https://github.com/zawa356/RomRaiderServer/pull/14)／[Product CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38329257391)：14件PASS、DB migration・Docker起動成功。[PoC CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38329257275)も成功\n\n## [1.1-B] Phase 1.1-B（2026-10-13）\n\n### Added\n- `python -m product_v1.credentials status/rotate/revoke --device-id ...` ローカル管理CLI\n- トークンの即時差替え、恒久失効と二重失効の冪等処理\n- 実DB＋FastAPIによる資格情報ライフサイクル試験\n\n### Security\n- ローテーション後の旧トークンをAPI認証に使用不可とする。生トークンはDB保存しない\n- 他Deviceのトークンや過去のTelemetry原本に影響しない\n- 本番MCPに資格情報管理操作は公開しない\n\n### Verification\n- [PR #13](https://github.com/zawa356/RomRaiderServer/pull/13)／[Product CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38328824590)：**11件PASS**、Dockerスモーク成功。[PoC CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38328824542)成功\n\n## [1.1-A] Phase 1.1-A（2026-10-13）

### Added
- Alembicの`0001_initial`として製品用PostgreSQL schemaを管理
- `python -m product_v1.migrate upgrade/current/history/check` CLI
- Docker Compose専用のmigrationサービス、migration完了後のAPI起動
- GitHub Actionsのmigration upgrade再実行・版照合テスト

### Changed
- API・端末登録CLI起動時のDB DDLを廃止。migrationを**明示的に実行**
- DB版が未導入／不一致の場合、API起動はfail-closed

### Safety
- 既存PoCのtableを変更しない。未管理のv1 tableが存在する場合は自動採用しない
- 原本削除の危険がある自動downgradeは禁止

### Verification
- [PR #12](https://github.com/zawa356/RomRaiderServer/pull/12)／[Product v1 CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38328488513)：9テスト合格、Migration 2回、Docker起動・CLI動作合格\n- [Legacy PoC CI](https://github.com/zawa356/RomRaiderServer/actions/runs/38328488536)：supervisor／Compose・MCP全ジョブ成功

## [1.0.0-initial] Phase 1.0（2026-10-13）

- [PR #5](https://github.com/zawa356/RomRaiderServer/pull/5)：atomic ingest／replay／device認証／Docker及びPostgreSQL CI
- [PR #11](https://github.com/zawa356/RomRaiderServer/pull/11)：旧PoCのDB起動時競合とCI readiness修正
