# 製品参照層 v1（S2 / #69）— 詳細境界

| 項目 | 内容 |
| --- | --- |
| 状態 | 2026-12-20 S2 実装（Draft PR、base=`sprint/server-s2-s4`、未マージ）。→ 2026-12-20 PR #88 で main に統合（`40058fd`） |
| 上位 | [共有契約 v0.2 §3](server_s2_s4_shared_contracts.md)（公開シグネチャ・結果キー・エラーの正本）、[MCP IF](mcp.md)、[検索Schema](telemetry_query_v1.schema.json)、[wire v1 §4.5](server_agent_wire_v1.md) |
| 実装 | `product_v1/read_model/`（`pg.py`＝PostgreSQL、`fixtures.py`＝`MockReadModel`、`_common.py`＝検証・上限・cursor・結果組立て） |
| 試験 | `tests/test_product_v1_read_model.py`（実PG16）、`tests/test_product_v1_read_model_mock.py`（DB不要、結果キー検査を両実装で共用） |

本書は共有契約 §3 で「S2 が決めてよい」とされた詳細（意味論の細部、上限の実値、SQL方針、既知の制約）を記録する。公開シグネチャと結果キーは共有契約が正本で、本書はそれを変えない。

## 1. 呼出し方

```python
from product_v1.read_model import query_telemetry, ReadError, MockReadModel
result = query_telemetry(principal, vehicle_id="…", select={"parameter_ids": ["P8"]})
mock = MockReadModel(); mock.query_telemetry(principal, vehicle_id=…, …)   # 同じ引数・結果
```

- 第1引数は検証済みの `product_v1.principal.Principal`。以降はMCPツール引数と同名のキーワード引数（`from`/`to` は Python 予約語のため `**{"from": …}` か dict 展開で渡す）。未知の引数は `invalid_argument`（`details.field`）。
- 全関数が**引数検査・DB接続より前に** `reader` 役割と車両スコープを検査する（MCP層と二重）。役割不足は `forbidden`。許可外・不存在・Principalにあるが DB に無い車両は、すべて同じ `not_found`（同一メッセージ）。
- 車載端末 Bearer は使わない。参照層は mcp/fastmcp/fastapi/starlette を import しない（試験で検査）。

## 2. 意味論

