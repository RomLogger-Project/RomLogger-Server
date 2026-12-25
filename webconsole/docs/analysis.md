# 解析機能（W2-A：比較・分布・散布図・データ品質・プリセット保存）

所有：W2-A（`frontend/src/features/analysis/`、`backend/romlogger_web/routes/analysis.py`、`backend/romlogger_web/queries/{series,analysis,pairing,quality}.py`）。
既存の時系列 API（`/series`）は [api.md](api.md) を参照。ここでは W2-A で追加した API と規則を記録します。

## 1. 共通の規則

- **実測と合成は混ぜない**：すべて `data=real|synthetic` の一方だけ（`all` なし）。
- **単位は換算しない**：同じパラメーターでもプロファイル改訂で単位が異なれば単位ごとに別行（`notes` に `unit_conflict:<id>`）。散布図は 1 軸 1 単位で、異なる単位の対象は `missing_reason=unit_conflict`。
- **欠測は埋めない**：統計・ヒストグラムは原本の値だけ。欠測数は別記（プロファイルがその項目を宣言している観測で値がないもの）。
- **緯度・経度は扱わない**（`position_not_allowed`）。走行履歴の画面で扱います。
- 故障・安全性の判定はしません。「点検」（§8）は公開の目安から外れた値を示すもので、原因は断定しません。差・相関・品質指標は記録の状態の説明です。

## 2. targets（比較対象）

`targets` はカンマ区切りで最大 4 件。重複は 422。

| 形式 | 意味 |
| --- | --- |
| `run:<uuid>` | run 全体（その run の観測の最初〜最後）。車両の run でなければ 404 |
| `day:YYYY-MM-DD` | 表示 TZ（`tz`、既定 `WEB_DISPLAY_TZ`）の暦日 `[00:00, 翌00:00)` |
| `range:<ISO>/<ISO>` | 明示範囲（タイムゾーン必須、最大 `series_max_span_hours`） |

対象ごとに別々に集計し、合算しません。応答の `targets[]` に `key`（要求の文字列）・`kind`・`label`・`run_id`・`window` を返します。

## 3. API（すべて GET、読み取りのみ）

### `/api/vehicles/{vid}/analysis/compare?targets=&parameter_ids=&data=&tz=`
項目（最大 `series_max_params`）× 対象の統計。`rows[]` は（項目, 単位）ごと、`by_target[]` に `stats`：`count, missing_count, missing_ratio, min, max, mean, stddev, p05, p25, median, p75, p95, first, last`。`missing_reason`：`not_defined`（その対象のプロファイルに無い）・`no_values_in_range`・`empty_target`（観測のない run）。

### `/api/vehicles/{vid}/analysis/histogram?targets=&parameter_id=&bins=&data=&tz=`
`bins` 1〜200（既定 40）。`groups[]` は単位ごと。**区間の端（`edges`）は同じ単位の全対象で共通**（全対象の最小〜最大を等幅分割）。値が一定なら 1 区間。`by_target[].counts` は原本の値の件数（最大値は最後の区間に含める）。

### `/api/vehicles/{vid}/analysis/pairs?targets=&x=&y=&tolerance_ms=&data=&tz=`
散布図用の組。**時刻合わせの規則（`pairing=nearest_within_tolerance_same_run`）**：x の各サンプルについて、同じ run の y のうち `captured_at` が最も近いサンプルを、差が `tolerance_ms`（0〜5000、既定 250）以内のときだけ組にする。等距離なら早い方。補間・直前値保持はしない。

- `paired`・`unpaired_x`（許容差内の y がない x）・`y_used`・`y_reused`（同じ y が複数の x と組になった数。y が低頻度のとき起きる）・`dt_abs_ms {median,max}` を返す。
- 同じ記録の ECU 項目どうしは時刻差 0。ECU と GNSS/IMU は別の時計なので許容差の選び方で組の数が変わる（画面に規則と件数を表示）。
- 1 項目あたり原本 200,000 件を超えると 422 `range_too_large`。返す点は対象ごとに最大 5,000（等間隔の間引き、`sampled`・`stride`）。
- `x == y` は 422。

