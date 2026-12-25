# RomLogger Server 製品版 運用手順（runbook）v0.1

| 項目 | 内容 |
| --- | --- |
| 対象 | `product_v1`（製品 Agent API）、製品MCP（`product_mcp/`、[製品MCP運用ガイド](product_mcp.md)）、PostgreSQL 16 |
| 状態 | **v0.2（2026-12-20、S4-final）**。使い捨て PostgreSQL 16 と CI の使い捨て Compose で確認した**ローカル・開発用**の手順。本番（`compose.production.yaml`）は [本番運用の最小準備](production_readiness.md) と [入口 README](../../deploy/ingress/README.md) を使う |
| 関連 | **本番は [本番運用の最小準備](production_readiness.md)（製品専用 `compose.production.yaml`、DBロール分離、公開前チェックリスト）を正本とする**。[受入手順](acceptance_s4.md)、[製品README](../../product_v1/README.md)、[運用詳細設計](../operations_detailed_design.md)、[共有契約](../interfaces/server_s2_s4_shared_contracts.md) |

この手順は**合成データの使い捨て環境**で検証したものです。本番に適用する場合は、別途ユーザーの承認を得てから、同じ手順をまず使い捨て環境で再現してください。

## 0. 原則

- 既存PoC（`api`／`mcp`／`proxy`、`samples` 等の非 `v1_` 表）と製品版（`v1_` 表、`api-v1`）は**同じDBを共有しても名前空間で分離**される。製品 migration は `v1_` 以外の表を作成・変更しない（受入試験で検査）。
- migration は**明示操作**（`product-v1-migrate`）でのみ行う。API は起動時に schema 版を読み取り検査するだけで、DDL を実行しない。版が head と一致しなければ**起動しない**（fail closed）。
- downgrade は提供しない（原本破棄を防ぐため）。戻す手段は「移行前バックアップからの restore」のみ。
- 秘密（DBパスワード、端末トークン、将来の OAuth 鍵、`READ_CURSOR_SECRET`）は `.env` やシークレットストアで注入し、Git・Issue・チャット・ログに出さない。
- **外部公開の前提**: TLS 終端と、端末API（端末Bearer）・製品MCP（OAuth＋スコープ）の正しい認証が**両方とも**有効であること。認証なしや匿名で `/api/agent/v1` や MCP をインターネットへ出さない。プロキシ製品は特定しない（Caddy/nginx/Traefik 等どれでもよい）。

## 1. 設定

`.env.example` を `.env` にコピーし、`CHANGE_ME` をすべて推測不能な値へ置き換える。製品版が読む環境変数:

| 変数 | 用途 | 既定・注意 |
| --- | --- | --- |
| `DATABASE_URL` | 製品API・migration の接続先 | `postgresql://romlogger:<pw>@db:5432/romlogger`。パスワードは `POSTGRES_PASSWORD` と一致させる |
| `POSTGRES_PASSWORD` | Compose の PostgreSQL 初期化 | 必須 |
| `ROMLOGGER_ENABLE_COMMAND_CLAIM` | 計測指示の配送（claim）を有効化 | **未設定＝無効**。承認・安全条件が揃うまで有効にしない |
| `READ_CURSOR_SECRET` | 参照層 cursor の HMAC 鍵（製品MCPのページング） | 32バイト以上。未設定なら複数ページの cursor を拒否（契約§3） |
| `ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY` | 承認済み計測計画を、許可した端末へ配送 | 未設定＝無効。本番は `ROMLOGGER_PLAN_DELIVERY` で設定（[手順](plan_delivery.md)） |
| `ROMLOGGER_ANNOUNCE_GZIP` | 端末へ gzip 対応を知らせるか | 未設定・空・`true`＝知らせる。それ以外（`false` など）＝知らせず、端末は次の応答から非圧縮へ戻る。gzip の受信は続く。変更後は api-v1 を `up -d` で作り直す |

`INGEST_TOKEN`／`AGENT_TOKEN`／`MCP_TOKEN` は旧PoC用で、製品版の認証には使わない。`compose.product-v1.yaml` は `env_file` を使わず、`DATABASE_URL` と claim 系2フラグ（既定 false）、`ROMLOGGER_ANNOUNCE_GZIP`（既定 true）だけを `product-v1-migrate`／`api-v1` に渡す（S5-B）。本番では owner・app・mcp の DB ロールを分ける（[本番運用の最小準備 §4](production_readiness.md)）。

