# Server MVP 総合受入（#72）— 手順と受入表

| 項目 | 内容 |
| --- | --- |
| 指示書 | [S4 受入](../instructions/2026-12-20_S4_release_acceptance.md)／[統括](../instructions/2026-12-20_S2-S4_parallel.md) |
| 状態 | **S4-final（2026-12-20）**：統合ブランチ `sprint/server-s2-s4`（S2/S3-B/S3-C 統合後、migration head `0007_mcp_authz`）で合成データの総合受入を実施。**Server MVP コード完成候補**。実Entra/ChatGPT 実接続は BLOCKED（人間の操作待ち）のため認証MVPは未完成扱い。その後の本番VPSでの結果は [Server MVP 現況 §4](../server_mvp_status.md) を参照 |
| 環境 | 使い捨て PostgreSQL 16（`rl_acc_*` DB を試験ごとに作成・削除）、CI の使い捨て Compose。実車・実Android・実Entra・VPS・本番DBは使わない |
| 運用手順 | [runbook](server_runbook.md) |

## 1. 構成

| 場所 | 内容 |
| --- | --- |
| `scripts/acceptance/synthetic_client.py` | 合成 Agent（wire v1）。profile（ECU/GNSS/IMU・旧Agent形式）、能力、観測 batch、ACK待ち再送、status、reconcile/claim/report。ライブラリ（TestClient）と CLI（stdlib、`--token-env`）両用。座標は 0°N 0°E 付近の海上の架空値 |
| `scripts/acceptance/disposable_pg.py` | 使い捨てDBの create/drop/migrate(任意revision)/check/fingerprint/digest/backup/restore/compare。**破壊的操作は `rl_acc_` 名以外を拒否**、URLのパスワードは伏字 |
| `scripts/acceptance/make_seed.py` | 既存製品DB seed の再生成（head が 0004 のチェックアウトでのみ実行可） |
| `tests/acceptance/fixtures/seed_0003_commands.sql`, `seed_0004_sensor_observations.sql` | 実APIで投入したデータを各revisionの形で data-only dump した合成 seed（固定UUID・公開済みの非秘密トークン・固定時刻） |
| `tests/acceptance/test_acceptance_*.py` | 受入試験（下表）。`test_acceptance_s4_mcp.py` は S3-B の試験基盤（`tests/product_mcp/conftest.py`、oidc-provider-mock）を流用 |
| `.github/workflows/server-acceptance.yml` | CI: PG16 で受入試験一式／使い捨て Compose で合成client→pg_dump→pg_restore→digest比較→migrate check |

## 2. 実行方法

```bash
# 製品MCP＋製品APIを1つのvenvに（ルートの requirements.txt は PoC 用 mcp<2 のため入れない）
python -m venv /tmp/acc && /tmp/acc/bin/pip install -r product_mcp/requirements-dev.txt
# CREATEDB 権限のあるロールで、保守用DB（postgres）を指す。使い捨て環境のみ
export ACCEPTANCE_PG_ADMIN_URL=postgresql://<user>:<pw>@127.0.0.1:5432/postgres
export READ_CURSOR_SECRET=<32文字以上の使い捨て値>
/tmp/acc/bin/python -m pytest -v -rs tests/acceptance
```

- `ACCEPTANCE_PG_ADMIN_URL` 未設定なら全件 skip（= NOT RUN）。CI は `ACCEPTANCE_REQUIRED=1` で未設定を**エラー**にし、skip を PASS と誤報しない。
- `pg_dump`/`pg_restore` は 16 以上。
- CI（`server-acceptance.yml`）は **skip が1件でもあれば失敗**する（S4-final は skip 0 が条件）。

## 3. 受入表

状態: PASS（対象HEADで実行し成功）／FAIL／NOT RUN／BLOCKED（外部要因）。対象HEADは S4-final PR 本文に記載。

### 3.1 S4-pre（#83 で実施、統合HEADで再実行）