| 項目 | 決定 |
| --- | --- |
| 時刻 | すべて UTC の ISO 8601、マイクロ秒固定（`2026-12-01T00:00:00.000000Z`）。文字列の辞書順＝時刻順 |
| 合成 | 既定除外。`include_synthetic=true` のときだけ含め、全行・全値に `synthetic` を付ける。`filters.source_kinds` に `synthetic` を入れるには `include_synthetic=true` が必要（矛盾指定は `invalid_argument`） |
| 旧行 | `sensor_kind IS NULL`（0004 以前）の観測は `sensor_kind="ecu"` として返し、`filters.sensor_kinds=["ecu"]` にも一致 |
| GNSS/IMU | 同じ関数で読める。`source_kind=device_sensor`（実測）と `synthetic` を区別。位置の値は結果にだけ現れ、エラー・ログ・cursor には入れない |
| 欠測 | 値を 0 や補間で埋めない。`query_telemetry` の各値は、その行の profile が項目を宣言していれば `not_measured`、宣言していなければ `not_in_profile`。`get_vehicle_status` で観測が一度も無い項目は `no_data` |
| 単位 | 単位は観測の profile revision の宣言値。異単位を合算しない：`get_telemetry_stats` は単位ごとの別グループ、`get_vehicle_status.window_stats` は単位が混在すると min/max/mean を null にし `notes` に `unit_conflict:<pid>` を出す。`quality.unit_conflicts` に該当項目を列挙 |
| 最新値 | 項目ごとに `captured_at DESC, ingest_seq DESC` の先頭。古い取得時刻の後着行は最新を上書きしない。異なる項目の最新値は別観測でありうるため `record_id` を必ず返し、`notes` で同時測定でないことを明示 |
| 鮮度 | `age_seconds = Server now() − captured_at`。`stale = age > stale_after_seconds`（既定10秒、上限86400）。端末時計が進んでいると age は負になりうる（原本は補正・破棄しない）。`captured_at` が Server 時刻より2秒超未来なら `future_timestamp=true` かつ `stale=true` とし、notes に時計ずれの疑いを出す（PR #88 レビュー P2） |
| 短期統計 | `window_seconds`（1〜3600、既定60）で `captured_at >= now() − window`。上限側は切らない（端末時計の進みで落とさない） |
| 端末状態 | `v1_device_status` の最新 `reported_at` 1件。`state` は許可キー（logger_state、agent_version、acquisition、spool、run/segment/profile ID、ecu_state、link_error_count）のみ |
| 自動項目 | `get_vehicle_status` の `parameter_ids=[]` は直近200観測に現れた項目（ID順、最大80、超過は `notes`） |
| 行の対象 | `query_telemetry` は、選択項目を1つ以上宣言した profile revision の観測行だけを返す（全行が `not_in_profile` の無関係な行を出さない） |
| 順序 | `captured_at` ＋ `record_id` の複合キー（asc/desc）。`order.by="sequence"` は MVP 外（`unsupported`） |
| `truncated` | `next_cursor` が非nullのとき true（＝続きがある）。行数上限・応答bytes上限のどちらで切れても同じ |
| `snapshot_reference` | `ingest_seq:<N>`（車両ごとの取込境界）。解析記録の参照元として保存できる |
| list_parameters | 最新 profile revision の name/unit/sensor_kind を代表値にし、全単位を `units_seen`。`last_captured_at` は合成除外（`include_synthetic` で含む）。`capability_availability` は最新 capability snapshot の値 |
| list_vehicles | `last_received_at` は合成を除く実測観測の最終受信時刻（合成だけの車両は null） |
| list_measurement_runs | `segments` は `include_synthetic` の下で観測が見える segment のみ（実測と合成が混在する run の合成 segment は既定で出ない）。観測を持つ run を `last_captured_at DESC, run_id DESC`。`from`/`to` は run の観測期間との重なりで判定（7日制限なし）。合成のみの run は既定で出ない。件数と時刻は `v1_segment_summary` から求め、続きのページで、最初のページより後に受信があった run だけ記録から数え直す |

## 3. SQL・トランザクション方針

- 固定SQLのみ（`pg.py` の定数）。値はすべて parameter binding。呼出し側の文字列をSQLへ連結しない。条件 AST（`where`）と `anchor` は MVP 外で `unsupported`。
- 1呼出し＝1トランザクション：`REPEATABLE READ, READ ONLY`、`set_config('statement_timeout', '5000', true)`（SET LOCAL 相当）。書込みは DB が拒否する（試験で確認）。
- DB例外の変換：`QueryCanceled`→`timeout`、`UndefinedTable/Column` とその他すべての `psycopg.Error`→`unavailable`（固定文言。DBの生メッセージは渡さない）、`DATABASE_URL` 未設定→`unavailable`。メッセージに SQL・接続先・値を含めない。
- `query_telemetry`／`get_telemetry_stats` の既定時間窓は DB 接続前に Server の UTC 時刻（Python）で解決する。範囲外の日時（年1・年9999の時差込みなど）は `invalid_argument`。
- 取込境界：ingest は車両行を `FOR UPDATE` で直列化し、`v1_ingest_clock.last_seq` と記録を同じトランザクションで確定する。参照層は最初のページで `last_seq` を読み、`ingest_seq <= snapshot` で以降のページを固定する。

## 4. 上限（v0.1 値、実測で維持）