## 2. 起動・停止

```bash
# 起動（db → 製品migration 1回 → api-v1 の順。migration 失敗時は api-v1 は起動しない）
docker compose -f compose.poc.yaml -f compose.product-v1.yaml up -d --build db api-v1

# 稼働確認（生データ・秘密は返さない）
curl -fsS http://127.0.0.1:18083/health
docker compose -f compose.poc.yaml -f compose.product-v1.yaml exec -T api-v1 python -m product_v1.migrate check

# 停止（データは volume pgdata に残る）
docker compose -f compose.poc.yaml -f compose.product-v1.yaml stop api-v1
# 使い捨て環境の完全破棄（volume も消す。本番では実行しない）
docker compose -p <使い捨てproject名> -f compose.poc.yaml -f compose.product-v1.yaml down -v
```

`api-v1` は `127.0.0.1:18083` にのみ公開される。外部公開はTLS・認証付きのリバースプロキシを別途用意したときだけ行う（§0）。

### 2.1 製品MCP（認証付き、別コンテナ）

設定値（Entra、署名鍵、保存暗号鍵、`READ_CURSOR_SECRET` 等）は [製品MCP運用ガイド §3](product_mcp.md) を正本とする。

```bash
# 起動（product-v1-migrate 完了後に起動。127.0.0.1:18090 のみ公開）
docker compose -f compose.poc.yaml -f compose.product-v1.yaml -f compose.product-mcp.yaml up -d --build product-mcp
curl -fsS http://127.0.0.1:18090/healthz      # DB/付与表に到達できなければ 503
# 停止（付与表はDB、OAuthクライアント/セッションは volume product_mcp_store に残る）
docker compose -f compose.poc.yaml -f compose.product-v1.yaml -f compose.product-mcp.yaml stop product-mcp
# 利用者の即時停止（トークン期限を待たない）
docker compose ... exec product-mcp python -m product_mcp.admin disable --subject '<subject>' --actor <自分>
```

- 製品MCPは単一プロセス前提（ファイルストアにロックなし）。複数起動しない。
- 公開は TLS 入口経由のみ。`/register` には入口でレート制限をかける（運用ガイド §3）。
- 実Entra・ChatGPT 接続は [Entra/ChatGPT 手順](product_mcp_entra_chatgpt_setup.md)。2026-12-20 時点で**未実施（人間の操作待ち）**。

## 3. 移行（migration）

1. **移行前に必ずバックアップ**（§4）を取り、復元できることを使い捨てDBで確認する。
2. 実行:
   ```bash
   docker compose -f compose.poc.yaml -f compose.product-v1.yaml run --rm product-v1-migrate
   docker compose -f compose.poc.yaml -f compose.product-v1.yaml exec -T api-v1 python -m product_v1.migrate check
   docker compose -f compose.poc.yaml -f compose.product-v1.yaml up -d api-v1
   ```
3. 再実行は no-op（同じ head なら何も変えない）。受入試験で schema 指紋の不変を確認済み。
4. 失敗した場合: Alembic は1 revision を1トランザクションで実行するため、失敗した revision は**丸ごと取り消され、版は直前のまま**残る。API は版不一致で起動しないので、エラー内容を確認し、§6 の切り分けへ。

各 migration は想定外の既存定義（未管理の `v1_` 表、改変された制約、未知の版）を検出すると**変更せずに失敗**する。自動 stamp はしない。

## 4. バックアップ

論理バックアップ（`pg_dump` custom 形式）。PoC 表も含めた DB 全体を取る。

```bash
docker compose -f compose.poc.yaml -f compose.product-v1.yaml exec -T db \
  pg_dump -U romlogger -d romlogger --format=custom --no-owner > romlogger_$(date -u +%Y%m%dT%H%M%SZ).dump
```

- バックアップファイルには車両データ・位置情報・トークンハッシュが含まれる。暗号化された保管先に置き、公開リポジトリや共有チャットに置かない。
- `pg_dump`／`pg_restore` は PostgreSQL 16 以上のクライアントを使う（コンテナ内の同梱版を使うのが確実）。
- 物理バックアップ・PITR はインフラ側の責務（運用詳細設計§2）。