| # | 受入項目 | 試験 | 状態 |
| --- | --- | --- | --- |
| P1 | 新規DBへ head まで移行、再実行は no-op、`migrate check` 成功、`v1_` 以外の表を作らない | `test_fresh_upgrade_is_repeatable_and_checked` | PASS |
| P2 | migration 連鎖が直線で、API の期待版（`store.SCHEMA_VERSION`）= head | `test_chain_is_linear_and_runtime_expects_head` | PASS |
| P3 | 既存製品DB（0003形・0004形 seed）から1 revisionずつ head へ移行。既存行は元の列で完全一致、新表に行を作らない、PoC表不変、0004前の行の `sensor_kind` は NULL のまま | `test_upgrade_existing_product_db_preserves_data[*]` | PASS |
| P4 | 移行後、旧データの profile/記録の完全再送は `already_registered`／`duplicate`、新規データは取込連番の続きで commit | 同上 | PASS |
| P5 | backup（`pg_dump -Fc`）→空DBへ restore で内容・schema 完全一致、`migrate check` 成功、復元DBで再送=重複・新規=連番継続、元DBへ影響なし | `test_backup_restore_roundtrip` | PASS |
| P6 | 非空DBへの restore は全体失敗し内容不変 | 同上 | PASS |
| P7 | 空DB／旧版DB／未知の将来版DBでは API が起動しない、`migrate check` 失敗、未知版への upgrade は schema 不変で失敗 | `test_empty_*`, `test_older_*`, `test_unknown_future_*` | PASS |
| P8 | 未管理 `v1_` 表がある DB は初回 migration が失敗し、自動 stamp せずデータ不変 | `test_unmanaged_v1_tables_block_initial_migration` | PASS |
| P9 | 0003 の制約が改変された DB は 0004 が拒否し、部分DDLも残らない | `test_tampered_constraint_blocks_0004_and_rolls_back` | PASS |
| P10 | 版は正しいが表が欠落した DB では ACK を返さず何も保存しない（内部名を応答に出さない） | `test_missing_object_at_head_never_acks` | PASS |
| P11 | DB 到達不能なら API は起動しない | `test_unreachable_database_is_not_served` | PASS |
| P12 | 破壊的ヘルパーは `rl_acc_` 以外を拒否、URL のパスワード伏字 | `test_destructive_helpers_refuse_non_disposable_targets` | PASS |
| C1 | 合成client: 能力登録→ECU/GNSS/IMU 原本→ACK、`sensor_kind`/`source_kind` の区別 | `test_full_device_flow_with_provenance` | PASS |
| C2 | 通信断（DB 503）→同じ record ID で再送→1回だけ保存、ACK喪失後の再送は全件重複 | `test_resend_after_storage_outage_keeps_record_ids` | PASS |
| C3 | 一部重複 batch、同一IDで内容違いは 409 | `test_duplicate_and_conflicting_records` | PASS |
| C4 | 旧Agent（`sensor_kind` なし）→ ECU として保存 | `test_old_agent_without_sensor_kind_is_ecu` | PASS |
| C5 | 他車両トークンでの書込み 403、他車両の記録が見えない、未認証/誤トークン 401、失効後 401、ローテーション後は旧トークン 401・新トークン可 | `test_other_vehicle_revoked_and_unauthenticated_are_rejected` | PASS |
| C6 | 位置の値・トークンがログに出ない、範囲外座標の拒否応答に値を出さない | `test_location_values_and_tokens_stay_out_of_logs_and_errors` | PASS |
| D1 | 使い捨て Compose: migration 1回→API起動、再実行 no-op、合成client（HTTP）、`pg_dump`→別DBへ `pg_restore`→digest 一致→`migrate check` | CI `disposable-compose` | PR の CI 結果を参照 |

### 3.2 S4-final（統合後の同一HEADで実施）

