# 走行の点検 v1（外れ値の検出）

| 項目 | 内容 |
| --- | --- |
| 状態 | 2026-12-25 実装（Draft PR）。オーナーの指示：AI の推測ではなく、サーバー側で外れ値を検出する |
| 実装 | `product_v1/read_model/drive_checks.py`（MCP）と、同じ内容の `webconsole/backend/romlogger_web/drive_checks.py`（Web）。別のイメージ・別の DB ロールで動くため2つ置く。片方だけ変えると試験が失敗する |
| 入口 | MCP `check_drive`、Web `GET /api/vehicles/{vid}/analysis/checks?run_id=`、画面「解析 → 点検」 |
| 試験 | `tests/test_product_v1_drive_checks.py`、`webconsole/backend/tests/test_analysis.py`、`webconsole/frontend/src/features/analysis/check.test.ts` |

1回の記録（run）を、公開されている目安の範囲と走行条件に当てはめる。AI も学習したモデルも使わない。同じ記録には常に同じ結果を返す。記録は変更しない。

## 1. 目安

| `check` | 項目名（計測項目の名前で判別） | 目安 | 条件 |
| --- | --- | --- | --- |
| `iam` | IAM | 1.0 以上 | 常時 |
| `knock` | Feedback Knock Correction / Knock Correction | −2.8° 以上 | 常時 |
| `fine_knock` | Fine Learning Knock Correction | −2.8° 以上 | 常時 |
| `af_correction` | A/F Correction #1 | ±20 % | 常時 |
| `af_learning` | A/F Learning #1（A〜D の保存値は除く） | ±10 % | 常時 |
| `coolant` | Coolant Temperature | 102 ℃ 以下（215 °F 以下） | 常時 |
| `boost_error` | Boost Error | ±10.3 kPa（±1.5 psi） | スロットルかアクセルが 90 % 以上になって1秒後から |

- 出典は COBB Tuning が米国仕様の Subaru 向けに公開している説明。**日本仕様の車に合うかは確認していない。**
- 出典には、アイドリング中のノック補正は 0、アイドリング中と高負荷での空燃比補正は ±10 % という、より狭い目安もある。走行状態の分け方を決めていないので、使っていない。
- 電圧は、根拠にできる目安を確認できていないので点検しない。
- `Knock Correction Advance` は別の項目なので `knock` に使わない。
- 車ごとの目安の変更と、過去の同じ条件との比較は未実装。

## 2. 判定

| `level` | 意味 |
| --- | --- |
| `ok` | 目安の範囲内 |
| `note` | 外れたが短い |
| `attention` | 確認が必要。`findings` に入る |

- 2秒以内の間隔で外れた値は1回と数える。項目が多いと、端末は IAM・水温などを間引いて読む。外れた値が続いている間は、その計測区間でのふだんの読み取り間隔の3倍まで（2秒未満にはしない）空いても、続いているとみなす。
- IAM：目安を下回れば `attention`。0.05 以上の低下があれば `kind=fell`（いつ、いくつから、いくつへ）、なければ `low`。
- ノック補正：3回以上、または目安の2倍（−5.6°）以下、または IAM の低下の前60秒以内なら `attention`。すべて IAM の低下の前後60秒以内なら、低下の `related` にまとめ、別の項目にしない。
- 過給圧：1秒以上続けば `attention`。ほか：5秒以上続けば `attention`。
- 数値（2秒・3回・5秒など）は、この実装で決めたもので、出典にはない。

### 判定しない場合（`not_judged`）

`not_measured`（計測していない）、`unknown_unit`、`unusable_readings`（正しく読めた値が半分未満）、`no_throttle`、`no_full_throttle`（全開が1秒以上続く場面がない）、`too_short`（10秒未満か3件未満で、外れもない）。計測していない項目を「範囲内」とはしない。

### 正しく読み取れていない値（`wrong_readings`）

ECU の応答を読み損ねると、255 や −40 ℃ のようなありえない値が入る。項目ごとの物理的な範囲を超えた値があれば、**同じ観測のほかの値も判定に使わず**、件数・例・時刻を別に返す。点検しない吸気温（−39〜150 ℃）と車速（254 km/h まで）も、読み損ねを見つけるために見る。スロットル 100 % のように、読み損ねた値がありえる値と重なる項目があるため。マニホールド絶対圧の 255 kPa は、過給圧の高い車では実際に出うるので使わない。記録・統計・グラフ・エクスポートからは除かない。範囲内の誤った値は見分けられない。

## 3. 結果

| キー | 内容 |
| --- | --- |
| `findings[]` | `check, kind(fell/low/outside), from, to, worst, limit{min,max}, unit, related[], evidence{from,to,parameter_ids}`。`fell` は `fall{at,before,after}`、IAM は `last, recovered`、`outside` は `episode_count, longest_seconds` |
| `checks[]` | 判定できた全項目：`check, level, parameter_ids, name, unit, limit, condition, readings, min, max, episode_count, longest_seconds, episodes[]`（大きい順に10回まで、時刻順に並べる） |
| `not_judged[]`・`wrong_readings[]` | §2 |
| `parameters` | 点検に使った項目 ID と役割（`rpm`・`boost`・`throttle`・`pedal`・`battery`・`intake_temp`・`speed` を含む） |
| `truncated` | 元の記録を読む10秒区間が180を超え、残りを10秒ごとの最小・最大だけで判定した |

MCP はこれに `run`（ID・開始・終了・合成か）と `notes` を加える。`run_id` を省くと最新の run。位置情報は読まない。

## 4. 仕組みと性能

`v1_value_buckets`（10秒ごとの最小・最大、[read_model_v1 §8](read_model_v1.md)）で範囲内と分かる区間は元の記録を読まない。分からない区間だけ読み、値は `v1_records` の受信内容から取り出す。結果は保存せず、その都度計算する。

合成データの 84分の記録（約14.6万記録、外れなし）で約70 ms（クラウドセッションの PG16）。本番の3つの記録（2026-12-26、値を `v1_values` から読む版）は 18分で0.2〜0.3秒、61分で0.9〜1.5秒、外れの多い79分で約6秒。受信内容から読む版は、合成データ約106万記録で180区間を読むとき、ディスクからの読み取りが約28,300から7,800ブロックに、時間が約2.2秒から0.7秒に減り、結果は同じ（クラウドセッションの PG16、再起動直後）。

本番の79分の記録では、この版でも1回目 10.5秒、2回目以降 6.5〜7秒だった（2026-12-30）。値ごとに1行で受け取っていたのを1記録1行にし、同じ規模の合成データで2回目以降が約3.2〜3.6秒から約1.0秒になった（結果は同じ）。この変更は本番では未測定。

Web のロールは `v1_value_buckets` の読み取りが必要。更新手順は [operations.md §6.5.7](../../webconsole/docs/ops/operations.md)。
