# S5-D Issue案（2026-12-20 起票済み）

| 項目 | 内容 |
| --- | --- |
| 根拠 | [S5-D 設計メモ](2026-12-20_S5D_data_utilization_design.md)（§番号は同メモ） |
| 状態 | 2026-12-20 統括承認により起票済み（下表）。方針決定（D-1 の L0/L2 等）はオーナー判断として未決 |
| 起票 | D-1 [#91](https://github.com/zawa356/RomRaiderServer/issues/91)、D-2 [#92](https://github.com/zawa356/RomRaiderServer/issues/92)、D-3 [RomLogger_AndroidApp#23](https://github.com/zawa356/RomLogger_AndroidApp/issues/23)、D-4 [#93](https://github.com/zawa356/RomRaiderServer/issues/93)、D-5 [#94](https://github.com/zawa356/RomRaiderServer/issues/94)、D-6 [#95](https://github.com/zawa356/RomRaiderServer/issues/95) |
| 共通の範囲外 | ECU書込み・車両制御、実車・実位置データの取得、Server MVP（#69〜#72）の完了条件への追加 |

既存Issueとの関係：#73（Android・GPS/IMU活用）、#76（表示プロファイル）、#9（anchor・時系列検索）。重複を避け、D-2/D-3 は #73、D-5 は #76 の子として扱う案。

---

## D-1 [Server] MCPでの位置情報の扱い（自動選択からの除外・明示指定）

- 起票：#91

- ラベル案：enhancement、privacy　／ 優先：実GNSSデータを ChatGPT 接続へ付与する前に必須
- 背景：`get_vehicle_status` の自動選択（`parameter_ids=[]`）は直近に観測された項目を選ぶため、GNSS実測がある車両では生の緯度・経度が応答に入る。MCP経由の応答は外部LLMへ送られる（設計 §1 F3、§2.4）。
- 範囲：
  - [ ] 方針の決定（オーナー）：L0（位置を返さない）を既定にするか、L2（生座標）の出し方（明示引数・別scope）、ジオフェンスによるマスクの要否
  - [ ] 自動選択から `gnss.latitude`/`gnss.longitude` を除外
  - [ ] 生座標は明示指定のときだけ返す（決定に従う。必要なら別scope）
  - [ ] MCPツール説明に位置の扱いを明記
- 受入：自動選択・統計・一覧の応答に生座標が含まれないこと、明示指定時のみ返ること、エラー・ログ・cursor に座標が出ないことを合成データで試験
- 範囲外：地図表示、住所変換

## D-2 [Server/Android] IMU取付キャリブレーションと車両基準G

- 起票：#92

- ラベル案：enhancement　／ 親：#73　／ 優先：実データ蓄積後
- 背景：IMU は端末座標系・重力込み（設計 §1 F4）。取付姿勢が確定するまで横G・前後Gとして扱えない（§3.1 の運用規則）。
- 範囲：
  - [ ] 取付キャリブレーション記録の設計（端末×車両、版、有効期間、回転、推定方法、品質、draft/confirmed）
  - [ ] 推定手順（停車中の重力方向、直進加減速での前後軸、旋回での符号確認）を記録データから行う方法の設計
  - [ ] 車両基準Gを読出し時の派生値として返す設計（`calibration_id`・派生である旨を付与、原本は不変）
  - [ ] 取付変化の検出（停車中の重力ベクトルのずれ）と派生値の停止
  - [ ] X10 の実際の取付位置・向き、持ち運ぶ端末の扱いの確認（オーナー）
- 受入：既知の回転を掛けた合成IMUで推定誤差が許容内、confirmed 以外では派生値を返さないこと
- 範囲外：姿勢フュージョン（カルマンフィルタ等）、地図・走行ライン解析

## D-3 [Android] 端末内センサーの時刻基準の統一と時計品質イベント

- 起票：RomLogger_AndroidApp#23

- ラベル案：enhancement（Android リポジトリで起票する案）　／ 親：#73　／ 優先：Android 実機・実車検証の前
- 背景：同じ端末内で ECU・IMU はシステム時計、GNSS は `Location.getTime()`（測位時刻）を `captured_at` にしている（設計 §1 F6）。システム時計の誤差・段差がそのままセンサー間のずれになる。
- 範囲：
  - [ ] 方針の決定（オーナー）：全センサーを端末時計に揃える（GNSS は `getElapsedRealtimeNanos()` から換算）か、現状維持で差を記録するか。提案は前者（§4.2-3）
  - [ ] 時計品質イベントの契約案（システム時計、elapsedRealtime、直近GNSS測位時刻と対応する elapsedRealtime）を wire v1 の任意 event として Server と合意
  - [ ] ECU の `captured_at` がポーリング開始時刻であることの明記（チャンク単位の時刻を持つかは別途判断）
- 受入：時計を意図的にずらした試験で、GNSS と IMU/ECU の `captured_at` が同じ基準になること、品質イベントからずれ量を再現できること
- 範囲外：Server での自動補正

## D-4 [Server] センサー間の時刻整合読み出し（as-of 結合・ずれ推定）

- 起票：#93

- ラベル案：enhancement　／ 関連：#9　／ 優先：実データ蓄積後（D-3 の決定後が望ましい）
- 背景：ECU・GNSS・IMU は周期も時計も異なり、Windows Agent と Android の併用では run も別（設計 §4.1）。現状の参照層は単一系列の読み出しのみ。
- 範囲：
  - [ ] 基準系列の各時刻に他系列の直前観測を許容差内で対応付ける読み出し（`delta_ms` を値ごと、許容差外は `no_match`、補間は既定なし）
  - [ ] run をまたぐ（同一車両・別端末）対応付けの条件
  - [ ] ECU車速と `gnss.speed` の相互相関による遅れ推定（推定値と信頼度を返すのみ、自動適用しない）
  - [ ] MCPツールとして出すか、既存 `query_telemetry` の拡張にするかの判断
- 受入：既知のずれを入れた合成データで対応付けと推定値が期待どおり、合成と実測を混ぜないこと、応答上限・cursor の既存規則を守ること
- 範囲外：captured_at の書き換え、既定での補間

## D-5 [Server/Android] 表示プリセットの配信契約（#76 の具体化）

- 起票：#94

- ラベル案：enhancement　／ 親：#76　／ 優先：Android メーターの実機安定後。Server MVP の非ブロッカー
- 背景：Android は宣言JSON（schemaVersion 1）の表示プリセットを持つが、Server に契約がない。Android の受け口はフラグOFFで、対象・期限・重複の検査は契約と同時に追加とされている（設計 §1 F9、§5）。
- 範囲：
  - [ ] `display_preset_revision`（車両スコープ・不変・内容ハッシュ）と Server 側検査（Schema、style 許可リスト、widget 数・label 長、parameterId と単位/scale の整合、URL等の拒否）
  - [ ] AI は draft 保存まで。承認方式の決定（オーナー）：管理CLI か、端末上で停車中にユーザーが適用
  - [ ] 配送方式の決定：既存コマンド経路への `apply_display_preset` 追加か、端末からの取得か。対象端末・車両・期限・重複指示の検査
  - [ ] 端末側：停車中またはユーザー操作時のみ切替、失敗時は従来表示を維持、applied/rejected を報告
  - [ ] IMU の車両基準ラベル（横G等）は D-2 の confirmed まで拒否
  - [ ] 本番既定OFF（Server・Android 双方）
- 受入：合成データ・模擬端末で配信→適用→報告、検査失敗時の維持、走行中に切り替わらないこと
- 範囲外：自由レイアウト編集、テーマ、波形グラフ

## D-6 [Server] 帰宅後解析の補助（走行区間・時間ビン集計・分位点）

- 起票：#95

- ラベル案：enhancement　／ 関連：#9　／ 優先：実データ蓄積後、実際の使い勝手を見て
- 背景：帰宅後は過去run の把握と時系列・統計が主経路だが、統計は count/min/max/mean のみで、走行区間単位の一覧や時間ビン集計がない。長い run の全件取得は応答が大きい（設計 §1 F1、§2.2）。
- 範囲：
  - [ ] 走行区間（エンジン始動〜停止など）の定義と一覧（`list_drive_sessions` 設計との整合）
  - [ ] 時間ビン集計（ビンごとの count/min/max/mean。原本の全件到達性は維持し、間引きであることを明示）
  - [ ] 分位点（p50/p95 等）
  - [ ] 解析記録の保存（`save_analysis_record`）を先に出すかの判断
- 受入：合成データで結果が全件計算と一致、単位混在・合成除外・欠測の規則を維持、応答上限内
- 範囲外：新しい分析エンジン・モデル