| 対象 | 値 | 超過時 |
| --- | --- | --- |
| 時間範囲（query/stats） | 7日。`to` 省略＝now、`from` 省略かつ run/segment 指定なし＝`to − 7日` | `limit_exceeded` |
| parameter_ids | 80（query/stats は1以上） | `limit_exceeded` |
| run_ids / segment_ids | 各100 | `limit_exceeded` |
| query 行数 | 既定1000、最大5000 | `limit_exceeded` |
| runs 件数 | 既定50、最大200 | `limit_exceeded` |
| 応答 | 1 MiB（16 KiB の余裕を引いた予算でページを早期に切る） | `truncated=true`＋`next_cursor` |
| DB statement | 5秒 | `timeout` |
| cursor | 有効期限1時間、最大4096文字 | `invalid_cursor` |

## 5. cursor

- 形式：`base64url(JSON本文).base64url(HMAC-SHA256)`。鍵は `READ_CURSOR_SECRET`（32 bytes 以上）。未設定・短すぎる場合、cursor の発行・受理が必要な呼出しは `unavailable`（1ページで収まる呼出しは成功する）。
- 本文：版、主体（subject の SHA-256 先頭32桁。subject 自体は入れない）、条件指紋、snapshot、最後の行キー（captured_at, record_id／runs は last_captured_at, run_id）、解決済み時間窓、期限。
- 条件指紋＝種別・vehicle_id・run/segment・**要求どおりの** from/to・parameter_ids・source/sensor_kinds・include_synthetic・order・limit の SHA-256。`from`/`to` を省略した最初のページの窓（now 依存）は cursor 内に署名付きで運び、次ページで再計算しない。cursor 付きページでは 7 日上限を現在時刻で再検査せず、最初のページで検査済みの確定窓を使う（7日近傍の窓でも2ページ目以降が `limit_exceeded` にならない）。
- 改ざん・別条件・別主体・他車両・期限切れ・鍵変更は、理由を区別せず同じ `invalid_cursor`。

## 6. 性能（小規模合成、2026-12-20、クラウドセッションのローカル PG16）

`scripts/read_model_bench.py 36000 10`（1車両、10 Hz×1時間＝3.6万観測×10項目、`source_kind=synthetic`、他車両の試験データ併存）：

| 呼出し | 時間 |
| --- | --- |
| list_vehicles | 16 ms |
| get_vehicle_status（5項目、60秒窓） / 自動項目 | 26 ms / 37 ms |
| list_parameters / list_measurement_runs | 19 ms / 32 ms |
| query_telemetry 最初のページ（1000行、5項目） | 70 ms |
| query_telemetry 全ページ（36ページ、36000行） | 2.4 s（1ページ約66 ms） |
| query_telemetry limit=5000 | 168 ms |
| get_telemetry_stats（5項目、全3.6万行） | 451 ms |

既存インデックス（`v1_records_vehicle_time`、`v1_values` PK）で足り、`0005_read_indexes` は作らない（共有契約 §6 の「不要なら作らない」）。最新値は、受信時に更新する `v1_latest_values`（migration `0014_latest_values`）から読む。記録の逆順走査は、最近の値がない項目で全記録を読み、約30万件で時間切れになったため廃止した。

## 7. 既知の制約（後続）

- 長期間観測されていない項目の最新値探索は、その車両の観測を新しい順に走査するため、データ量が大きいと 5 秒 timeout に当たりうる（`timeout` を返し、誤った値は返さない）。実データ量で問題になれば `0005` 以降で部分インデックスを検討。
- 車両ごとの profile revision を毎回全件読み込む（profile 数が数百を超える運用は想定外）。
- `drive_session_ids`・`task_ids`・`metadata_fields`・`profile_revision_ids` の選択、`where` AST、`anchor`、`order.by=sequence` は `unsupported`（#9 の後続）。
- 分位点は未対応（10秒ごとの集計からは正確に出せない）。時間ごとの推移は §8 の `get_drive_report`。
- P2（統括レビュー、後続）：`list_parameters` に件数・応答bytes上限がない（profile の項目数で決まる）。`safe_status` は許可キーの値の型を検査しない（Agent の status は受信時に pydantic で型検証済み）。試験の追加ギャップ（IMU を通した参照、複数端末の device status 選択など）。