### `/api/vehicles/{vid}/analysis/quality?targets=&data=&tz=`
`by_target[].streams[]`（sensor_kind ごと：ecu / gnss / imu）：

| キー | 定義 |
| --- | --- |
| `period_s {median,p95,max}`・`rate_hz` | 同じ run・同じセグメント内で連続する観測の間隔（run/セグメントの境目は間隔に数えない）。`rate_hz = 1/median` |
| `gap_threshold_s`・`gap_intervals`・`gap_seconds` | 中央値 × 3（最低 0.5 秒）を超える間隔を「途切れ」とし、回数と合計秒 |
| `continuity` | 途切れ以外の時間 ÷ その系列自身の記録時間 |
| `coverage` | 途切れ以外の時間 ÷ 対象の時間幅（run なら run 全体、day なら 24 時間） |
| `delay_s {median,p95,max,min,negative,count}` | `received_at − captured_at`。端末時計のずれを含む。負の値は `negative` に件数 |
| `same_time_intervals` | 間隔 0 の数 |

`parameters[]`：（項目, 単位）ごとの `declared`（宣言した観測数）・`present`・`missing`・`missing_ratio`（欠測率の高い順）。`markers[]`：gap/event を `kind`・`event_type` ごとに件数（区分不明 `unknown_class` を含む、上限 5,000 件で `markers_truncated`）。規則は `rules` にも返します。

## 4. 画面（`/analysis` 配下、URL に状態を保持）

| ルート | 内容 | クエリ |
| --- | --- | --- |
| `/analysis` | 点検。`run` がなければ最新の記録を開く | `run` |
| `/analysis/series` | 時系列。`params`・`preset`・`from` の付いた以前の `/analysis` へのリンクはここへ移す | `run, from, to, params, preset, basis` |
| `/analysis/compare` | 比較・統計（対象を行、指標を列。中央値・平均・95% 点は 1 番目の対象との差）。経過時間で重ねる表示（各対象の開始を 0 にずらすだけ、補間なし） | `targets, params, overlay=1` |
| `/analysis/distribution` | ヒストグラム（件数／対象ごとの割合）と散布図（許容差を指定） | `targets, h, bins, hmode, x, y, tol` |
| `/analysis/quality` | データ品質 | `targets` |

タブを移ると `targets`（点検と時系列は `run`）を引き継ぎます。

### プリセット保存（localStorage）
キー `romlogger-web:analysis:presets:v1`、最大 30 件、名前 40 文字。保存するのは項目 ID（と散布図の x/y・許容差）だけで、データ値は保存しません。同じ名前は上書き。壊れた項目は読み込み時に捨てます。適用時、その対象に無い ID は「未取得」と表示し補完しません。

## 5. 機能追加の手順（解析内）

1. 集計は `queries/<name>.py`（`analysis.Target`・`unit_groups`・`scope_sql` を使う）。route は `routes/analysis.py` に追加し、`parse_targets` で対象を受ける。
2. 画面は `features/analysis/<Name>Page.vue` を作り、`features/analysis/index.ts` の children に 1 行、`AnalysisTabs.vue` の `VIEWS` に 1 行。
3. API 型とクライアントは `features/analysis/analysisApi.ts`（shared/ を変えない）。
4. 試験：`backend/tests/test_analysis.py`（PG16）・`test_analysis_unit.py`、`frontend/src/features/analysis/analysis.test.ts`、`frontend/e2e/analysis.spec.ts`。

## 6. 既知の制限・後続候補

