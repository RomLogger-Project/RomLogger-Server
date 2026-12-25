# 本番運用の最小準備（S5-B）

| 項目 | 内容 |
| --- | --- |
| 指示書 | [2026-12-20_S5_production_readiness.md](../instructions/2026-12-20_S5_production_readiness.md) §2 S5-B |
| 基準 | `sprint/server-s5-readiness`（#88 統合後の main `40058fd` を取り込み済み、main 向け PR #106）。CI production-compose と S5-A Lab（`1b453dc`、暗号化必須化 #105 より前）で検証 |
| 状態 | S5-B 時点はローカル PostgreSQL 16 と CI の使い捨て Compose でのみ検証。その後、専用本番VPSで非公開構築（[証跡](../handoff/prod_vps_deployment_evidence.md)、#114）と、合成データ限定の実HTTPS経路の受入（PR #118、2026-12-20 時点で未マージ）を実施。下の表の「現状」列は S5-B 時点の記録で、最新の対応は §5 冒頭の注記と [Server MVP 現況](../server_mvp_status.md) を参照 |
| 関連 | [runbook](server_runbook.md)、[製品MCP運用](product_mcp.md)、[Entra/ChatGPT手順](product_mcp_entra_chatgpt_setup.md)、[受入](acceptance_s4.md) |
| 成果物 | `compose.production.yaml`、`.env.production.example`、`product_v1/db_roles.py`、`scripts/ops/romlogger_backup.sh`、`scripts/ops/romlogger_healthcheck.sh`、`scripts/ops/check_ingress_log.sh` |

## 1. 方針

- 本番は **製品専用の単体 Compose**（`compose.production.yaml`）で動かす。PoC の `compose.poc.yaml` と重ねない。PoC の `api`／`mcp`／`proxy`／`voice-demo` はこのファイルに定義が無いため起動しようがない。
- 各コンテナには**変数の許可リスト**だけを渡す（`env_file` を使わない）。旧PoCトークン・MCP鍵・Entra秘密は必要なコンテナにしか届かない。
- DB 接続は3系統に分ける：**owner**（migration・管理CLI・バックアップ）、**app**（`api-v1`）、**mcp**（`product-mcp`）。`api-v1`／`product-mcp` に owner の URL は渡さない。
- 公開するのは TLS 入口の HTTPS だけ。DB・Docker・開発用ポートは公開しない。TLS 入口（Caddy／nginx 等）はこの Compose の外で別に運用し、特定製品に依存しない。
- 承認済み計測計画の配送は `.env.production` の `ROMLOGGER_PLAN_DELIVERY` だけで切り替える（既定 `false`、`true` のときだけ有効。#151、[手順](plan_delivery.md)）。内部の2変数（`ROMLOGGER_ENABLE_COMMAND_CLAIM`・`ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY`）を `.env.production` に直接書いても効かない（CI で確認）。

## 2. 製品専用の起動手順

前提：Ubuntu 24.04、Docker Engine＋Compose v2、リポジトリを固定 SHA で配置（例 `/opt/romlogger`）。

```bash
cd /opt/romlogger
cp .env.production.example .env.production && chmod 600 .env.production
# CHANGE_ME をすべて置換。パスワード・鍵は URL-safe（[A-Za-z0-9_-]）で生成：
python3 -c "import secrets;print(secrets.token_urlsafe(48))"

P="docker compose -f compose.production.yaml --env-file .env.production"
$P config -q                       # 検証のみ。`config` を表示しない（秘密が展開されるため）
$P up -d --build                   # db → db-setup（migrate→check→roles apply）→ api-v1 / product-mcp
$P --profile ops build             # ops / mcp-admin（profile ops）のイメージは up --build では再ビルドされない。更新後は必ず実行（古いイメージだと db_roles check が誤って mismatch になる。S5-A Lab で確認）
curl -fsS http://127.0.0.1:18083/health
curl -fsS http://127.0.0.1:18090/healthz
$P --profile ops run --rm ops python -m product_v1.db_roles check
```