| # | 受入項目 | 試験・手段 | 状態 |
| --- | --- | --- | --- |
| F1 | 参照層: 許可車両のみ一覧、最新値（captured_at順）・短期統計・過去検索、合成は既定除外・明示時のみ、他車両/権限外 `not_found`、役割不足 `forbidden` | `test_read_model_latest_stats_and_search` | PASS |
| F2 | 計画: 能力の検証済/未検証区別、draft は承認 pending、reader は draft 不可、未承認は配送されない | `test_plan_draft_needs_explicit_approval_before_delivery` | PASS |
| F3 | 管理CLI 承認（ハッシュ復唱）→模擬端末へ issue→claim（二重フラグ）→report→quality | `test_approval_cli_delivery_and_ack` | PASS |
| F4 | **合成client→受信/ACK→MCP draft→CLI承認→模擬配送→report→MCP で計画状態・quality=observed**、MCP 最新値（ECU/GNSS）・短期統計・過去検索ページング（3ページ、全25行一致） | `test_s4_final_end_to_end_through_mcp`（模擬OIDC＋実FastMCP＋PG16） | PASS |
| F5 | MCP 拒否: 未認証/不正トークン 401、他車両 `not_found`（status/query/plan）、付与取消は同一トークンの次の呼出しで即 `not_found`、subject 無効化で空、アクセストークン期限切れ 401 | 同上＋`test_expired_access_token_is_rejected` | PASS |
| F6 | 位置保護: 認可された読者には架空座標を返すが、ログに座標・アクセストークン・端末トークンを出さない | 同上 | PASS |
| F7 | MCP 応答の実バイト数: 最大ページ（参照層 1 MiB 予算）が既定上限で `limit_exceeded` にならず全ページ取得。HTTP本体は上限検査値の約2.1倍 | `test_mcp_response_bytes_and_page_budget`（[runbook §8](server_runbook.md)） | PASS（P2候補あり、§4） |
| F8 | 既存データから 0004→0006→0007 の移行・再実行 no-op・backup/restore・fail closed（旧版=0006 で API 不起動 等） | P1〜P12（統合HEADで再実行） | PASS |
| F9 | 旧Agent互換: pinned Java Agent（実コード）→FastAPI→PostgreSQL 16 の増分送信・再起動・重複再送 | `tests/e2e/agent_v1_snapshot`（ローカルPG16で実行。CI の当該 workflow は sprint push では起動しない） | PASS（ローカル） |
| F10 | 統合HEADの全体CI（product-v1 / product-mcp / server-acceptance / Compose smoke） | GitHub Actions（統合HEAD `cd760f8` は全 job 成功。本PRの結果は PR 本文） | PASS |
| F11 | 実Entra/ChatGPT 通常チャットから合成データへ実接続（出典時刻・source_kind・単位・鮮度） | [Entra/ChatGPT 手順](product_mcp_entra_chatgpt_setup.md) | **BLOCKED**（Entra アプリ登録・公開HTTPS・コネクタ追加が人間の操作待ち） |
| F12 | Voice/Live の利用可否 | — | **BLOCKED**（F11 に依存。通常チャット MVP のゲートではない） |
| F13 | 公開配備（TLS・DNS・本番DB） | — | NOT RUN（範囲外・別承認） |

### 3.3 Issue 別受入表

**#69 参照層（S2）**

| 受入条件 | 根拠 | 状態 |
| --- | --- | --- |
| 車両、端末状態/鮮度、利用可能パラメーター、run/segment 一覧 | F1、F4、`tests/test_product_v1_read_model*.py`（S2） | PASS |
| 時刻範囲・項目選択・source_kind・run/vehicle 絞込み、行数/bytes 上限、安定ページング、欠測表示 | F4（ページング）、F7（byte 予算）、S2 試験 | PASS |
| GPS/IMU も同じ参照層、実測/合成を混同しない | F4（gnss.latitude、synthetic フラグ、既定除外） | PASS |
| count/min/max/mean（単位・品質明示）。DSL/anchor は後続 | F1、F4 | PASS（where/anchor は `unsupported`、後続 #9） |
| PG 結合試験（後着、重複、車両分離、境界、負荷上限） | S2 試験、F7（1,500行×20項目） | PASS |

