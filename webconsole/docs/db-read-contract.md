# DB 読み取り契約（romlogger_web）

- 対象 schema：zawa356/RomRaiderServer main **d20e08572d8e20893ba53e2a975e875c1d07b07f**（alembic head `0008_device_enrollment`）
- schema スナップショット：[`contract/server_schema.sql`](../contract/server_schema.sql)（2026-12-21 に 0009_admin_audit で更新。`product_v1.migrate upgrade` 後に `pg_dump --schema-only --no-owner --no-privileges`。試験用の隔離 DB を作るためだけに使う）
- ロール作成 SQL（提案・Lab 用）：[`contract/romlogger_web_role.sql`](../contract/romlogger_web_role.sql)
- 実行時検査：`backend/romlogger_web/contract.py`（本書と同じ列表を持つ。変更時は 3 つを同時に更新）

> **本番 DB へのロール作成・権限付与は別の小規模変更として、オーナーのレビュー・承認後に行います。** 今夜の作業では本番に何も適用していません。

## 1. 許可する列（SELECT のみ、列単位）

| 表 | 列 | 用途 |
| --- | --- | --- |
| v1_alembic_version | version_num | schema 版の確認（fail closed） |
| v1_vehicles | vehicle_id, display_name, created_at, removed_at | 車両一覧（`removed_at` のある車両は返さない。0018 から） |
| v1_devices | device_id, vehicle_id, revoked_at, created_at, display_name, registered_by | 端末一覧・失効表示・端末名（0018 から） ／登録した利用者（0019 から） |
| v1_vehicle_access | user_id, vehicle_id, role, show_position, allow_ai, expires_at, created_at | 利用者ごとの車両の権限（0019 から） |
| v1_device_status | device_id, vehicle_id, reported_at, received_at, state | 端末報告（state からは logger_state と agent_version だけ表示） |
| v1_profile_revisions | profile_revision_id, device_id, vehicle_id, payload, created_at | パラメーター名・単位・sensor_kind |
| v1_runs | run_id, device_id, vehicle_id, created_at | run |
| v1_segments | segment_id, run_id, profile_revision_id, created_at | run 内のプロファイル |
| v1_segment_summary | segment_id, source_kind, sensor_kind, vehicle_id, run_id, n, first_at, last_at, first_received, last_received | 記録の一覧、開始・終了時刻、件数、gap/event の区分（観測を全件読まない） |
| v1_records | record_id, device_id, vehicle_id, run_id, segment_id, kind, sequence, captured_at, source_kind, sensor_kind, profile_revision_id, payload, received_at | 観測・gap・event（payload は gap/event の `event_type` と、グラフに使う観測の値を読むため。event の data は表示・出力しない） |
| v1_values | record_id, parameter_id, value | 値 |
| v1_value_buckets | segment_id, parameter_id, synthetic, bucket_start, run_id, profile_revision_id, n, lo, hi, first_at, last_at | 10 秒ごとの集計。点検でどの記録を読むかを決める |
| v1_capability_snapshots | snapshot_id, device_id, vehicle_id, logger_version, observed_at, created_at | 取得可能性の最新スナップショット |
| v1_capability_parameters | snapshot_id, parameter_id, name, unit, availability | 取得可能性 |

## 2. 持たせない権限（実行時に検査し、1 つでもあれば全データ API を 503 で停止）

- 任意の public 表・列への INSERT / UPDATE / DELETE / TRUNCATE / REFERENCES / TRIGGER
- 秘密列：`v1_devices.token_sha256`
- 上表にない表の列（例：`v1_enrollment_codes`、`v1_enrollment_attempts`、`v1_mcp_*`、`v1_tasks`、`v1_measurement_plans`、`v1_plan_*`、`v1_approval_scopes`、`v1_command_*`、`v1_reconciliations`）と、上表の表でも一覧にない列（例：`v1_records.content_hash`、`ingest_seq`、`v1_devices.plan_delivery_mode`）
- シーケンスの USAGE / UPDATE
- SUPERUSER、CREATEDB、CREATEROLE、REPLICATION、BYPASSRLS、DB への CREATE、schema public への CREATE
- 未検証の schema 版（`WEB_SCHEMA_VERSIONS`、既定 `0022_run_time_index`）

owner や app/mcp の資格情報で起動すると、書込権限や対象外表の参照が検出されて停止します（試験 `test_owner_role_is_rejected`）。

ロールには `default_transaction_read_only=on`、`statement_timeout=5s`、`idle_in_transaction_session_timeout=30s`、`CONNECTION LIMIT 5` を設定します。アプリ側でも各リクエストを READ ONLY / REPEATABLE READ のトランザクションで実行し、その中だけ `effective_io_concurrency=100` にします（メモリーにないデータを並行して読むため。DB の設定は変えません）。

## 3. Server 側との整合（要確認事項）

- Server の `product_v1/db_roles.py` は `romlogger_app` と `romlogger_mcp` の権限を管理し、`check` はその 2 ロールを比較します。`romlogger_web` は対象外のため、`db_roles apply` を実行しても web ロールの列権限は変わらない想定です（コード調査のみ。本番相当環境での確認は未実施）。
- `db_roles` は新しい `v1_` 表が POLICY に無いと fail closed します。Web ロールも同様に、Server が新しい migration を追加したら本契約を見直し、検証済み版に追加するまで Web は停止します（意図した動作）。
- PostgreSQL 既定で PUBLIC が持つ TEMPORARY は検査対象外です（他ロールへの影響を避けるため REVOKE しない）。一時表を作れてもデータへのアクセス権は増えません。

## 4. 性能に関する前提と提案

- 主な検索は既存索引 `v1_records_vehicle_time (vehicle_id, captured_at, record_id)`、`v1_records_vehicle_sensor_time`、`v1_values` の主キー `(record_id, parameter_id)` で足りています（合成 1 時間 run での測定は [progress/W1-overnight.md](progress/W1-overnight.md)）。
- 長期運用で月カレンダーが重くなった場合の候補（未実施・Server 側の別変更）：日別集計の materialized view、または `v1_records (vehicle_id, run_id)` 索引。Web からは作りません。
