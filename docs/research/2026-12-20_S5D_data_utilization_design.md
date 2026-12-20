# S5-D データ活用の次期課題 — 設計メモ

| 項目 | 内容 |
| --- | --- |
| 指示書 | [2026-12-20_S5_production_readiness.md](../instructions/2026-12-20_S5_production_readiness.md) §2 S5-D |
| 状態 | 設計・Issue案のみ（2026-12-20）。**実装なし**。Issue は未起票（下書きは [Issue案](2026-12-20_S5D_issue_drafts.md)） |
| 基準 | Server：統合ブランチ `sprint/server-s5-readiness` `96601fe`（＝PR #88 HEAD `84ae580` 起点、main `a38ec19`）。Android：main `a71e9f7`、統合候補 PR #21 HEAD `887654a`（未マージ。未マージの内容は確定仕様として扱わない） |
| 区分 | 「コード調査」＝上記SHAのソースを読んで確認した事実。「提案」＝本メモの設計案（未決定）。「要判断」＝オーナー判断が必要 |

本書は、運転中・帰宅後の使い方、IMU取付姿勢が未確定の間の扱い、GPS（GNSS）とECUの時系列整合、表示プリセット配信の4点について、後続Issueの前提を整理する。本Sprintでは新しい分析エンジン・モデル・API・DB変更を作らない。

## 1. 現状の事実（コード調査）

| # | 対象 | 事実 | 出典 |
| --- | --- | --- | --- |
| F1 | 参照MCP | 参照ツールは `list_vehicles` / `get_vehicle_status` / `list_parameters` / `list_measurement_runs` / `query_telemetry` / `get_telemetry_stats`（＋計画系 draft/status）。統計は count/min/max/mean のみ、ダウンサンプリング・分位点・走行区間（drive session）・anchor・`where` は未対応 | `product_mcp/server.py`、[read_model_v1 §7](../interfaces/read_model_v1.md) |
| F2 | 欠測・合成の区別 | 合成は既定除外（`include_synthetic`）、欠測は `not_measured` / `not_in_profile` / `no_data`、鮮度は `age_seconds`・`stale`。値を0や補間で埋めない | [read_model_v1 §2](../interfaces/read_model_v1.md) |
| F3 | 位置情報 | `gnss.latitude` / `gnss.longitude` は他の項目と同じく返る。`get_vehicle_status` の `parameter_ids=[]`（自動選択）は直近200観測に現れた項目を選ぶため、GNSS実測がある車両では**生座標が自動で応答に入る**。位置を除外・粗くする仕組みはない（エラー・ログ・cursor には入れない規則のみ） | `product_v1/read_model/`、[wire §4.5](../interfaces/server_agent_wire_v1.md) |
| F4 | IMUの座標系 | `imu.accel_*` は Android 端末本体座標系の生加速度で**重力込み**（TYPE_ACCELEROMETER）、`imu.gyro_*` は rad/s。車両座標変換・横G・姿勢推定は「後続」 | `product_v1/sensors.py`、Android `AndroidImuSource.kt` |
| F5 | Androidの表示 | 内蔵プリセット `driving` は `imu.accel_x/y` を「加速度X/Y」（端末軸のまま、±15 m/s²）として表示する。「横G」とは表示していない | Android #21 `BuiltInDisplayPresets.kt` |
| F6 | 時刻の基準（Android） | ECU：SSMポーリング開始時のシステム時計（`System.currentTimeMillis()`、複数チャンクの読取りにまたがる）。IMU：`SensorEvent.timestamp`（elapsedRealtime基準）を受信時点のシステム時計で換算。GNSS：`Location.getTime()`（**GNSSの測位時刻**）。つまり同じ端末内でも GNSS だけ別の時計を使う | Android `SsmReader.kt` / `AndroidImuSource.kt` / `AndroidGnssSource.kt` |
| F7 | 時刻の基準（契約） | `captured_at` は端末上の取得時刻。Serverは補正・同時刻化しない。端末時計とGNSS時刻の差補正は対象外。鮮度は Server 時刻との差で、端末時計が進めば age は負になりうる | [wire §4.5](../interfaces/server_agent_wire_v1.md)、[read_model_v1 §2](../interfaces/read_model_v1.md) |
| F8 | run の分かれ方 | Android は ECU・GNSS・IMU を**同じ run の別 segment**で送る（sequence は run 全体で共通）。Windows Agent（ECU）と Android（GNSS/IMU）を併用すると run が別になり、同一車両の時刻でしか関連付けられない | Android `docs/progress/S2-B-sensor-wire.md`、wire §4.5 |
| F9 | 表示プリセット | Android は宣言JSON（`schemaVersion:1`、`presetId`/`version`/`widgets[]`、style は ANALOG/DIGITAL/BAR）を持つ。Server に表示設定の契約はない。Android の `RemoteDisplayPresetReceiver` はフラグOFFの受け口のみで、期限・対象端末/車両・重複指示の検査は「契約と同時に追加」と記録されている | Android `DisplayPreset.kt`、`docs/progress/S2-D.md`、Server [measurement_plan_v1](../interfaces/measurement_plan_v1.md) 末尾、Issue #76 |
| F10 | 配送路 | Server の端末向けコマンドで配送できる action は `suspend_ai_changes` のみ（計測計画は模擬端末に限り別経路） | `product_v1/commands.py`、[measurement_plan_v1](../interfaces/measurement_plan_v1.md) |