- 品質の「系列」は sensor_kind 単位で、day 対象では周期の異なる run が 1 系列に入ります（中央値・p95 に表れる）。run ごとの内訳は run 対象で確認。
- 散布図の対象は run 内の組だけ（run をまたぐ組は作らない）。
- 単位換算・回帰直線・相関係数は未実装（換算は意図的に行わない）。
- 解析の上限値（targets 4、ペア 200,000 件、散布図 5,000 点）は `queries/` の定数。設定化が必要なら統括の `config.py` へ移す。

## 7. 性能測定（2026-12-21、W2-A、クラウドセッションのローカル PG16）

条件：`tools/synthdb.py create --bulk-hours 6`（合成 6 時間 run：ECU 8 Hz×12 項目、IMU 20 Hz×6、GNSS 1 Hz×6。観測 626,400 件・値 約 516 万件）、`romlogger_web` ロール（statement_timeout 5 s）、`TestClient` から 1 要求ずつ。単一環境・1 回測定の目安です（Lab 未測定）。

| 要求（target = その 6 時間 run） | 時間 |
| --- | --- |
| compare 3 項目 / 8 項目 | 1.1 s / 2.9 s |
| histogram P8（40 区間） | 1.6 s |
| pairs P8×P25（同一記録）/ P8×gnss.speed | 1.9 s / 1.3 s |
| pairs imu.accel_x×P8（合計 40 万件超） | 422 `range_too_large`（1.1 s で拒否） |
| quality（run / 暦日） | 2.5 s / 2.1 s |

- 1 文の最長は quality の IMU 系列（約 0.9 s）。24 時間の同密度データでは約 4 倍の見込みで、5 秒に近づきます。超えた場合は既存の 504 `db_timeout`（固定文言）になります。run 単位の対象を推奨。
- 独立レビュー（2026-12-21）を受けて：run 対象にも `series_max_span_hours` を適用、統計の欠測数を 1 回の走査（LEFT JOIN）に統合、品質の周期計算を系列ごとの文に分割、ペアの取得を `LIMIT 上限+1` の 1 回にし要求全体で 40 万件の上限、重ね表示を応答の区分で取得し古い応答を捨てる、空の run を `empty_target` と表示。
- `/series` の読み取り（2026-12-25）：項目ごとに3文だったものを、全項目まとめて最大3文（記録の件数、区間の集計、件数の少ない項目の原本）にした。本番の79分の記録では1項目に約2.2秒かかり、項目の数だけ増えていた。集計は並べ替えを使わず（`min/max(ARRAY[値, 時刻])`）、文は prepare しない（件数や項目数を見ない実行計画になり、2〜3倍遅くなるため）。同じ記録の4項目は、計算上の約9秒から約3.0秒（SQL を直接測った値）。間引きの区間は、表示する全項目で共通。
- 時系列のグラフ（2026-12-25、オーナーの指示）：欠測・イベントの縦線と文字をやめ、5秒を超えてデータがない範囲を灰色にする。重ねる表示では、表示中のどの項目にもデータがない範囲だけ。欠測とイベントの一覧は記録の詳細にある。

## 8. 点検（2026-12-25）

`GET /api/vehicles/{vid}/analysis/checks?run_id=&data=`。規則・目安・応答は [drive_checks_v1](../../docs/interfaces/drive_checks_v1.md)。応答に `run_id`・`data`・`window`（記録の開始・終了）を加える。

- 画面の順は、オーナーが了承した見本のとおり：確認が必要な項目（文、値、根拠のグラフ）→ 点検した項目（目安の範囲と最小〜最大）→ 判定できなかった項目 → 正しく読み取れていない値 → 走行の流れ。
- 判定はサーバーだけが行い、画面は `checkText.ts` で言葉にする。文言は `src/locales/`。
- グラフ（`checkChart.ts`）は、灰色が目安の範囲、赤が外れた値。全開のときだけ見る項目は、外れと数えた時間だけ赤にする。
- グラフのデータは既存の `/series` から1つずつ順に読む（`queue.ts`。DB 接続の上限が5のため）。