- `--env-file .env.production` を付け忘れると必須変数の欠落で**起動しない**（fail closed）。
- プロジェクト名は `romlogger-prod`（volume は `romlogger-prod_pgdata` 等）。同じホストの PoC と volume を共有しない。
- `db-setup` は `up` のたびに1回走る。migration は同じ head なら no-op、ロール適用は冪等。
- 停止：`$P stop`。**`down -v` は volume（DB本体・MCPストア）を消すので本番では実行しない。**

### 2.1 管理操作（profile `ops`、owner 接続）

通常の `up` では起動しない一回実行コンテナ。

```bash
O="$P --profile ops run --rm"
$O ops python -m product_v1.migrate check
$O ops python -m product_v1.admin --display-name '<車両表示名>'        # 端末トークンは一度だけ表示。チャット等に貼らない
$O ops python -m product_v1.credentials status --device-id <id>
$O ops python -m product_v1.measurement.cli --operator <氏名> show --plan-revision-id <P>
$O mcp-admin grant-role --subject '<iss|sub>' --role reader --actor <氏名>   # --actor は必ず指定
```

`product-mcp` 実行ロールは付与表を読めるが変更できない。付与・無効化は `mcp-admin`（owner）で行う。runbook／製品MCP運用ガイドの `exec api-v1 …`／`exec product-mcp python -m product_mcp.admin …` は、本番ではこの `ops`／`mcp-admin` に読み替える（実行ロールでは権限不足で失敗する）。

## 3. 環境変数の許可リスト

| コンテナ | 受け取る変数 | 受け取らない（CIで検査） |
| --- | --- | --- |
| `db` | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | それ以外すべて |
| `db-setup` | owner の `DATABASE_URL`, `ROMLOGGER_APP_DB_PASSWORD`, `ROMLOGGER_MCP_DB_PASSWORD` | MCP鍵・Entra秘密・旧PoCトークン |
| `api-v1` | app ロールの `DATABASE_URL`、`ROMLOGGER_ENABLE_COMMAND_CLAIM`・`ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY`（どちらも `ROMLOGGER_PLAN_DELIVERY`、既定 `false`）、`ROMLOGGER_ANNOUNCE_GZIP`（既定 `true`） | `POSTGRES_PASSWORD`、他ロールのパスワード、`MCP_*` の秘密、`READ_CURSOR_SECRET`、旧PoCトークン |
| `product-mcp` | mcp ロールの `DATABASE_URL`、[製品MCP運用 §3](product_mcp.md) の `MCP_*`、`READ_CURSOR_SECRET`（`MCP_AUTH_PROVIDER=entra`／`MCP_BACKEND=product`／`MCP_GRANTS=db` は固定） | `POSTGRES_PASSWORD`、app/mcp ロールのパスワード変数、claim 系フラグ、旧PoCトークン |
| `ops` / `mcp-admin` | owner の `DATABASE_URL` のみ | それ以外すべて |

- 開発用 overlay `compose.product-v1.yaml` も同じ考えで `env_file` をやめ、`DATABASE_URL` と claim 系2フラグ（既定 false）だけを渡すようにした（S5-B の最小修正）。PoC の `compose.poc.yaml`（`api`/`mcp`/`proxy`）は変更していない。
- 秘密の扱い：`.env.production` は `chmod 600`、Git 管理外（`.gitignore` の `.env.*`）。`docker compose config` の出力・`docker inspect`・`env` の値をログやチャットに貼らない。CI は変数**名**だけを検査する。
- パスワードは DB URL に埋め込むため URL-safe 文字に限る（`db_roles` は 24 文字以上の `[A-Za-z0-9_-]` 以外を拒否）。

## 4. PostgreSQL ロール分離（最小権限）

`python -m product_v1.db_roles apply|check`（owner で実行）。方針の正本はモジュール内の `POLICY` 表。