## 5. 復元（restore）

**空の DB** へ、全体を1トランザクションで復元する。途中で失敗したら何も残らない。

```bash
docker compose ... exec -T db createdb -U romlogger romlogger_restore
docker compose ... exec -T db pg_restore -U romlogger -d romlogger_restore --no-owner \
  --exit-on-error --single-transaction < romlogger_YYYYMMDDTHHMMSSZ.dump
# 版と内容の検査
docker compose ... exec -T -e DATABASE_URL=postgresql://romlogger:<pw>@db:5432/romlogger_restore \
  api-v1 python -m product_v1.migrate check
```

- 本番（`compose.production.yaml`）では、暗号化バックアップの復号をパイプで行い、owner のパスワードをコマンド行に入れない手順（`ROMLOGGER_TARGET_DB`）を使う：[本番運用の最小準備 §7.2](production_readiness.md)。上の `-e DATABASE_URL=...` は使い捨て環境向け。
- 既存データのある DB へ上書き復元はしない（受入試験で「非空DBへの復元は全体失敗し、内容不変」を確認）。
- 復元後に API の接続先を切り替える場合は `DATABASE_URL` を変更して `api-v1` を再起動する。
- 復元直後、端末の再送は同じ record ID なら `duplicate_count` として扱われ、新規データは取込連番（`ingest_seq`）の続きから入る（受入試験で確認）。
- 使い捨て環境での比較には `scripts/acceptance/disposable_pg.py digest`／`compare`（表ごとの件数＋md5）を使える。
- MCP の付与表（`v1_mcp_*`）と計測計画（`v1_measurement_plans` 等）は DB バックアップに含まれ、同じ手順で復元される。`product_mcp_store` volume は DB 外で、失っても利用者の再接続（再認可）で復旧する。

## 6. 障害時の切り分け

| 症状 | 確認 | 対処 |
| --- | --- | --- |
| `api-v1` が起動しない／すぐ終了 | `docker compose logs api-v1` に `not migrated` / `Incompatible product-v1 schema version` | `migrate check` で DB 版と期待版を確認。古ければ §3 で移行。**未知の版**（DB が新しい・別ブランチ）なら、そのDBを作ったバージョンのコードに戻すか、バックアップから復元。手で `v1_alembic_version` を書き換えない |
| `product-v1-migrate` が `refusing to migrate` / `Unexpected ... constraint` | 既存 schema が想定外（手作業の変更、未管理表） | 変更せず停止している。差分を調査し、データ保全手順を設計してから対応。自動 stamp しない |
| 端末が `503 STORAGE_UNAVAILABLE` | DB 停止・接続不可・commit 未確認 | DB を復旧。端末は ACK を受けていないので同じ record ID で再送し、二重保存されない |
| 端末が `401` | トークン誤り・失効・ローテーション後の旧トークン | `python -m product_v1.credentials status --device-id ...` で状態確認。再発行は `rotate`（旧トークン即時無効） |
| 端末が `403 DEVICE_SCOPE` | 端末に割当外の車両/端末IDを送っている | 端末設定の vehicle_id/device_id を確認。他車両へは書けない（仕様） |
| 端末が `409 RECORD_ID_CONFLICT` | 同じ record ID で内容が異なる | Agent の spool 不整合の疑い。上書きはされない。Agent 側の調査 |
| 端末が `400 INVALID_CONTENT_ENCODING`／`415` | gzip の本文が途中で壊れた、または gzip 以外の圧縮 | 保存されていない。端末は同じ記録を非圧縮で送り直す（[wire §4.6](../interfaces/server_agent_wire_v1.md)）。続くなら `ROMLOGGER_ANNOUNCE_GZIP=false` で全端末を非圧縮へ戻し、入口が本文を変えていないか確認 |
| gzip 対応前の版へ Server を戻す | — | DB の変更はないので、この機能のための手順は不要。端末は応答ヘッダーがなくなったことを見て非圧縮へ戻る |
| API が 5xx だが版は一致 | 表の欠落など schema 破損 | ACK は返らず保存もされない（fail closed、受入試験で確認）。バックアップから復元し、原因を調査 |