## 2. 利用経路の整理

### 2.1 運転中（主経路：最新値＋短期統計＋鮮度）

前提：運転者は画面を見ない（NFR-001）。ChatGPT の通常チャット／音声から MCP を呼ぶ。音声/Live の可否は S5-C で確認中で、非対応なら通常チャット（同乗者・停車時）に限る。

| 項目 | 提案 |
| --- | --- |
| 使うツール | `get_vehicle_status` を1回。`parameter_ids` は**明示指定**（自動選択に頼らない。F3）。`window_seconds` は 10〜60、`stale_after_seconds` は既定10秒 |
| 返答で必ず言うこと | 値＋単位、鮮度（何秒前か／古いか）、合成なら合成である旨。`stale=true` の値は「現在値」と言わない。`no_data`/`not_measured` は「取れていない」と言い、0 と言わない |
| 返答で言わないこと | 生座標、地名・住所への変換結果。異なる項目の最新値を「同時刻の値」として結び付けること（record_id が異なる。F1/F2） |
| 呼出し量 | 1回の質問で1〜2ツール。`query_telemetry` の全ページ取得は運転中に行わない（応答サイズ・待ち時間）。MCP応答は現在約2.1倍の実HTTPサイズになる（S5-B で記録中）ため、項目数は10程度までを目安にする |
| 推奨する項目セット（例） | 通常：エンジン回転数・車速・水温・ブースト・ノック補正・IAM、＋`gnss.speed`（位置ではない）。項目IDは車両の `list_parameters` で確認してから使う（ECU側IDは Agent/Android の profile に依存） |
| AIの計測変更 | 運転中に提案はしてよいが、`submit_plan_draft` は draft 保存のみ。承認・適用は停車時の人間操作（既存ゲートのまま） |

### 2.2 帰宅後（主経路：過去run・時系列・統計）

| 手順 | ツール | 注意 |
| --- | --- | --- |
| ① 走行を選ぶ | `list_measurement_runs`（期間指定） | Windows Agent と Android を併用した日は run が別。時刻の重なりで対応付ける（§4） |
| ② 全体像 | `get_telemetry_stats`（run_ids 指定） | 単位ごとに別グループ。count が少ない項目は取得周期・欠測を疑う |
| ③ 詳細 | `query_telemetry`（項目を絞り、cursor で全ページ） | 間引きなし。長い run は件数が多いので、必要区間を `from`/`to` で切ってから読む |
| ④ 結論の記録 | 現状は会話内のみ | `save_analysis_record` は未実装（mcp.md の設計のみ） |

不足（後続候補）：走行区間（エンジン始動〜停止）単位の一覧、時間ビン集計（ダウンサンプリング）と分位点、別センサーとの時刻整合読み出し（§4）、解析記録の保存。→ [Issue案 D-4・D-6](2026-12-20_S5D_issue_drafts.md)

### 2.3 実測・合成・欠測の区別（両経路共通の維持事項）

既存の区別（F2）は変えない。後続で派生値（車両基準G、整合済み時系列など）を足す場合も、次を必須とする。

- 派生値は原本を書き換えず、読出し時に計算する。結果に「派生」と、根拠（キャリブレーションID・整合方法・許容差）を付ける。
- 原本が合成なら派生値も合成。実測と合成を混ぜて1つの派生値にしない。
- 欠測を補間で埋めた値は既定で返さない。補間を許す場合は明示引数とし、値ごとに `interpolated` を付ける。

### 2.4 位置情報の扱い（提案・要判断）

GNSS実測データを ChatGPT に渡すことは、外部サービスへ位置履歴を送ることになる。現状の参照層は認可された reader に生座標を返す（F3）。実データを付与する前に、次の方針をオーナーが決める必要がある。

| 段階 | 返すもの | 既定 |
| --- | --- | --- |
| L0 | 位置を返さない（速度・方位・精度・高度差は返す） | **提案：MCPの既定** |
| L1 | 位置から計算した非特定値（走行距離、区間の速度分布など） | 後続の派生ツールで提供 |
| L2 | 生座標 | 明示引数（例：`include_position=true`）かつ呼出しごと。自動選択には入れない |

