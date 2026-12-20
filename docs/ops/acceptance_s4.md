# Server MVP 総合受入（#72）— 手順と受入表

| 項目 | 内容 |
| --- | --- |
| 指示書 | [S4 受入](../instructions/2026-12-20_S4_release_acceptance.md)／[統括](../instructions/2026-12-20_S2-S4_parallel.md) |
| 状態 | **S4-pre（準備）完了候補**。S4-final（最終受入）は S2＋S3-B＋S3-C 統合後の同一HEADで統括が実施 |
| 環境 | 使い捨て PostgreSQL 16（`rl_acc_*` DB を試験ごとに作成・削除）、CI の使い捨て Compose。実車・実Android・実Entra・VPS・本番DBは使わない |
| 運用手順 | [runbook](server_runbook.md) |

## 1. 構成

| 場所 | 内容 |
| --- | --- |
| `scripts/acceptance/synthetic_client.py` | 合成 Agent（wire v1）。profile（ECU/GNSS/IMU・旧Agent形式）、能力、観測 batch、ACK待ち再送、status、reconcile/claim/report。ライブラリ（TestClient）と CLI（stdlib、`--token-env`）両用。座標は 0°N 0°E 付近の海上の架空値 |
| `scripts/acceptance/disposable_pg.py` | 使い捨てDBの create/drop/migrate(任意revision)/check/fingerprint/digest/backup/restore/compare。**破壊的操作は `rl_acc_` 名以外を拒否**、URLのパスワードは伏字 |
| `scripts/acceptance/make_seed.py` | 既存製品DB seed の再生成（head が 0004 のチェックアウトでのみ実行可） |
| `tests/acceptance/fixtures/seed_0003_commands.sql`, `seed_0004_sensor_observations.sql` | 実APIで投入したデータを各revisionの形で data-only dump した合成 seed（固定UUID・公開済みの非秘密トークン・固定時刻） |
| `tests/acceptance/test_acceptance_*.py` | 受入試験（下表） |
| `.github/workflows/server-acceptance.yml` | CI: PG16 で受入試験一式／使い捨て Compose で合成client→pg_dump→pg_restore→digest比較→migrate check |

## 2. 実行方法

```bash
pip install -r requirements.txt 'pytest>=8,<10' 'httpx>=0.27,<1'
# CREATEDB 権限のあるロールで、保守用DB（postgres）を指す。使い捨て環境のみ
export ACCEPTANCE_PG_ADMIN_URL=postgresql://<user>:<pw>@127.0.0.1:5432/postgres
python -m pytest -v -rs tests/acceptance
```

- `ACCEPTANCE_PG_ADMIN_URL` 未設定なら全件 skip（= NOT RUN）。CI は `ACCEPTANCE_REQUIRED=1` で未設定を**エラー**にし、skip を PASS と誤報しない。
- `pg_dump`/`pg_restore` は 16 以上。
- S4-final 用の試験（`test_acceptance_s4_final.py`）は、対象モジュールが無い間 `NOT RUN (S4-final)` で skip し、統合ブランチに入ると自動で実行される。skip は PASS ではない。

## 3. 受入表

状態: PASS（対象HEADで実行し成功）／FAIL／NOT RUN／BLOCKED（外部要因）。S4-pre の結果は PR 本文の対象HEADでのもの。

### 3.1 S4-pre（本PRで実施）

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

### 3.2 S4-final（統合後に統括が実施。現時点はすべて NOT RUN）

| # | 受入項目 | 準備済みの試験・手段 | 状態 |
| --- | --- | --- | --- |
| F1 | 参照層: 許可車両のみ一覧、最新値（captured_at 順）・短期統計・過去検索、合成は既定除外・明示時のみ `synthetic=true`、他車両/権限外は `not_found`、役割不足は `forbidden` | `test_read_model_latest_stats_and_search`（契約§3 v0.2 で記述済み、S2 統合で自動実行） | NOT RUN |
| F2 | 計画: 能力の検証済/未検証区別、draft は承認 pending、reader は draft 不可、未承認は claim で配送されない | `test_plan_draft_needs_explicit_approval_before_delivery`（契約§4、S3-C 統合で自動実行） | NOT RUN |
| F3 | draft→管理CLI `show`/`approve`（内容ハッシュ復唱。誤ハッシュは拒否）→非模擬端末への `issue` 拒否→`simulated-device --on`→`issue`→claim の二重フラグゲート・他車両に配送されない→lease の計画内容/ハッシュ一致→report received（同一ID再送は冪等）/applying/applied_unverified（観測profile必須）→報告後に受信した観測で quality=observed（値は返さない） | `test_approval_cli_delivery_and_ack`（実CLIをsubprocessで実行） | 追加PRでローカルPG16 PASS（統合後に統括が再確認） |
| F4 | 製品MCP＋模擬OAuth: 未認証/失効/他車両/スコープ不足の拒否、MCP経由の最新値・統計・検索、位置保護 | `test_product_mcp_mock_oauth_end_to_end`（S3-B の compose/サービス統合後、`ACCEPTANCE_MCP_URL`） | NOT RUN |
| F5 | 統合HEADで全体CI（product-v1、Java Agent E2E、acceptance、MCP CI）成功 | GitHub Actions | NOT RUN |
| F6 | migration 連鎖 0004→0005→0006→0007 で P1〜P9 を再実行（seed は 0003/0004 のまま有効） | 本PRの試験がそのまま対象 | NOT RUN |
| F7 | 実Entra/ChatGPT 実接続（合成データ） | S3-B の人間手順後 | BLOCKED（外部資格情報・人間操作待ち） |

## 4. S4-pre で判明した事項（P0/P1 なし）

- **P2候補**: API の起動時検査は schema 版のみ。版が正しく表が欠落した破損 DB でも起動し、リクエスト時に 5xx（ACKなし・保存なし）になる。fail closed は守られるが、readiness としての検知は遅い。
- **P2候補**: `/health` は生存のみで DB 到達・schema 版を返さない（運用詳細設計§2 の `db_ready`/`schema_version` は未実装）。runbook では `migrate check` で代替。
- 共通ファイル（compose、Dockerfile、既存 workflow、store/api）は変更していない。CI は新規 workflow のみ。

## 5. seed の扱い

- seed は migration と同様に**凍結**する（0003/0004 の schema は不変のため）。新しい revision の受入でも同じ seed から head へ移行する。
- 追加の seed（例: 0007 形）が必要になった場合は、その revision が head のチェックアウトで `make_seed.py` を拡張して生成する。
- seed 内のトークン（`acceptance_seed_*_NOT_A_SECRET_synthetic_only`）は公開前提の合成値で、使い捨てDBの中でのみ意味を持つ。
