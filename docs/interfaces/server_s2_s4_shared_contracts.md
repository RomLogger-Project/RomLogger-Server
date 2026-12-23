# Server S2〜S4 共有契約 v0.1（統括所有）

| 項目 | 内容 |
| --- | --- |
| 状態 | 2026-12-20 統括が固定（v0.4）。変更は統括経由のみ（`sprint/server-s2-s4` への PR で版を上げる） |
| 指示書 | [統括](../instructions/2026-12-20_S2-S4_parallel.md) / [S2](../instructions/2026-12-20_S2_read_model.md) / [S3-B](../instructions/2026-12-20_S3B_product_mcp.md) / [S3-C](../instructions/2026-12-20_S3C_measurement_delivery.md) / [S4](../instructions/2026-12-20_S4_release_acceptance.md) |
| 基準 | main `acbdbf6`（#78/#80/#81 統合後） |
| 上位 | [MCP IF](mcp.md)、[MCP詳細](../mcp_detailed_design.md)、[検索Schema](telemetry_query_v1.schema.json)、[wire v1 §4.5](server_agent_wire_v1.md) |

本書は並列作業の**境界**（型・関数・エラー・上限・所有・migration番号）を先に固定するためのもの。詳細な意味論は上位文書を正本とし、矛盾があれば上位文書を優先し統括に報告する。各担当は自分の範囲の詳細（SQL、内部構造）を自由に決めてよいが、ここに書いた**公開シグネチャと結果キー**は合意なく変えない。

## 1. 配置とプロセス

| 部品 | 場所 | 依存 | 所有 |
| --- | --- | --- | --- |
| 呼出し主体 | `product_v1/principal.py` | 標準ライブラリのみ | 統括（作成済み） |
| 参照層 | `product_v1/read_model/`（`__init__.py` が §3 の関数を公開） | psycopg のみ。**mcp/fastapi/fastmcp を import しない** | S2 |
| 計測計画サービス | `product_v1/measurement/`（`__init__.py` が §4 の関数を公開） | psycopg のみ。mcp 非依存 | S3-C |
| 製品MCP | `product_mcp/`（別プロセス、`product_mcp/requirements.txt` で fastmcp を pin） | 上2つ＋fastmcp。`requirements.txt`（mcp<2、PoC/製品API）は変更しない | S3-B |
| 総合受入 | `tests/acceptance/`、`scripts/acceptance/`、`docs/ops/` | 上記すべて | S4 |

- 製品MCPは製品API（`product_v1.api`）とは別コンテナ・別ポート。同じPG（`DATABASE_URL`）を参照する。製品MCPのDBロールは将来 read＋計画draft のみに絞れるよう、書込みは §4 の関数経由に限定する。
- 既存PoC（`app/`、匿名合成MCP）とは import・ポート・認証とも分離する。

## 2. 呼出し主体と認可

`Principal(subject: str, roles: frozenset[str], vehicle_ids: frozenset[UUID])`（`product_v1/principal.py`）。

- 生成者は製品MCPのみ。**検証済みaccess token**（issuer/audience/期限/署名/scope）から subject を得て、Server側の付与表（§6 の `0007_mcp_authz`、S3-B所有）から roles・vehicle_ids を引く。tokenのclaimやリクエスト本文に書かれたroles/車両を信用しない。付与が無ければ空集合＝全拒否（fail closed）。
- 車載端末Bearer（`v1_devices.token_sha256`）からPrincipalを作らない。製品APIの端末認証はPrincipalを使わない。
- 役割: `reader`（§3全関数）、`planner`（§4 の draft 作成・照会。2026-12-22 #154 から直接の計測変更を含む）、`approver`（明示承認。**MCPには公開しない**、管理CLIのみ）、`admin`（付与管理・端末登録、管理CLIのみ）。
- 参照層・計画サービスは**全関数の先頭で** `principal.may_access(vehicle_id)` と役割を検証する（MCP層の検証と二重）。他車両・不存在は同じ `not_found` を返し存在を漏らさない。

## 3. 参照層（S2）— 6関数

すべて `fn(principal: Principal, **args) -> dict`（JSON直列化可能な dict。時刻はUTCのISO 8601文字列、UUIDは文字列）。MCPツール名と1対1。引数名はMCPツール引数名と同一にし、S3-Bは薄いadapterで渡すだけにする。

共通の結果要素:
- `ValueCell = {"value": float|null, "unit": str|null, "missing_reason": null|"not_measured"|"not_in_profile"|"no_data"|"unit_conflict"}`（欠測を0や補間で埋めない）
- `Provenance = {"source_kind": "ecu"|"device_sensor"|"synthetic", "sensor_kind": "ecu"|"gnss"|"imu", "synthetic": bool}`（旧 `sensor_kind NULL` は `ecu`）
- `Freshness = {"captured_at", "received_at", "age_seconds": float, "stale": bool, "stale_after_seconds": float, "future_timestamp": bool}`（`age` は Server の `now()` 基準。v0.4: 未来時刻は stale 扱い）
- 合成は既定で除外。`include_synthetic: bool = False` を明示したときのみ含め、各行・各値に `synthetic` を必ず付ける。