ログ: API は秘密・位置の値をログに出さない設計（受入試験で合成座標・トークンがログに出ないことを確認）。障害報告にログを貼る場合も、トークン・`DATABASE_URL` のパスワード・座標が含まれていないか確認する。

## 7. 計測計画の承認と模擬配送（S3-C、[計測計画 v1](../interfaces/measurement_plan_v1.md)）

> この節は開発・使い捨て環境用。本番の日常運用は [plan_delivery.md](plan_delivery.md)。

管理CLIはDBに接続できる管理者だけが実行する（`--operator` は監査用の自己申告名）。MCP・HTTPには承認・配送発行を公開しない。

```bash
CLI="docker compose -f compose.poc.yaml -f compose.product-v1.yaml exec -T api-v1 python -m product_v1.measurement.cli --operator <氏名>"
$CLI show    --plan-revision-id <P>                       # confirm_hash（内容ハッシュ先頭12桁）を確認
$CLI approve --plan-revision-id <P> --confirm-hash <12桁>   # 未検証項目があれば --accept-unverified を明示
$CLI simulated-device --device-id <模擬端末ID> --on         # 模擬端末だけに付ける
$CLI issue   --plan-revision-id <P> --device-id <模擬端末ID>
$CLI status  --plan-revision-id <P>                       # accepted/delivery/application/quality を別々に確認
$CLI revoke  --plan-revision-id <P> --reason "..."         # 取り消し（queued は cancelled、leased は unknown）
```

- 配送されるのは `ROMLOGGER_ENABLE_COMMAND_CLAIM=true` かつ `ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true` かつ端末が `simulated` のときだけ。開発環境では合成端末だけに付ける。本番での `simulated` は「配送を許可した端末」の意味（#151）。
- `unknown` になった配送は端末の遅延 report が来るまで同端末の後続 claim を止める（自動再実行しない設計）。

## 8. MCP 応答サイズ（S4-final 実測）

| 項目 | 値（合成 1,500行×20項目、limit=5000、既定設定） |
| --- | --- |
| 参照層の1ページ | 576行で打切り（`truncated`／`next_cursor`）。参照層の byte 予算 = 1 MiB − 16 KiB |
| MCP の上限検査（結果 dict を1回だけ計測） | 1,031,769 B ≤ `MCP_MAX_RESPONSE_BYTES`（1 MiB）→ 通過 |
| 実際の HTTP 応答本体 | **約 2.2 MB（2,200,889 B）**。結果を `structuredContent` と `content[].text`（JSON文字列）の**両方**で送るため約2.1倍 |
| 全ページ | 3ページで 1,500 行すべて取得、`limit_exceeded` なし |
| `MCP_MAX_RESPONSE_BYTES=262144` に下げた場合 | 同じ要求は `limit_exceeded`（参照層は 1 MiB まで詰めるため）。利用者が `limit` を下げれば取得できる |

- `MCP_MAX_RESPONSE_BYTES` は**既定（1 MiB）より下げない**。下げると参照層の既定ページが上限を超え、ページングでは回避されず `limit_exceeded` になる（P2候補: 参照層の byte 予算を MCP 上限に連動させる）。
- 入口のプロキシ・クライアントの受信上限は、実バイト（上限検査値の約2.1倍、既定で約2.2 MB）を基準に設定する。ChatGPT 側のツール応答上限は未確認（実接続の受入で確認）。
- 証跡: CI の `acceptance-evidence/mcp_response_bytes.json`（`server-acceptance.yml` で出力）。

## 9. 未確認・保留（2026-12-20 時点）

- 実VPS・本番DB・公開DNS/TLS での手順実施: **NOT RUN**（別承認が必要）。
- 製品MCPの実Entra/ChatGPT 接続: **BLOCKED**（人間の操作待ち）。模擬OIDC（oidc-provider-mock）での OAuth・付与・拒否は受入試験で確認済み。
- `/health` は生存確認のみで DB 到達・schema 版を返さない。readiness は `migrate check` で代替している（後続候補、P2）。
- API 起動時の検査は schema **版**のみで、版が正しいまま表が欠落した破損は起動後のリクエストで 5xx（ACK なし）として現れる（受入試験で確認、P2）。
- 429・割当変更監査・観測性の不足（#6 残件）は本 runbook の範囲外で、#69/#72 とは別に保留。