**#70 製品MCP（S3-B）**

| 受入条件 | 根拠 | 状態 |
| --- | --- | --- |
| 標準MCP、ユーザー認証、車両スコープ、最小権限 | F4/F5（模擬OIDC、DB付与表、scope/role） | PASS（模擬OAuth） |
| 同上の **ChatGPT 実接続**、TLS | F11 | **BLOCKED** |
| 6ツールの最小セット | F4、`tests/product_mcp` | PASS |
| 未認証・他車両・失効・過大 query の拒否、位置情報の公開禁止 | F5、F6、`tests/product_mcp/test_limits.py` | PASS |
| ChatGPT 通常チャットから実接続し出典時刻・source_kind・単位・鮮度を返す、Live 検証 | F11、F12 | **BLOCKED** |
| Docker 起動、MCP クライアント試験 | product-mcp CI（Compose smoke）、F4 | PASS |

**#71 計測設定（S3-C）**

| 受入条件 | 根拠 | 状態 |
| --- | --- | --- |
| 車載能力から選べる項目（ECU/GPS/IMU）と単位 | F2 | PASS |
| 管理CLIで作成・明示承認し対象端末が取得 | F3、F4 | PASS（模擬端末） |
| 旧設定維持、期限・版・権限・未対応ID・過大設定の拒否、結果/適用状態の保存 | S3-C 試験（`tests/test_product_v1_measurement*.py`）、F3 | PASS |
| MCP から提案、承認は独立、模擬クライアントのみ配送、実車動的変更は未解禁 | F4（MCP draft→CLI承認）、F3（非模擬端末拒否） | PASS |
| 合成クライアントで指示→取得→保存→検索の一周 | F4 | PASS |

**#72 総合受入**: 上表のとおり合成データでは P0/P1 なし。実Entra/ChatGPT（F11）が BLOCKED のため **#70/#72 は OPEN のまま**（コード完成候補で停止）。

## 4. 判明した事項（P0/P1 なし）

- **P2候補**: API の起動時検査は schema 版のみ。版が正しく表が欠落した破損 DB でも起動し、リクエスト時に 5xx（ACKなし・保存なし）になる。fail closed は守られるが、readiness としての検知は遅い。
- **P2候補**: `/health` は生存のみで DB 到達・schema 版を返さない（運用詳細設計§2 の `db_ready`/`schema_version` は未実装）。runbook では `migrate check` で代替。
- **P2候補（S4-final）**: MCP の `MCP_MAX_RESPONSE_BYTES` を既定 1 MiB より下げると、参照層は 1 MiB まで詰めたページを返すため `limit_exceeded` になり、ページングで回避されない。参照層の byte 予算を MCP 上限に連動させるのが望ましい。現状は「下げない」運用で回避（runbook §8）。
- **注意（S4-final）**: MCP の HTTP 応答は `structuredContent` と `content` テキストの二重送出で、上限検査値の約2.1倍（最大ページで約2.2 MB）。入口プロキシの上限はこれを基準に設定する。ChatGPT 側の受信上限は未確認（F11 で確認）。
- 共通ファイル（compose、Dockerfile、product-v1-ci.yml、requirements.txt、store/api）は変更していない。

## 5. seed の扱い

- seed は migration と同様に**凍結**する（0003/0004 の schema は不変のため）。新しい revision の受入でも同じ seed から head へ移行する。
- 追加の seed（例: 0007 形）が必要になった場合は、その revision が head のチェックアウトで `make_seed.py` を拡張して生成する。
- seed 内のトークン（`acceptance_seed_*_NOT_A_SECRET_synthetic_only`）は公開前提の合成値で、使い捨てDBの中でのみ意味を持つ。