あわせて検討する点：自宅周辺など指定範囲の座標を常に伏せる（ジオフェンスによるマスク）、L2 を MCP の別 scope に分ける、Android 側の GNSS送信 ON/OFF（Android S3 で実装予定）との関係。→ [Issue案 D-1](2026-12-20_S5D_issue_drafts.md)

## 3. IMU取付姿勢が未確定の間の扱い

### 3.1 当面の規則（本Sprintから適用できる運用ルール）

1. `imu.accel_*` / `imu.gyro_*` を「横G」「前後G」「ヨーレート」と呼ばない。AIの回答・表示とも「端末X/Y/Z軸の加速度（重力込み）」と言う。
2. 停車中でも重力成分により、どれかの軸（または合成値）が約 9.8 m/s² を示すのが正常である。これを「加速している」と解釈しない。
3. 端末の取付が変わると軸の意味が変わる。取付状態を記録していない期間のデータは、端末軸のままでしか比較しない。
4. Android の内蔵プリセット `driving` の「加速度X/Y」は端末軸の表示であり、現状のままでよい（F5）。ラベルを「横G」に変える変更は §3.2 の確定まで行わない。

### 3.2 車両基準Gの算出（後続の設計案）

| 要素 | 提案 |
| --- | --- |
| 取付キャリブレーション | 端末×車両ごとの記録（版つき、有効期間 `valid_from`/`valid_to`、状態 draft/confirmed）。内容は端末座標→車両座標（前・左・上）の回転（回転行列またはクォータニオン）、推定方法、品質指標 |
| 推定手順 | ① 平坦な場所で停車して数十秒記録 → 重力方向から上下軸（ロール・ピッチ）を決める。② 直進で加速・減速（ECU車速または `gnss.speed` が変化し、`gyro` の旋回成分が小さい区間）→ 前後軸を決める。③ 左右の旋回で符号を確認（`gnss.bearing` の変化方向と角速度の符号が一致するか） |
| 確定 | 推定結果は draft。オーナーが確認して confirmed にする（AIは draft を作るまで）。confirmed 以外では車両基準Gを返さない |
| 算出 | 読出し時に原本×回転で計算し、重力成分を除いた値を返す。応答に `calibration_id`・品質・「派生値」を付ける。原本は変更しない |
| 取付変化の検出 | 停車中の重力ベクトルの向きが確定時から一定角度以上ずれたら警告し、以後の派生値を止める（閾値は実データで決める） |
| 前提確認 | X10 は車載固定の想定だが、取付位置・向きは未確認。Beam Pro など持ち運ぶ端末は毎回取付が変わりうるため、車両基準Gの対象外とするか毎回キャリブレーションが必要 |

本Sprintではモデル・推定コードを作らない。合成データ（既知の回転を掛けた IMU 値）で推定・検証できるよう、受入条件をIssue案に入れる。→ [Issue案 D-2](2026-12-20_S5D_issue_drafts.md)

## 4. GPS（GNSS）とECUの時系列整合

### 4.1 ずれの要因

| 要因 | 内容 | 大きさの目安 |
| --- | --- | --- |
| 時計の基準の違い | 同じ Android 内でも GNSS は測位時刻、ECU/IMU はシステム時計（F6）。システム時計の誤差がそのまま GNSS とのずれになる | NTP同期済みなら通常1秒未満。未同期・オフライン継続では拡大しうる（推測、実測なし） |
| システム時計の段差 | NTP 補正でシステム時計が跳ぶと、ECU と IMU の `captured_at` が段差を持つ（IMU は受信時点の時計で換算するため） | 補正量次第 |
| ECU のポーリング遅延 | `captured_at` はポーリング開始時刻で、複数チャンクを順に読むため後半の項目ほど実際の取得が遅い。K-Line は項目数で周期が延びる | 数十〜数百ms（項目数依存、推測） |
| GNSS の測位遅延 | 端末内の測位計算・配信の遅れ。速度は平滑化されていることがある | 端末依存（未測定） |
| 周期の違い | ECU 数Hz、GNSS 1Hz、IMU 20Hz（初期値） | — |
| 端末をまたぐ併用 | Windows Agent（ECU）と Android（GNSS/IMU）は時計も run も別（F8） | Windows の時刻同期状態次第 |

### 4.2 方針