| ロール | 用途 | 主な権限 | できないこと |
| --- | --- | --- | --- |
| `romlogger`（owner） | migration、管理CLI、バックアップ | `v1_` 表の所有者（コンテナ初期化ロール） | — |
| `romlogger_app` | `api-v1` | 取込表の SELECT/INSERT、UPDATE はコードが更新する列だけ（`v1_segments.profile_revision_id`、`v1_ingest_clock.last_seq`、`v1_device_status` の `reported_at`/`received_at`/`state`、`v1_command_requests` の `status`/`lease_until`/`updated_at`）、報告・照合の INSERT、計画表は SELECT のみ、`v1_devices` は SELECT のみ | DDL、DELETE/TRUNCATE、承認・配送発行（`v1_plan_decisions`/`v1_approval_scopes`/`v1_tasks` の書込み、`v1_command_requests` の INSERT）、MCP付与表、PoC 表 |
| `romlogger_mcp` | `product-mcp` | 参照層の表と MCP 付与表の SELECT、計画 draft（`v1_measurement_plans`/`v1_plan_revisions`/`v1_tasks`）の INSERT | **`v1_devices`（端末トークンハッシュ）の読取り**、付与表・監査表の書込み、承認・配送、取込表の書込み、DDL、PoC 表 |

- UPDATE は表単位では付与せず、すべて列単位（`POLICY` と `COLUMN_UPDATE`）。
- パスワードはクライアント側で SCRAM-SHA-256 の検証子に変換してから `ALTER ROLE … PASSWORD` に渡す。平文はサーバーに送られないため、`log_statement` の設定にかかわらずサーバーログに平文は残らない（受入試験で、送信文に平文が無く `pg_authid` が SCRAM 検証子であることを確認）。
- どちらの実行ロールも `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS`、他ロールへの所属なし、`public` スキーマへの CREATE なし。
- `apply` は1トランザクションで「全権限 REVOKE → 方針どおり GRANT」。**方針に無い `v1_` 表があれば何も変えずに失敗**する（新しい migration を足したら `POLICY` の更新が必要、fail closed）。`check` は実際の権限と方針の差を報告し、差があれば exit 1。検査範囲：ロール属性・他ロールへの所属・`public` への CREATE、`public` の全表の表単位権限、**全表・全列の実効列権限（SELECT/INSERT/UPDATE/REFERENCES。方針に無い表への列単位付与、例 mcp への `v1_devices.token_sha256` の SELECT も検出）**、`public` の全シーケンスの権限。PUBLIC 経由の付与も実効権限として数える。
- 新しい migration の手順：`POLICY` を更新したコードで `up -d --build`（`db-setup` が migrate→apply を続けて実行）。
- 検証：`tests/acceptance/test_acceptance_s5_db_roles.py`（ローカル PG16 で 13件 PASS）。app ロールで合成端末の取込→承認済み計画の claim→report、mcp ロールで参照・付与照会・draft 作成が通り、上表の「できないこと」がすべて `InsufficientPrivilege` で拒否されること、冪等性、未分類表・権限ドリフトの検出、バックアップ→別DB復元→`apply` で app ロールが復元データを扱えることを確認。

### 4.1 残余リスク（公開前にオーナー確認）

1. **行ロックのための列 UPDATE**：`SELECT … FOR UPDATE` には対象表の少なくとも1列の UPDATE 権限が必要なため、両実行ロールに `v1_vehicles.created_at` だけの UPDATE を付与している。侵害時に車両の作成時刻を書き換えられる（表示名・ID は不可）。
2. **owner がスーパーユーザー**：公式 postgres イメージの初期化ロールをそのまま owner にしている。owner の URL は `db-setup`／`ops`／`mcp-admin` と `.env.production` にのみ存在。owner を非スーパーユーザーに分ける運用は個人規模では過剰と判断し見送り。
3. **ロールのパスワード設定文**：平文は送らず SCRAM 検証子を送る（上記）。ただし検証子自体もオフライン総当たりの対象になりうるため、`log_statement=ddl/all` は常用しない。パスワードは 24 文字以上の乱数（`token_urlsafe(48)` 推奨）。
4. **app ロールは `v1_command_requests` の `status`/`lease_until`/`updated_at` を UPDATE できる**（claim/report に必要な列のみ。宛先端末・内容・期限・action は変更不可）。新規の指示は作れず、配送は claim 系フラグ（本番は false 固定）でも止まる。
5. **app ロールは全車両の取込表へ書ける**：車両境界はアプリの端末認証（`DEVICE_SCOPE`）で守る。行レベルセキュリティは導入しない（複雑化を避ける判断）。

### 4.2 ロガー定義XML（0012）の権限

