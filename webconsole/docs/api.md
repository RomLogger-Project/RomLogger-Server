# API（読み取り専用、v0.1.0）

> 解析 API（`/api/vehicles/{vid}/analysis/{compare,histogram,pairs,quality}`）は [analysis.md](analysis.md)、管理 API の中継（`/api/admin/*`）は [admin-boundary.md](admin-boundary.md) を参照してください。安全上限は `/api/status` の `limits`（解析は `limits.analysis`）で確認できます。

すべて `GET`。応答は JSON（CSV を除く）。エラーは `{"error": {"code", "message"}}` で、DB の生メッセージ・接続先・SQL は含めません。データ API は DB 読み取り契約の検査に通った場合だけ応答し、通らなければ `503 contract_violation` などを返します（fail closed）。型は `frontend/src/lib/api.ts` と一致させます。

| パス | 主な引数 | 内容 |
| --- | --- | --- |
| `/api/health` | — | 生存確認（DB に触れない） |
| `/api/status` | — | 版、表示 TZ、契約検査の結果（ok/code/schema_version/problems）、上限値、地図タイル既定。契約 NG は 503 |
| `/api/vehicles` | — | 車両と端末（失効状態、端末報告の logger_state/agent_version）。トークン類は返さない |
| `/api/vehicles/{vid}/overview` | `tz` | 種別×区分の最新観測（取得・受信時刻）、run 総数、直近 5 run の件数、推定行数、パラメーター一覧、直近 run |
| `/api/vehicles/{vid}/parameters` | `run_id` | プロファイル改訂が宣言するパラメーター（名称・単位・sensor_kind・units_seen・unit_conflict・capability・is_position） |
| `/api/vehicles/{vid}/calendar` | `month=YYYY-MM`, `tz` | 表示 TZ の日ごとの run 数、実測/合成の観測数、gap 数（`synthetic_gap_records`／`unknown_class_gap_records` は gap/event の区分規則で数える）、センサー種別、data_class |
| `/api/vehicles/{vid}/runs` | `from_date`, `to_date`（両方、最大 92 日）, `data=all|real|synthetic`, `limit≤200`, `offset`, `tz` | 期間内に記録がある run（範囲は run 全体）。日付なしは最近作成された run |
| `/api/vehicles/{vid}/runs/{run_id}` | `tz` | run 詳細（segment、gap/event、宣言パラメーター、重複） |
| `/api/vehicles/{vid}/series` | `parameter_ids`（最大 8）, `data=real|synthetic`, `run_id` または `from`/`to`（ISO8601・TZ 必須、最大 24 時間）, `time_basis=captured|received`, `max_points` | 時系列。`points` は `[epoch_ms, value]` または `null`（切れ目）。原本統計、欠測数、間引き有無、gap/event マーカー（`data`=real|synthetic|unknown と原値の `source_kind`） |
| `/api/vehicles/{vid}/trips` | `date` または `run_id`, `data`, `tz` | 日別・run 別の GNSS 軌跡（区間ごと）、推定距離、速度統計。GNSS がない run は `track: null` |
| `/api/vehicles/{vid}/export.csv` | `data`, `run_id` または `from_date`/`to_date`（最大 31 日）, `parameter_ids`, `include_position`, `include_markers`, `tz` | long 形式 CSV のストリーム。`X-Export-Rows` に事前件数（出力も同じ受信時刻上限を使うため通常一致するが、別トランザクションによる近似で厳密一致は保証しない）。上限超は 413。`Accept-Encoding: gzip` なら `Content-Encoding: gzip` で圧縮転送（保存内容は同じ CSV）。中断・打ち切り時は末尾に `#EXPORT_INCOMPLETE` 行 |
| `/api/vehicles/{vid}/export/estimate` | export.csv と同じ | ダウンロード前の確認用。`{rows, max_rows, over_limit, estimated_bytes, estimated_gzip_bytes, estimate_basis}`。`rows` は export.csv の `X-Export-Rows` と同じ数え方（同じ検証・同じ受信時刻上限）。サイズは合成 1 時間 run の平均行長（331 B/行、gzip 約 11%）からの目安 |

## CSV の列

`record_id, run_id, segment_id, record_kind(observation|gap|event), captured_at_utc, captured_at_local(<TZ>), received_at_utc, data_class(real|synthetic|unknown), source_kind, sensor_kind, parameter_id, parameter_name, unit, value, event_type, profile_revision_id, sequence`

- UTF-8（BOM 付き、Excel で文字化けしないため）、CRLF。
- 1 行 = 1 観測値。ECU・GNSS・IMU は非同期観測なので、時刻を揃える補間や横持ち変換はしません。
- `gnss.latitude` / `gnss.longitude` は `include_position=true` のときだけ。指定せずに要求すると 422。
- `data_class` は観測なら real／synthetic。gap/event は「gap/event の区分」（architecture.md）の規則で決め、`source_kind=agent` のマーカーは run の観測の区分を引き継ぎ、混在または観測なしの run では `unknown` です。
- 文字列セルの先頭が `= + - @ タブ CR LF | %` の場合は `'` を前置（数値列は数値のまま）。

## 入力検証

UUID 形式、日付形式、TZ 名（IANA）、パラメーター ID（`[A-Za-z0-9_.:-]{1,64}`）、件数・期間上限。他車両の run を指定した場合は 404（存在の有無を区別しない）。