1. `captured_at` は書き換えない（F7 を維持）。整合は読出し時の派生処理とする。
2. 補間は既定にしない。基準となる系列（例：ECU の行）の各時刻に対し、他系列の「直前の観測」を許容差内で対応付ける（as-of 結合）。対応した観測との時間差 `delta_ms` を値ごとに返す。許容差外は `no_match`。
3. 端末内の時計を揃える：Android で GNSS も ECU/IMU と同じ基準（`Location.getElapsedRealtimeNanos()` をシステム時計で換算）にするか、現状の測位時刻のまま端末時計との差を定期的に記録するかを決める（要判断）。提案は「全センサーを端末時計に揃え、GNSS時刻との差は品質情報として定期イベントで送る」。理由：wire の `captured_at`＝端末上の取得時刻という定義と一致し、同じ run 内の比較が単純になる。
4. 時計品質イベント（提案）：Android が一定間隔で `{システム時計, elapsedRealtime, 直近GNSS測位時刻とその elapsedRealtime}` を event として送る。Server はこれで run ごとの端末時計とGNSS時刻の差を推定でき、併用時の端末間ずれも推定材料になる。wire v1 への任意 event 追加（後方互換）として設計する。
5. 端末をまたぐずれの推定：ECU 車速と `gnss.speed` の相互相関から遅れを推定する機能は「推定値と信頼度を返すだけ」とし、自動で適用しない。
6. 検証：既知のずれ（例：+300ms）を入れた合成データで、整合結果と推定値が期待どおりになることを試験する。

→ [Issue案 D-3（Android・時刻基準）／D-4（Server・整合読み出し）](2026-12-20_S5D_issue_drafts.md)

## 5. 表示プリセット配信

### 5.1 位置付け

- 表示プリセット（何を表示するか）は計測プロファイル（何を取得するか）と独立（Android 要件、Issue #76）。表示対象が未取得なら「未取得」と表示する。
- 計測計画の payload に混ぜない（[measurement_plan_v1](../interfaces/measurement_plan_v1.md) の判断を維持）。
- Server MVP の必須条件にしない（#76）。

### 5.2 設計案

| 要素 | 提案 |
| --- | --- |
| データ | 車両スコープの `display_preset_revision`（不変・版つき・内容ハッシュ）。本文は Android の schemaVersion 1 と同じ形を正本にする（`presetId`、`version`、`name`、`widgets[]`：`parameterId`、`label`、`unit`、`style`、`min`/`max`、`warnLow`/`warnHigh`、`decimals`、`staleAfterMs`、`scale`） |
| Server の検査 | JSON Schema、style の許可リスト、widget 数上限（例：12）、label 長、`parameterId` が当該車両の既知項目か GNSS/IMU 固定表にあるか、`unit` と `scale` の整合（例：m/s→km/h は 3.6）。URL・スクリプト・任意レイアウトは受け付けない |
| IMU の制限 | §3.2 の confirmed 前は「横G」等の車両基準ラベルを持つ widget を拒否する（ラベル文言の検査は簡易なものにとどめ、最終判断はレビュー） |
| 作成者 | AI は MCP で draft を保存できる（計測計画と同様、適用はしない）。人間が承認する |
| 承認（要判断） | 案A：計測計画と同じ管理CLIで承認。案B：端末上で停車中にユーザーが「適用」を押したときを承認とする。表示は車両制御に関わらないため案Bで足りる可能性が高いが、運転中の注意散漫を防ぐため「走行中は適用しない」は必須 |
| 配送 | 既存の端末コマンド経路に `apply_display_preset` action を追加するか、端末が定期的に取得するかを選ぶ。どちらも対象端末・車両・期限・重複指示を検査する（Android S2-D が「契約と同時に追加」とした項目、F9） |
| 端末での適用 | 停車中（車速0が一定時間続く等）またはユーザー操作のときだけ切替。検査失敗・未知 style は適用せず従来の表示を維持。結果を applied/rejected（理由つき）で報告 |
| 本番の既定 | 配送は既定OFF（環境変数等で有効化）。Android 側のフラグも既定OFF |

→ [Issue案 D-5](2026-12-20_S5D_issue_drafts.md)（#76 の Server 側を具体化）

## 6. 依存関係と推奨順

1. **D-1 位置情報の扱い**：実GNSSデータを ChatGPT 接続に付与する前に決める（S5-C の実データ付与は別承認のため、その承認と同時に判断するのがよい）。
2. **D-3 Android 時刻基準**：Android の実機・実車検証（S3/S4）の前に決めると、後からデータの基準が混ざらない。
3. D-2 取付キャリブレーション、D-4 整合読み出し、D-6 帰宅後解析の補助：実データが溜まってから。
4. D-5 表示プリセット配信：Android のメーターが実機で安定してから（#76）。

## 7. 本書で扱わないこと

新しい分析エンジン・機械学習モデル・地図表示・波形UI・音声基盤の実装、DB migration、MCPツールの追加、Android の変更、実車・実位置データの取得。