`v1_logger_definitions` は、`romlogger_app` が読取りだけ、`romlogger_admin` が登録・削除と本文以外の読取り、`romlogger_mcp` と `romlogger_web` は権限なし。0012 への更新後は `db_roles apply` を必ず実行する（`db-setup` は migrate→apply を続けて行う）。

### 4.3 記録開始の指示（0013）の権限

`v1_recording_requests` は、`romlogger_mcp` が登録と読取り（更新は期限切れの確定に使う状態の列だけ）、`romlogger_app` が読取りと進行状態の列の更新。`v1_recording_reports` へ追記できるのは `romlogger_app` だけ。`romlogger_admin` と `romlogger_web` は権限なし。

### 4.4 項目ごとの最新値（0014）の権限

`v1_latest_values` は、`romlogger_app` が読取り・追記と最新値の列の更新、`romlogger_mcp` が読取りだけ。`romlogger_admin` と `romlogger_web` は権限なし。

### 4.5 10秒ごとの集計（0020）の権限

`v1_value_buckets` は、`romlogger_app` が読取り・追記と集計値の列の更新、`romlogger_mcp` が読取りだけ。`romlogger_admin` と `romlogger_web` は権限なし。

### 4.6 区間ごとの件数と時刻（0021）の権限

`v1_segment_summary` は、`romlogger_app` が読取り・追記と件数・時刻の列の更新、`romlogger_mcp` と `romlogger_web` が読取りだけ。`romlogger_admin` は権限なし。

## 5. 公開前チェックリスト

1つでも NG／未確認なら**公開 BLOCKED**。公開・DNS・Firewall の変更はオーナーの個別承認後に行う。

> **2026-12-20 注記（S6）**：入口は [deploy/ingress](../../deploy/ingress/README.md)（nginx＋Cloudflare named tunnel）として実装済み。専用本番VPSでの結果（PR #118、合成データ限定）は次のとおり：#2 の待受（127.0.0.1 の 18080・18083・18090 のみ。Firewall／ufw 部分は未確認、VPS 証跡 O-14）、#4、#5 の HTTP→HTTPS（308）、#6、#9 の `/register` 429、#16 の `check_ingress_log.sh` exit 0 が PASS。#7・#8 の実接続（D1・D6 相当）と #12 の MCP 再起動後の継続（D5）はオーナーが PASS と確認（証跡文書は未転記）。#10 の入口の受信上限（約2.2 MB の応答）、#11 の日次バックアップと VM 外複製、#13 の管理経路、#14 の監視タイマー、#15 の残余リスク確認は本番の証跡がなく未確認。以下の「現状」列は S5-B 時点の記録として残す。