| 関数 | 主な引数 | 結果（キー固定） |
| --- | --- | --- |
| `list_vehicles` | なし | `{"vehicles":[{"vehicle_id","display_name","last_received_at"|null}]}` 許可集合内のみ |
| `get_vehicle_status` | `vehicle_id`, `parameter_ids: list[str]` (0〜50, 空=最新観測の全項目, 上限で切る), `window_seconds: int=60` (1〜3600), `include_synthetic=False`, `stale_after_seconds: float=10` | `{"vehicle_id","server_time","device":{"device_id","reported_at","received_at","state"(既存status jsonの安全なキーのみ)}|null,"latest":{pid:{**ValueCell,**Provenance,**Freshness,"record_id","run_id","segment_id","profile_revision_id","sequence"}},"window_stats":{pid:{"count","min","max","mean","unit","first_captured_at","last_captured_at"}},"notes":[...]}`。最新は**captured_at DESC, ingest_seq DESC**（到着順で古い後着が勝たない）。異なる項目の最新値は**別観測の可能性**があり、`record_id` で区別する（同時測定と主張しない） |
| `list_parameters` | `vehicle_id`, `sensor_kind: str|null`, `include_synthetic=False`（v0.2） | `{"parameters":[{"parameter_id","name","unit","sensor_kind","profile_revision_ids":[...],"units_seen":[...],"last_captured_at"|null,"capability_availability"|null}]}`。同一IDで単位が複数なら `units_seen` に全て列挙 |
| `list_measurement_runs` | `vehicle_id`, `from`/`to`(任意), `limit: int=50`(≤200), `cursor`, `include_synthetic=False`（v0.2） | `{"runs":[{"run_id","device_id","first_captured_at","last_captured_at","observation_count","segments":[{"segment_id","profile_revision_id","sensor_kind"}]}],"next_cursor"}` |
| `query_telemetry` | [検索Schema](telemetry_query_v1.schema.json) のMVP部分: `vehicle_id`, `scope{run_ids,segment_ids,from,to}`, `select{parameter_ids(1〜80)}`, `filters{source_kinds,sensor_kinds}`, `include_synthetic`, `order{by:"captured_at",direction}`, `limit`(既定1000/最大5000), `cursor` | `{"columns","rows":[{"record_id","captured_at","received_at","run_id","segment_id","profile_revision_id","sequence",**Provenance,"values":{pid:ValueCell}}],"returned","limit","next_cursor","truncated","snapshot_reference","quality":{"contains_synthetic","unit_conflicts":[...]}}`。where AST・anchor は**MVP外（後続）**。受け取ったら `unsupported` を返す |
| `get_telemetry_stats` | `query_telemetry` と同じ scope/select/filters（cursor/limit なし） | `{"stats":{pid:[{"unit","profile_revision_ids","count","min","max","mean","first_captured_at","last_captured_at"}]},"quality":{...}}`。**単位ごとに別グループ**（異単位を混ぜて集計しない） |

上限（v0.1 初期値、S2が実測で調整し本書を更新）:
- 時間範囲 最大7日／`get_vehicle_status.window_seconds` ≤3600。parameter_ids ≤80。行 ≤5000、応答 ≤1 MiB（超えそうなら早期にページを切り `truncated=true` と `next_cursor`）。DB `statement_timeout` 5秒（`SET LOCAL`）。
- cursor: Server署名（HMAC、鍵は `READ_CURSOR_SECRET` 環境変数、未設定なら起動失敗または cursor 機能を拒否）。束縛内容 = subject・vehicle_id・正規化したscope/select/filters/include_synthetic・order・limit・`snapshot_reference`（取込境界 `max(ingest_seq)`）・最後の行キー（captured_at, record_id）・期限。改ざん・別条件・他車両・期限切れは `invalid_cursor`。後着行はsnapshot境界より新しい `ingest_seq` なので既存ページに割り込まない。

エラー（例外 `product_v1.read_model.ReadError(code, message, details)`、MCP層が安全なエラーへ変換）:
`not_found`（他車両・不存在を区別しない）/ `forbidden`（役割不足）/ `invalid_argument`（`details.field`）/ `limit_exceeded` / `invalid_cursor` / `unsupported` / `timeout` / `unavailable`（DB不通・schema不一致）。メッセージにSQL、位置の値、tokenを含めない。位置系パラメーターの値をログに出さない。

## 4. 計測計画サービス（S3-C）— MCP提案用の境界

`product_v1/measurement` が公開。MCPから呼べるのは下表の **planner/reader 関数のみ**。承認・配送発行は管理CLI（`python -m product_v1.measurement.cli`、S3-C所有）からのみ。