## 8. 走行全体の解析（2026-12-25）

AI が走行を解析するとき、元の記録をページごとに読むと呼び出しが多くなり、AI サービス側の回数制限に当たる。次の2つで「全体の把握 → 気になる場面」を数回で済ませる。どちらも reader 役割と車両の付与が必要で、合成データは既定で除く。位置情報を共有されていない利用者が緯度・経度を名指しすると（`conditions` も含む）`position_not_shared`（[vehicle_access_v1 §3](vehicle_access_v1.md)）。

対象は `run_ids`（最大50）か `from`/`to`（最大92日、`to` は含まない）。両方なければ最新の run。

### `get_drive_report`

| 引数 | 既定 | 内容 |
| --- | --- | --- |
| `parameter_ids` | 空＝計測した全項目 | 最大80。空のとき緯度・経度は入れない（明示したときだけ返す） |
| `points` | 40 | 時間の区切りの数（最大200）。0 は合計だけ。項目数×区切りが1500を超えるときは自動で減らし、`notes` に書く |

- `runs[]`：開始・終了と `segments[]`（どの時間にどの項目を測っていたか）。
- `slices[]`：区切りの開始時刻と run の番号。区切りは10秒の倍数で全 run 共通。run と run の間の時間は含めない。
- `parameters[]`：項目・単位ごとの `count`・`min`・`max`・`mean`・`measured_seconds` と、`slices` と同じ並びの `series.{mean,min,max}`。計測していない区切りは null（補間しない）。値が一定なら `series` は null。
- 件数・最小・最大・平均は元の記録の全件と一致する。返す値は有効数字5桁。`from`/`to` は10秒単位に広げる。

### `find_moments`

| 引数 | 既定 | 内容 |
| --- | --- | --- |
| `conditions` | 必須 | 1〜4個の `{parameter_id, op, value}`（op は `<` `<=` `>` `>=`）。同じ観測の中ですべて成り立つものだけ |
| `context_parameter_ids` | 空 | 一緒に返す項目（最大30）。GNSS・IMU など別の周期の項目も可 |
| `around_seconds` | 1 | 前後に含める秒数（0〜10） |
| `merge_gap_seconds` | 2 | これ以内の間隔の一致は1つの場面にまとめる |
| `limit` | 20 | 場面の数（最大50） |

- `moments[]`：開始・終了・一致した記録数と、その時間（前後を含む）の各項目の最小・最大・平均。値がなければ null。
- 1回に調べるのは候補の10秒区間 約180個まで。続きがあれば `truncated=true` で、同じ `run_ids` と `from=next_from` で続きを読む。境目で1つの場面が2つに分かれることがある。

### 仕組みと性能

受信時に `v1_value_buckets`（migration `0020`：segment・項目・10秒ごとの件数・合計・最小・最大）を記録と同じ transaction で更新する。再送された記録は数えない。`find_moments` は集計で候補を絞ってから元の記録を読む。値は `v1_values` でなく、`v1_records` の受信内容から読む（同じ記録の値がまとまっていて、ディスクから読む量が少ない）。

合成データ（79分の run 3本、約53万記録・約557万値、クラウドセッションの PG16。本番では未測定）：

| 項目 | 結果 |
| --- | --- |
| `get_drive_report` 1 run・20項目 / 3 run | 約40 ms・22 KB / 約75 ms・25 KB |
| `find_moments`（ノック補正 < 0、20場面、ほか4項目） | 約140 ms・10 KB |
| `get_telemetry_stats` 1 run・5項目 / 7日・15項目 | 約15 ms / 約20 ms |
| 受信 1回（128記録×15項目）の時間 | 中央値 60.5 ms → 71.3 ms |
| 集計表の大きさ | 約8 MB（値の表は約817 MB） |

誤った値（端末の読み取り不良など）は判定も除外もしない。目安の範囲から外れた値の検出は `check_drive`（[drive_checks_v1](drive_checks_v1.md)）。