| # | 項目 | 確認方法 | 現状 |
| --- | --- | --- | --- |
| 1 | PoC が起動していない・公開されていない | `$P config --services` が `api-v1 db db-setup product-mcp` のみ、`127.0.0.1:8080` が応答しない | CI PASS（production-compose） |
| 2 | 実際のバインド | `ss -ltnp` で 18083/18090 が `127.0.0.1` のみ、5432 が無い。クラウド側 Firewall／`ufw` で 443（と送信元制限した SSH）以外を閉じる | Compose 側 CI PASS／実VM NOT RUN |
| 3 | env 許可リスト | §3（CI が各コンテナの変数名を検査） | CI PASS |
| 4 | DB ロール | `ops … db_roles check` が `ok`、`api-v1`=`romlogger_app`、`product-mcp`=`romlogger_mcp` | ローカル PASS・CI PASS 予定 |
| 5 | HTTPS | 入口で有効な証明書、HTTP→HTTPS リダイレクト、`MCP_BASE_URL` が実際の https origin と一致 | NOT RUN（実ホスト待ち） |
| 6 | 未認証 401 | `POST https://<mcp host>/mcp` が 401、`GET https://<api host>/api/agent/v1/telemetry/recent` が 401 | ループバックで CI PASS／公開経路 NOT RUN |
| 7 | 別車両の拒否 | 端末：他車両 ID で 403 `DEVICE_SCOPE`。MCP：付与外車両は `not_found` | 受入試験 PASS（合成）／実接続 NOT RUN |
| 8 | OAuth redirect/scope 制限 | `MCP_ALLOWED_REDIRECTS` 既定（ChatGPT の2種）以外の redirect_uri が拒否、`telemetry.read` 無しは 401、`plan.draft` 無しは draft ツール不可視 | 模擬OIDCで PASS／実Entra NOT RUN（S5-C） |
| 9 | DCR（`/register`）レート制限 | 入口で送信元IPごとに制限し、試験環境で超過時に拒否されることを再現（§5.1） | NOT RUN（入口未構築）→ **公開 BLOCKED 要因** |
| 10 | 入口の受信上限 | 入口のプロキシ・タイムアウトが MCP 実応答（最大約2.2 MB、§6）を通す | NOT RUN |
| 11 | バックアップ／復元 | §7 のスクリプトで**暗号化**取得（`AGE_RECIPIENT` 未設定は失敗）→復号しながら別DBへ復元→`migrate check`・件数比較。VM 外への複製が動いている | CI PASS（暗号化取得・鍵未設定の拒否・復号復元・比較）／VM外複製 NOT RUN |
| 12 | 再起動 | `restart` と `down`→`up` 後も health OK、件数・ロール・付与が保持 | CI PASS（Compose）／MCP セッション保持は受入試験 PASS |
| 13 | 管理経路 | SSH は鍵認証のみ・送信元制限または VPN。Docker socket/TCP、ADB を公開しない | NOT RUN（VM 未選定） |
| 14 | 監視・ディスク | §9 の healthcheck タイマーが動作、ディスク 80% 未満 | NOT RUN（VM 未選定） |
| 15 | 残余リスクの確認 | §4.1 と §6 をオーナーが確認 | 未確認（オーナー確認待ち） |
| 16 | OAuth 情報がログに残らない | `scripts/ops/check_ingress_log.sh` が合成の識別可能なダミー（query の `code`/`state`、`Authorization`/`Cookie`、`/token`・`/register` の本文）を入口ログと product-mcp ログのどちらにも見つけない（§5.1） | スクリプトの回帰試験（到達・ログ取得成功・マーカー無しのみ exit 0、検出 exit 1、到達不能/TLS失敗/health不一致/ログ取得不能 exit 2）PASS／実入口 NOT RUN → **公開 BLOCKED 要因** |

### 5.1 入口の要件（製品は特定しない）

- （2026-12-20 S6 注記：本項は入口製品を選ぶ前の要件。採用した実装は [deploy/ingress](../../deploy/ingress/README.md) で、Cloudflare named tunnel → `127.0.0.1:18080` の nginx → ホスト・パス限定で 18083／18090 という構成。nginx を迂回して 18083／18090 を直接公開しない）
- MCP ホスト（例 `mcp.<domain>`）は MCP と OAuth に必要なパスだけを `127.0.0.1:18090` へ（許可パスは入口 README の一覧。それ以外は 404）、端末 API は別ホスト（例 `api.<domain>`）で `/api/agent/v1/` と `/health` だけを `127.0.0.1:18083` へ。
- `/register` のレート制限は**入口で実効性のある方法**を使う。nginx は標準の `limit_req` で可能（例：`limit_req_zone $binary_remote_addr zone=mcp_register:10m rate=1r/m;` と `location = /register { limit_req zone=mcp_register burst=5 nodelay; limit_req_status 429; proxy_pass http://127.0.0.1:18090; }`）。Caddy の標準ビルドにはレート制限が無いため、使う場合はレート制限モジュール入りのビルドが必要。どちらでも、試験環境で連続登録が 429 になることを確認してから公開する。
- **MCP ホストのアクセスログは path-only にするか無効にする。** OAuth の認可 code/state は `/auth/callback`・`/authorize` 等のクエリ文字列で届くため、通常のリクエスト行（`$request`・`request>uri`）を記録すると、product-mcp 側で `access_log=False` にしている意味が無くなる。保持期間の短縮では代替しない。クエリ・`Authorization`・`Cookie`・本文を記録しない。
  - nginx：`log_format` は **`http` コンテキスト**に置く（`server` 内に書くと設定エラー）：`log_format mcp_path '$remote_addr [$time_local] "$request_method $uri" $status $body_bytes_sent $request_time';`。MCP ホストの `server`（または `location`）で `access_log /var/log/nginx/mcp_access.log mcp_path;` を指定する（`$uri` はクエリを含まない。`$request`・`$request_uri`・`$args`・`$http_authorization`・`$http_cookie` を使わない）。OAuth 経路だけ `location ~ ^/(authorize|auth/callback|consent|token|register)$ { access_log off; proxy_pass …; }` としてもよい。`error_log` は `warn` 以上（`debug`/`info` はリクエスト行を出しうる）。エラーログにもクエリが出ないことを、実入口でエラーログも `LOG_FILES` に含めて検査する。
  - Caddy：MCP ホストのサイトブロックに `log` ディレクティブを書かない（アクセスログは既定で無効）。必要な場合は `format filter` で `request>uri` を削除し、`log_credentials` を有効にしない。クエリ単位の `query { delete … }` は削除漏れがありうるので使わない。
  - 公開前に `MCP_PUBLIC_URL=https://<mcp host> LOG_FILES="<入口のアクセス/エラーログ>" ROMLOGGER_DIR=/opt/romlogger scripts/ops/check_ingress_log.sh` を実行し、`ok`（exit 0）を確認する（合成ダミーのみを送る。実 code/token を使わない）。exit 1 はマーカー検出（公開 BLOCKED）、exit 2 は**未検証**（https 以外・入口へ到達できない・TLS 失敗・`/healthz` が 200 でない・ログファイルを読めない・product-mcp ログを取得できない）で、どちらも PASS にしない。`ROMLOGGER_DIR`（product-mcp ログ取得）は必須。