| 関数 | 役割 | 引数 | 結果 |
| --- | --- | --- | --- |
| `list_plannable_parameters` | reader | `vehicle_id`, `sensor_kind|null` | `{"parameters":[{"parameter_id","name","unit","sensor_kind","availability","verified": bool,"max_rate_hz"|null}],"limits":{"max_parameters","max_rate_hz"},"capability_snapshot_id"|null}` 未検証能力は `verified=false` |
| `create_plan_draft` | planner | `vehicle_id`, `purpose: str`(≤500), `parameters: list[{"parameter_id","rate_hz"|null}]`, `base_plan_revision_id|null`, `expires_in_seconds` | `{"task_id","plan_revision_id","revision_number","state":"draft","validation":{"ok","problems":[...]},"approval":{"required": true,"state":"pending"}}` 不変revision。承認はしない |
| `get_plan_status` | reader | `vehicle_id`, `plan_revision_id` | `{"plan_revision_id","task_id","state","approval":{"state":"pending"|"approved"|"rejected"|"expired"|"revoked","approval_scope_id"|null,"expires_at"|null},"commands":[{"command_id","status","updated_at"}]}`。受付/配送/適用/品質確認を別状態で返す |

エラーは §3 と同じコード体系（`product_v1.measurement.PlanError`）。S3-BはこれをMCPツール `list_plannable_parameters` / `submit_plan_draft` / `get_plan_status` として薄く公開するだけで、承認・配送の関数は公開しない。

## 5. Mock と fixture

- S2は `product_v1/read_model/fixtures.py`（合成のみ・架空UUID・架空座標）で §3 の結果例を返す `MockReadModel` を早期に push する。S3-BはそれまでStep Aで自前の最小mockを使い、S2の `MockReadModel` が出たら差し替える。
- S3-Cも同様に `product_v1/measurement/fixtures.py` に `MockPlanService`。
- 実車・実ユーザー・実位置の値を fixture に入れない。座標は海上など明らかな架空値、車両名は `Synthetic vehicle N`。

## 6. migration 番号（linear chain、統括が割当）

| revision ID | 所有 | 内容（予定） |
| --- | --- | --- |
| ~~`0005_read_indexes`~~ | S2 | **欠番**（S2が不要と判断、#82）。0006 は 0004 を直接 down_revision とする |
| `0006_measurement_plans` | S3-C | 計画draft/承認/配送拡張に必要な追加表・列（既存表の破壊的変更なし） |
| `0007_mcp_authz`（down_revision=`0006_measurement_plans`） | S3-B | MCP subject→roles/vehicle付与表、必要なら永続鍵メタデータ |

- 子ブランチでは各自 `down_revision = "0004_sensor_observations"` で作り単独試験してよい。**統合時に統括が down_revision を 0004→0005→0006→0007 に繋ぎ替え**、`store.SCHEMA_VERSION` と head を検査する既存試験を更新する。子は `store.SCHEMA_VERSION` と既存 migration・既存試験の head 期待値を変更しない（統合で衝突するため）。ただし子ブランチ単独のCIを通すために必要なら、その変更を1コミットに分離しPR本文に明記する。

## 7. 共有ファイルの所有

| ファイル | 規則 |
| --- | --- |
| `.github/workflows/product-v1-ci.yml` | 統括所有。`tests/test_product_v1*.py` のglobで全試験を実行するよう統括が変更済み（子は新しい試験ファイル名を `tests/test_product_v1_<領域>*.py` にすれば自動で対象）。 |
| 新規 workflow | 子が新規ファイルとして追加してよい（例: S3-B `product-mcp-ci.yml`、S4 `server-acceptance.yml`）。 |
| `compose*.yaml`, `Dockerfile`, `requirements.txt`, `product_v1/store.py`, `product_v1/api.py`, `product_v1/commands.py` | 同時編集禁止。変更が必要なら最小差分をPRに含め、本文で明示（S3-Cの commands/api 最小拡張は S3-C に割当）。製品MCP用のcompose は新規 `compose.product-mcp.yaml`（S3-B所有）とする。 |
| `docs/progress/server-s2-s4.md` | 統括所有。子はPR本文に状態を書き、統括が転記。 |
| `docs/implementation_progress.md`, `product_v1/CHANGELOG.md`, `README.md` | 子は自分の節の追記のみ。統合時に統括が整える。 |

## 改訂履歴

| 日付 | 版 | 内容 |
| --- | --- | --- |
| 2026-12-20 | 0.4 | PR #88 レビュー対応：Freshness に `future_timestamp` を追加（追加のみ）。計画 quality の判定条件と `delivery=not_delivered` は計測計画 v1 に記載 |
| 2026-12-20 | 0.3 | #82/#83/#84 統合後：0005 欠番、chain は 0004→0006→0007。S3-B は 0007 の down_revision を `0006_measurement_plans` に、`store.SCHEMA_VERSION` と head 期待値（2試験）を 0007 に更新してよい |
| 2026-12-20 | 0.2 | S2要望：`list_parameters`／`list_measurement_runs` に任意引数 `include_synthetic=False` を追加（後方互換。合成のみのrun/項目は既定で除外、明示時のみ返す） |
| 2026-12-20 | 0.1 | 初版。配置、Principal、参照6関数、計画提案境界、migration番号、共有ファイル所有 |