- SSE／ストリーミング応答のため、MCP ホストではプロキシのバッファリングを無効化し、読み取りタイムアウトを 60 秒以上にする。
- 既存の Caddy／Traefik／Authentik 等には手を加えない。新しい入口を立てる場合も、この Compose とは独立させる。

## 6. MCP 応答サイズ（記録）

- 現行の上限検査は**結果 dict を1回だけ計測**して `MCP_MAX_RESPONSE_BYTES`（既定 1 MiB = 1,048,576 B）と比較する。参照層の1ページ予算は 1 MiB − 16 KiB。
- 実際の HTTP 応答本体は、同じ結果を `structuredContent` と `content[].text` の**両方**で送るため約 2.1 倍。S4-final 実測（合成 1,500行×20項目、limit=5000）で上限検査値 1,031,769 B に対し**実 HTTP 2,200,889 B（約2.2 MB）**（[runbook §8](server_runbook.md)、CI 証跡 `acceptance-evidence/mcp_response_bytes.json`）。
- 差の扱い：**今回はコードを変えない**。入口の上限は実バイト基準（約2.2 MB、余裕を見て 4 MB 以上）で設定する。`MCP_MAX_RESPONSE_BYTES` は既定より下げない（参照層の既定ページが上限超過になり `limit_exceeded`）。
- 初回の ChatGPT 利用は小さい query（最新値 `get_vehicle_status`、統計 `get_telemetry_stats`、`limit` を数百行程度にした `query_telemetry`＋ページング）を優先する。ChatGPT 側のツール応答上限は未確認。**ChatGPT で大きな応答が失敗した場合に限り**、参照層の byte 予算を MCP 上限に連動させる等の最小修正を行う（P2 候補）。認証は緩めない。

## 7. バックアップと復元

### 7.1 日次バックアップ

`scripts/ops/romlogger_backup.sh`（DB に対して読み取りのみ）：

1. db コンテナ内の `pg_dump -Fc`（サーバーと同じ PG16 クライアント）を `.partial` に書き出し、
2. `pg_restore --list` で読めることを確認、
3. `AGE_RECIPIENT`（age の公開鍵）で暗号化して平文を削除し、確定名 `romlogger_<UTC>.dump.age` へ移動（ファイル名にナノ秒を含め、`mv -n` で既存の世代は上書きせず失敗。失敗時は暗号化途中のものも含め `.partial` を削除）、
4. 成功した場合だけ、`romlogger_*.dump.age` を新しい順に `KEEP`（既定7）世代残して削除（平文ファイルは消さない）。合計が `MAX_TOTAL_GB` を超える場合は、さらに古い世代から削除する（新しい2世代は必ず残す）。

**ログの保存を優先する**：次の場合は DB を読む前に `ALERT: backup skipped` を出して exit 3 で終わり、新しいバックアップを取らない（既存の世代は残す）。

| 変数 | 既定 | 取らない条件 |
|---|---|---|
| `MIN_FREE_GB` | 5 GiB | 空き容量から次回の見込み（最新世代の2倍。平文と暗号化後のファイルが一時的に並ぶため）を引いた残りが、この値を下回る |
| `MAX_TOTAL_GB` | 10 GiB | 最新世代の2倍がこの値を超える（2世代を残せない） |

- 頻度の目安：データは追記だけなので、最新の1世代に全データが入る。世代を残すのは、破損や誤操作に後から気付いた場合のため。2026-12-23 時点の実測では 24,070 件で約3.9 MB（1件約163バイト）。
- 本番（ディスク 145 GiB）では毎日・`KEEP=7`・`MIN_FREE_GB=20`・`MAX_TOTAL_GB=10` を推奨する。既定の 5 GiB は小さい CI／Lab 環境でも動く値。
- DB 自体は記録1時間あたり約0.24 GB（ECU の件数が増えれば 0.6〜0.7 GB の見込み）で増え、バックアップより先にディスクを使う。§9 のディスク監視も必ず動かす。
- 毎日より間隔を空ける場合は、§9 の鮮度判定（26時間）も変える必要がある。
- 対象は PostgreSQL だけ。MCP の認証ストアと Web の認証情報は含まない。

**暗号化は必須**：`AGE_RECIPIENT` が未設定、または `age` が無い場合は、ダンプを取る前に exit 2 で失敗し、既存のバックアップは削除しない。平文の出力は合成データの CI/Lab 試験だけで、`ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST=1` を明示した場合に限る（本番では設定しない）。監視（§9）の鮮度判定も完成した暗号化世代だけを数える。

```bash
# /etc/systemd/system/romlogger-backup.service
[Service]
Type=oneshot
Environment=ROMLOGGER_DIR=/opt/romlogger BACKUP_DIR=/var/backups/romlogger KEEP=7
Environment=MIN_FREE_GB=20 MAX_TOTAL_GB=10
Environment=AGE_RECIPIENT=age1...   # 公開鍵のみ。秘密鍵はVM外で保管
ExecStart=/opt/romlogger/scripts/ops/romlogger_backup.sh
# /etc/systemd/system/romlogger-backup.timer（sudo が使えない場合は ~/.config/systemd/user/ と `systemctl --user`。Linger が必要）
[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true
[Install]
WantedBy=timers.target
```

- **VM 外への複製**は別手順（rclone／restic／rsync 等で、オーナーが管理するストレージへ）。複製先・暗号鍵の保管はオーナー判断。VM 内だけでは VM 喪失時にバックアップも失う。
- バックアップには車両データ・位置情報・端末トークンハッシュ・MCP 付与表と、登録したロガー定義XML（第三者の著作物、0012 以降）が含まれる。公開リポジトリや共有チャットに置かない。
- 保存期限・自動削除（DB 内データ）は実装しない（利用者判断）。削除するのは古いバックアップファイルだけ。

### 7.2 復元（原本を失わない手順）

原本 DB には上書きしない。**新しい空の DB に復元**して確認してから切り替える。

```bash
$P exec -T db createdb -U romlogger romlogger_restore
# 復号はパイプの中だけ（平文ダンプをディスクに置かない）。秘密鍵は復元作業時だけ VM に持ち込む。
age -d -i /path/to/backup_key.txt romlogger_YYYYMMDDTHHMMSS.NNNNNNNNNZ.dump.age \
  | $P exec -T db pg_restore -U romlogger -d romlogger_restore --no-owner --no-privileges \
      --exit-on-error --single-transaction
# owner 側の一回実行コンテナだけを復元先へ向ける（DB 名だけを指定。パスワードをコマンド行・履歴に入れない）
ROMLOGGER_TARGET_DB=romlogger_restore $P --profile ops run --rm ops python -m product_v1.migrate check
ROMLOGGER_TARGET_DB=romlogger_restore $P run --rm db-setup     # 復元先にロール権限を再適用
# Web を使う環境では、compose.webconsole.yaml も重ねて web-role-setup を復元先へ実行する（romlogger_web の権限）
```

- `ROMLOGGER_TARGET_DB` は `db-setup`／`ops`／`mcp-admin` の接続先 DB 名だけを変える（既定 `romlogger`）。`api-v1`／`product-mcp` は常に `romlogger` を使う。作業後はシェルに残さない（`unset ROMLOGGER_TARGET_DB`）。owner のパスワードは `.env.production` からだけ読まれる。
- CI（production-compose）で、鍵未設定の拒否、暗号化取得、復号しながらの復元、件数・内容の比較、`migrate check` を使い捨て環境で確認している。
- `--no-privileges` で復元し、ロールの権限は復元先で `db_roles apply` により作り直す（ロールはクラスタ単位でダンプに含まれないため。受入試験で確認）。
- 切替は `.env.production` を変えるのではなく、確認後に原本を別名で残したまま DB 名を入れ替える等、元に戻せる方法で行う。手順を決めてから実施し、原本の DROP はしない。
- 月1回程度、最新バックアップを使い捨て DB に復元して件数を比較する（`scripts/acceptance/disposable_pg.py digest|compare` が使える）。

## 8. ログローテーション

- コンテナログ：`compose.production.yaml` で json-file ドライバに `max-size: 10m`、`max-file: 5`（1コンテナ最大約50 MB）。CI で設定を確認。ホストの logrotate は不要。
- systemd タイマーの出力は journald（`journalctl -u romlogger-backup`）。journald の上限は既定（ディスクの10%等）で十分。必要なら `SystemMaxUse=` を設定。
- TLS 入口のアクセスログはその入口側でローテーションする（nginx はパッケージ同梱の logrotate 設定、Caddy は `log` のロール設定）。MCP ホストのアクセスログは §5.1 のとおり path-only か無効にする（保持期間の短縮では代替しない）。
- アプリは秘密・位置の値をログに出さない設計（受入試験で確認済み）。障害報告にログを貼る前に、トークン・パスワード・座標が無いことを確認する。

## 9. 稼働・ディスク監視

`scripts/ops/romlogger_healthcheck.sh`：`api-v1 /health`、`product-mcp /healthz`（DB・付与表到達）、`pg_isready`、各コンテナが running、ディスク使用率（既定 80% で警告）、`BACKUP_DIR` 指定時は 26 時間以内の**完成した暗号化**バックアップ（`romlogger_*.dump.age`。平文 `.dump` と `.partial` は数えない。合成試験フラグ設定時のみ平文を数える）の有無。異常時は `ALERT:` 行と exit 1。

```bash
# /etc/systemd/system/romlogger-health.service
[Service]
Type=oneshot
Environment=ROMLOGGER_DIR=/opt/romlogger BACKUP_DIR=/var/backups/romlogger
Environment="DISK_PATHS=/ /var/lib/docker /var/backups/romlogger" DISK_MAX_PCT=80
ExecStart=/opt/romlogger/scripts/ops/romlogger_healthcheck.sh
# /etc/systemd/system/romlogger-health.timer
[Timer]
OnCalendar=*:0/5
[Install]
WantedBy=timers.target
```

- 失敗の通知は既に使っている手段（`OnFailure=` で通知用ユニット、cron メール等）に繋ぐ。新しい監視基盤は導入しない。
- 外部からの死活監視（公開 URL の 401 応答を確認する等）は公開後に追加を検討。
- 容量見積もりは S5-A（Lab 実測）の結果を参照し、ディスクが 80% を超える前に拡張する。

## 10. 未実施・保留

（S5-B 時点の記録。2026-12-20 の更新は §5 冒頭の注記と [Server MVP 現況](../server_mvp_status.md) を参照）

- 実VM・公開DNS/TLS・Firewall・入口のレート制限：**NOT RUN**（VM 選定と公開承認待ち）。
- 実Entra／ChatGPT 接続：S5-C の範囲、**BLOCKED**（人間操作待ち）。
- `/health` は DB 到達を見ない（runbook §9 の P2）。監視は `/healthz`（MCP）と `pg_isready` で補う。
- アプリ内 429・メトリクスは未実装（#6/#72 残件）。
