# 運用・設定・停止

> 本書は手順の例です。本番 DB へのロール作成、本番ホストでの起動、HTTPS 入口（Cloudflare Tunnel／nginx 等）の設定・公開、外部 IdP の登録は、いずれもオーナーの別承認が必要です。

## 1. 前提

- 既存 PostgreSQL 16（Server の DB）に `romlogger_web` ロールがあること（[../db-read-contract.md](../db-read-contract.md)、`contract/romlogger_web_role.sql` を owner で実行し、パスワードは `\password romlogger_web` で設定）。
- Docker / Docker Compose。Web は 1 コンテナで、Server の Compose とは別プロジェクト（`name: romlogger-web`）です。Server のコンテナ・ボリューム・ネットワークには触れません。

## 2. 起動・停止

```bash
cp .env.example .env              # WEB_DATABASE_URL を設定（.env はコミットしない）
docker compose up -d --build      # 127.0.0.1:${WEB_PORT:-8090} だけで待ち受け
docker compose exec web python -m romlogger_web.auth.cli create-owner --username <name>   # 初回だけ（§7.1）
docker compose logs -f web        # アクセスログは無効、エラーのみ
docker compose down               # 停止（製品 DB には何も残らない。auth store の volume web-auth は残る）
```

`down -v` は auth store（利用者・セッション・SSO 紐付け）も消すので使いません（消した場合は §7.1 から作り直し）。

DB が Server の Compose ネットワーク内にある場合は、`compose.yaml` に外部ネットワークを追加して接続します（例。Server 側の変更は不要）:

```yaml
services:
  web:
    networks: [serverdb]
networks:
  serverdb:
    external: true
    name: <Server の Compose ネットワーク名>
```

## 3. 設定値（環境変数）

| 変数 | 既定 | 説明 |
| --- | --- | --- |
| `WEB_DATABASE_URL` | （必須） | `romlogger_web` ロールの接続 URL |
| `WEB_DISPLAY_TZ` | 空 | 表示タイムゾーン（IANA 名）。空なら画面で設定した値（既定 `Asia/Tokyo`） |
| `WEB_SCHEMA_VERSIONS` | `0022_run_time_index` | 検証済みの alembic 版（カンマ区切り）。これ以外では停止 |
| `WEB_ACCESS_TEAM_DOMAIN` / `WEB_ACCESS_AUD` | 空 | 任意の外側の層。両方設定すると Cloudflare Access JWT を全リクエスト（`/api/health` を含む）で再検証。アプリのログインの代わりにはならない |
| `WEB_STATEMENT_TIMEOUT_MS` | 5000 | 1 問い合わせの上限 |
| `WEB_DB_POOL_MAX` | 4 | 接続数上限（ロール側 CONNECTION LIMIT 5） |
| `WEB_SERIES_MAX_PARAMS` / `WEB_SERIES_MAX_SPAN_HOURS` / `WEB_SERIES_MAX_POINTS` | 8 / 24 / 4000 | 解析グラフの上限 |
| `WEB_RUNS_MAX_DAYS` | 92 | run 一覧の期間上限 |
| `WEB_EXPORT_MAX_ROWS` / `WEB_EXPORT_MAX_SPAN_DAYS` | 5000000 / 31 | 1 つの CSV の上限（ZIP の一括出力には掛からない） |
| `WEB_TRIP_MAX_POINTS` | 200000 | 走行履歴 1 回の GNSS 点数上限 |
| `WEB_GNSS_BREAK_SECONDS` / `WEB_GNSS_MAX_ACCURACY_M` | 10 / 50 | GNSS 区間の切れ目・除外する精度 |
| `WEB_ADMIN_API_URL` | 空 | 管理 API の内部 URL（例 `http://admin-api:8095`）。空なら管理機能は無効（メニュー非表示、`/api/admin/*` は 404 相当） |
| `WEB_ADMIN_INTERNAL_TOKEN` | 空 | 管理 API へ付ける内部トークン（32 バイト以上、管理 API の `ROMLOGGER_ADMIN_INTERNAL_TOKEN` と同じ値） |
| `WEB_ADMIN_ASSERTION_KEY` | 空 | owner assertion の署名鍵（HS256、32 バイト以上、内部トークンと別の値。管理 API の `ROMLOGGER_ADMIN_WEB_ASSERTION_KEY` と同じ値）。`WEB_ADMIN_API_URL` 設定時は必須 |
| 認証（`WEB_AUTH_DB_PATH`、`WEB_PUBLIC_ORIGIN`、`WEB_SESSION_*`、`WEB_COOKIE_SECURE`、`WEB_OIDC_*`） | — | §7.6 |

解析の安全上限（比較対象 4 件、ペア 20 万件/項目・40 万件/要求、散布図 5,000 点など）は設定ではなくコード定数です。`/api/status` の `limits.analysis` で確認できます。

## 4. 状態確認と障害時

- `GET /api/health`：プロセスの生存のみ（DB に触れない、認証不要）。`WEB_ACCESS_*` を設定したときだけ Access JWT が必要になり、無ければ 403。
- `GET /api/status`：ログインが必要（未ログインは 401）。DB 接続と読み取り契約、`auth.mode`、`admin`。`contract.problems` に理由が出ます（例：`write privilege present: INSERT on v1_values`、`schema version 0009_x is not in the verified list`）。
- Server が新しい migration を入れると Web は「未検証の schema 版」で停止します。新 schema で契約（列）が変わらないことを確認し、`WEB_SCHEMA_VERSIONS` に追加するか、新版の Web を配備します。
- DB 停止時は各画面に「データベースに接続できません」と出ます。Web 側で復旧操作は不要です（プールが再接続）。

## 5. 負荷への配慮

- すべての問い合わせは READ ONLY・5 秒上限・接続 4 本まで。重い問い合わせは時間切れ（504）で打ち切られ、取り込み（ingest）を長時間ブロックしません。
- 月カレンダーと期間指定の run 一覧は、期間内の記録数に比例して重くなります（測定は [../progress/W1-overnight.md](../progress/W1-overnight.md)）。長期運用で遅くなった場合は日別集計の materialized view 等を Server 側の別変更として検討します。

## 6. 本番への導入：Server の Compose に重ねる構成（0008→0009 の更新を含む、別承認）

本番では Web を Server の本番 Compose に overlay（`compose.webconsole.yaml`）として重ねます。`compose.production.yaml` 自体は変更しません。**本番での実施はすべてオーナーの承認後**です。§2 の単独 Compose（127.0.0.1:8090）は開発用で、本番には使いません。

| サービス | 役割 | DB ロール | 公開 |
| --- | --- | --- | --- |
| `web` | 閲覧（＋管理画面の中継）、アプリのログイン。auth store は volume `web-auth`（`romlogger-prod_web-auth`） | `romlogger_web`（列単位 SELECT のみ） | 127.0.0.1:18091（任意の HTTPS 入口から専用ホストだけ。例 [cloudflare-access.md](cloudflare-access.md) §B） |
| `admin-api`（profile `admin`） | 車両・端末・ペアリング・計測計画の管理。Web 署名の owner assertion で認証 | `romlogger_admin`（POLICY 表で最小権限） | なし（内部ネットワークのみ） |
| `web-role-setup`（profile `ops`） | `romlogger_web` の作成・権限・パスワード設定（owner の一回実行） | owner | なし |

### 6.1 なぜ api-v1 と product-mcp も同時に更新するか

この PR は DB を `0008_device_enrollment` から `0009_admin_audit` に上げます。Server の `product_v1/store.py` は schema 版を**完全一致**で要求するため、旧イメージの api-v1／product-mcp は 0009 の DB では起動を拒否します（再起動・再作成・ホスト再起動のどれでも止まる）。逆に新イメージは 0008 の DB で起動を拒否します。したがって **migration と api-v1／product-mcp の新イメージへの置き換えは同じ更新窓で行います**。Web と管理 API はその後に起動します（閲覧だけ先行、管理 API は止めたままでも可）。

### 6.2 事前準備（更新窓の前、サービスは止めない）

以下、`C="docker compose -f compose.production.yaml -f compose.webconsole.yaml --env-file .env.production"`、配備ディレクトリで実行します。

1. **現行の記録**：現行の SHA（`git rev-parse HEAD`）、`.env.production` の複製（権限 600、VM 外にも暗号化して保管）、`docker compose ... images` の出力を控える。
2. **バックアップ**：`scripts/ops/romlogger_backup.sh`（age 暗号化必須）で DB の世代を作り、`pg_restore --list` が通ることを確認。MCP の永続ストア（ボリューム `romlogger-prod_product_mcp_store`）も退避する：
   `docker run --rm -v romlogger-prod_product_mcp_store:/d:ro -v <退避先>:/o alpine tar czf /o/mcp_store_<UTC>.tgz -C /d .`（OAuth クライアント登録・付与を含む。共有しない）
3. **コードの更新**：配備用 clone を新 SHA に更新（`umask 022`）。`.env.webconsole.example` の内容を `.env.production` に追記して値を設定する。管理を使わない間は `WEB_ADMIN_API_URL` と `ROMLOGGER_ADMIN_DB_PASSWORD` を空のまま（`romlogger_admin` は作られない）。管理を使うなら `WEB_ADMIN_API_URL=http://admin-api:8095`（必須。空のままだと管理機能は無効で起動する）、`ROMLOGGER_ADMIN_INTERNAL_TOKEN` と `ROMLOGGER_ADMIN_WEB_ASSERTION_KEY`（別々の乱数、各 32 バイト以上）を設定する。旧 `ROMLOGGER_ADMIN_ACCESS_*`・`ROMLOGGER_ADMIN_OWNER_EMAILS` は読まれないので削除する。
4. **新イメージの事前 build**（稼働中のコンテナには影響しない）：`$C --profile ops --profile admin build`。失敗したらここで中止（何も変わっていない）。

### 6.3 更新窓（数分、取り込みと MCP が止まる）

5. `$C stop api-v1 product-mcp`（旧イメージの書き込みを止める。端末は ACK 前のものを再送する）。続けて migration の前に **最終の暗号化バックアップ**を取る（`scripts/ops/romlogger_backup.sh`。停止直前までのコミット済みデータを保護）。鍵・トークン・MCP の署名鍵は変更しない。
6. **migration**：`$C run --rm --no-deps db-setup` が **exit 0** であること（`migrate upgrade` → `migrate check` → `db_roles apply`）。続けて `$C --profile ops run --rm ops`（`schema is current`）、`$C --profile ops run --rm ops python -m product_v1.db_roles check`（`"status": "ok"`）。
   - 失敗した場合：api-v1／product-mcp は止まったまま。原因を直して 6 をやり直すか、§6.5 の全体復旧へ。
7. **Server を新イメージで再作成**：`$C up -d --no-deps --force-recreate api-v1 product-mcp`。
8. **Server の確認**（Web より先）：`curl -fsS http://127.0.0.1:18083/health`、`curl -fsS http://127.0.0.1:18090/healthz`、実経路の API／MCP ホストで既存端末の取り込み（ACK）、ChatGPT／Claude の既存コネクタで MCP の読み取り（再認証が不要であること）、`scripts/ops/romlogger_healthcheck.sh`。ここまでで更新窓は終わり。

### 6.4 Web と管理 API の起動（Server 確認後、いつでも）

9. `$C --profile ops run --rm web-role-setup`（`romlogger_web` の作成・列単位権限・パスワード）。
10. 閲覧のみ：`$C up -d --no-deps web`（volume `web-auth` が作られる）。続けて最初の owner を作る：`$C exec web python -m romlogger_web.auth.cli create-owner --username <name>`（§7.1）。管理も使う：`.env.production` に管理の値を入れて `$C run --rm --no-deps db-setup`（`romlogger_admin` を作る）→ `$C --profile admin up -d --no-deps web admin-api`。管理 API は設定（内部トークン・assertion 鍵など）が 1 つでも欠けると起動しない。
11. 確認（オリジン、loopback）：`curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18091/api/health` が 200、`/api/status` は未ログインなので **401 が正常**。`WEB_ACCESS_*` を設定した場合は JWT が全リクエストに掛かるため `/api/health` も 403 が正常（認証を弱めない）。画面・契約・管理の状態は、SSH トンネル（`ssh -L 18091:127.0.0.1:18091 <vps>`）か HTTPS 入口経由のブラウザで owner としてログインし、`/api/status`（`contract.code=ok`、`auth.mode`、管理を使うなら `admin=ok`）で確認します。

### 6.5 ロールバック（Web だけ戻す／Server 全体を戻す）

| 戻したいもの | 操作 | 影響 |
| --- | --- | --- |
| 管理機能だけ止める | `$C rm -sf admin-api`（または `WEB_ADMIN_API_URL` を空にして `up -d --no-deps web`） | 閲覧・取り込み・MCP は継続。管理メニューが消える |
| Web を止める | `$C rm -sf web admin-api` | api-v1・MCP は継続（0009 のまま）。DB・ボリューム（`web-auth` を含む）は変えない |
| DB ロールだけ外す | owner で `REVOKE ALL ... FROM romlogger_web; DROP ROLE romlogger_web;`（`romlogger_admin` も同様） | 権限のみ。データ表は変えない |
| **Server 全体を更新前に戻す** | 0009 の downgrade は不可（監査履歴を消さないため拒否）。旧 SHA のイメージだけを戻しても 0009 の DB では起動しない。戻すには **6.2 のバックアップを新しい空 DB に復元**し（[production_readiness §7.2](../../../docs/ops/production_readiness.md)）、旧 SHA で再 build・切替える | **更新後に受け取ったデータ（取り込み・MCP の付与変更・監査）は失われる**。最終手段として、オーナー判断で行う |

- **W6 以前の Web イメージに戻すときは、先に Web の外部入口を閉じる**（旧 Web にはアプリのログインが無い）。手順は §6.6 のロールバック。
- どの段階でも既存の DB ボリューム `romlogger-prod_pgdata`、`romlogger-prod_product_mcp_store`、`romlogger-prod_web-auth` を削除しない（`down -v`・`volume rm`・`system prune` をしない）。
- Lab での予行：`UPG_WORK=<作業ディレクトリ> bash scripts/acceptance/web_upgrade_0008_0009.sh`。旧 main（0008）で既存ボリュームを作ってから、上の 2〜10 と Web だけのロールバックを順に行い、データ・端末トークン・MCP 付与の維持と、旧イメージが 0009 を拒否することを確認します（結果は台帳）。

### 6.5.1 0011→0012（ロガー定義XML）の更新

`0012_logger_definitions` は1表の追加だけ。`api-v1`・`product-mcp`・`admin-api`・`web` のイメージと DB を同じ更新窓で入れ替える（§6.2・§6.3 の手順を 0011→0012 に読み替える）。新しい環境変数はない。

- 更新前に全イメージを build し、`api-v1`・`product-mcp`・`admin-api` を止めてから最終バックアップを取る。
- `db-setup`（`migrate upgrade` → `check` → `db_roles apply`）を実行する。apply を省くと、端末 API と管理 API が新しい表を読めない。`romlogger_web` の権限は変わらず、`web-role-setup` の再実行は要らない。
- `.env.production` で `WEB_SCHEMA_VERSIONS` を明示している場合だけ、`0012_logger_definitions` を加える。
- Web の入口が大きな要求本文を通すこと（12 MiB 以上）。`deploy/ingress` の nginx（上限 1 MB）は API と MCP のホスト用で、Web は §B のとおりトンネルから直接 `web` へ届くため変更は要らない。Web を別のリバースプロキシの後ろに置く場合は上限を広げる。
- 自動の down はない。旧イメージは 0012 の DB では起動しないので、戻すには更新前のバックアップを復元する。受信を再開した後は前進修正を選ぶ。

### 6.5.2 0012→0013（記録開始の指示）の更新

`0013_recording_requests` は2表の追加だけで、手順は §6.5.1 と同じ（0012→0013 に読み替える）。`api-v1`・`product-mcp`・`admin-api`・`web` を同じ更新窓で入れ替え、`db_roles apply` を省かない。新しい環境変数はない。`WEB_SCHEMA_VERSIONS` を明示している場合だけ `0013_recording_requests` を加える。

- `db-setup` のイメージも新しい版で build する（`api-v1`・`product-mcp`・`admin-api`・`web`・`ops`・`db-setup`・`mcp-admin`）。
- 0013 の DB で、旧 `api-v1`・`admin-api` は起動を拒否し、旧 `web` は起動するがデータは 503 になる。**#177 以前の `product-mcp` は DB の版を確かめずに起動する**（healthz も 200）ので、入れ替えたイメージの版を必ず確認する。#177 の次の修正から、`product-mcp` も版が違えば起動しない。
- 戻すときは [production_readiness §7.2](../../../docs/ops/production_readiness.md) で復元し、`web-role-setup` も復元先で実行する。本番の VPS では暗号化バックアップを復号できず、所有者の秘密鍵が要る。更新前に戻し方を所有者と確認する。更新後に受け取ったデータは、復元した DB には入らない。
- 2026-12-24 に Lab で 0012→0013（約149万行）と戻しを確認した。停止は、本番の手順なら25〜30秒の計算（DB 約400 MB の場合）。

### 6.5.3 0013→0014（項目ごとの最新値）の更新

`0014_latest_values` は `v1_latest_values` を1表追加し、既存の記録から埋める。既存の表は変わらない。手順は §6.5.2 と同じ（0013→0014 に読み替える）。0012 からは 0013 と続けて1回で適用できる。

- `api-v1` を止めてから適用する。埋める時間は記録の量による（開発環境で30万件・183万値に約10秒）。
- `db_roles apply` を省くと、`api-v1` が新しい表に書けず受信が失敗する。`romlogger_web` の権限は変わらない。
- `WEB_SCHEMA_VERSIONS` を明示している場合だけ `0014_latest_values` を加える。旧イメージは 0014 の DB では起動しない。
- `v1_records` や `v1_values` を SQL で直接変更すると、`v1_latest_values` は追従しない。

### 6.5.4 0014→0016（サーバー設定）の更新

`0016_server_settings` は `v1_server_settings` を1表追加するだけで、手順は §6.5.2 と同じ。`api-v1`・`product-mcp`・`admin-api`・`web` を同じ更新窓で入れ替え、`db_roles apply` を省かない（管理ロールの権限が増える。[管理 API §7](../../../docs/interfaces/admin_api_v1.md)）。

- 新しい環境変数は要らない。`.env.production` の値が優先するので、公開 URL・配送・MCP の動きは変わらない。
- `WEB_SCHEMA_VERSIONS` を明示している場合だけ `0016_server_settings` を加える。
- 旧 `compose.yaml`（PoC）は `compose.poc.yaml` に改名した。本番は `compose.production.yaml` を明示しているので影響しない。**本番のディレクトリで `-f` なしの `docker compose up` を実行しない**（別の `romlogger` プロジェクトが新しく起動する）。

### 6.5.5 0016→0018（車両の削除と復元、端末名）の更新

`0018_vehicle_device_admin` は `v1_vehicles.removed_at` と `v1_devices.display_name` を追加する。既存の車両はすべて表示されたまま。手順は §6.5.2 と同じで、`api-v1`・`product-mcp`・`admin-api`・`web` を同じ更新窓で入れ替え、`db_roles apply` を省かない（管理ロールがこれらの列を更新する）。

- **migration の後に `web-role-setup` も実行する**（`--profile ops run --rm web-role-setup`）。`romlogger_web` がこれらの列を読むため、省くと Web のデータは 503 になる。単独構成（`compose.yaml`）では自動で行う。
- `WEB_SCHEMA_VERSIONS` を明示している場合は `0018_vehicle_device_admin` を加える。新しい Web は 0016 以前の DB では動かない。

### 6.5.6 0018→0019（車両ごとの権限）の更新

`0019_vehicle_access` は `v1_vehicle_access` を1表と、`v1_enrollment_codes.issued_by`・`v1_devices.registered_by` を追加する。既存の記録は変わらない。手順は §6.5.5 と同じで、`api-v1`・`product-mcp`・`admin-api`・`web` を同じ更新窓で入れ替え、`db_roles apply` と `web-role-setup` を省かない。0016 からは 0018 と続けて1回で適用できる。

- **オーナー以外の利用者は、更新直後はどの車両も見えない。** オーナーが車両の詳細画面の「共有」で割り当てる。AI 接続も同じ画面で許可し直す（[車両ごとの権限 §5・§9](../../../docs/interfaces/vehicle_access_v1.md)）。
- `WEB_SCHEMA_VERSIONS` を明示している場合は `0019_vehicle_access` を加える。旧イメージは 0019 の DB では起動しない。

### 6.5.7 0019→0020（10秒ごとの集計）の更新

`0020_value_buckets` は `v1_value_buckets` を1表追加し、既存の記録から埋める。既存の表は変わらない。手順と注意は §6.5.3 と同じ（0019→0020 に読み替える）。

- `api-v1` を止めてから適用する。埋める時間は開発環境で53万件・約557万値に約5秒（本番では未測定）。
- `db_roles apply` を省くと、`api-v1` が新しい表に書けず受信が失敗する。
- `v1_records` や `v1_values` を SQL で直接変更すると、`v1_value_buckets` は追従しない。

### 6.5.8 0020→0021（区間ごとの件数と時刻）の更新

`0021_segment_summary` は `v1_segment_summary` を1表と、gap/event だけの索引 `v1_records_marker_time` を追加し、表を既存の記録から埋める。既存の表は変わらない。手順は §6.5.5 と同じで、`api-v1`・`product-mcp`・`admin-api`・`web` を同じ更新窓で入れ替え、`db_roles apply` と `web-role-setup` を省かない。0019 からは 0020 と続けて1回で適用できる。

- `api-v1` を止めてから適用する。埋める時間は開発環境で約18万件に0.1秒（本番では未測定）。
- 新しい Web は 0020 以前の DB では動かない。`WEB_SCHEMA_VERSIONS` を明示している場合は `0021_segment_summary` を加える。
- `v1_records` を SQL で直接変更すると、`v1_segment_summary` は追従しない。

### 6.5.9 0021→0022（グラフ用の索引）の更新

`0022_run_time_index` は索引 `v1_records_run_time` を追加し、`v1_records` と `v1_values` の autovacuum を新しい記録の2%ごとに動くようにする（既定は20%）。表のデータと権限は変わらない。手順は §6.5.5 と同じで、`api-v1`・`product-mcp`・`admin-api`・`web` を同じ更新窓で入れ替える。

- `api-v1` を止めてから適用する（索引を作る間は受信を書き込めない）。作る時間は開発環境で約18万件に約0.2秒、索引は約23 MB（本番では未測定）。
- `WEB_SCHEMA_VERSIONS` を明示している場合は `0022_run_time_index` を加える。
- 更新直後に `VACUUM (ANALYZE, PARALLEL 0) v1_records, v1_values` を1回実行すると、すぐに速くなる。実行しなくても autovacuum が後から行う。`PARALLEL 0` を省くと、DB コンテナの共有メモリー（既定 64 MB）が足りずに失敗する。

### 6.5.10 「点検」の追加（DB の版は変わらない）

Web の「点検」は `v1_value_buckets` も読む。DB が `0022_run_time_index` のままでも、**新しい `web` に入れ替える前に、新しいコードの `web-role-setup` を実行する**。省くと Web のデータは 503 になる。旧 `web` は、この権限が付くと契約の検査で止まるので、続けて `web` を入れ替え、戻すときは旧コードの `web-role-setup` も実行する。`product-mcp` も入れ替える（`check_drive`）。

### 6.6 #139 の構成（0009 稼働中・Web は loopback の閲覧のみ）からの移行（W6、別承認）

#139 時点の本番は DB `0009_admin_audit`、api-v1／product-mcp は 0009 用イメージ、Web は W6 以前（アプリのログインなし）の閲覧だけを 127.0.0.1:18091 で起動、管理 API と外部公開は未設定です。W6 は **migration を追加しない**ので、DB・api-v1・product-mcp は触らず、Web（と任意で admin-api）だけを入れ替えます。取り込み・MCP は止まりません。

1. **記録とバックアップ**：現行 SHA、`docker compose ... images`、`.env.production` の複製（600）。DB の暗号化バックアップ（`scripts/ops/romlogger_backup.sh`）は念のため取る（W6 は DB を変えない）。
2. **コード更新と事前 build**：配備用 clone を新 SHA に更新し `$C build web`（管理も使うなら `$C --profile admin build web admin-api`）。稼働中のコンテナには影響しない。
3. **設定**：`.env.webconsole.example` を見て `.env.production` に追記。管理を使うなら `ROMLOGGER_ADMIN_WEB_ASSERTION_KEY`（内部トークンと別の乱数）。HTTPS 入口を作るなら `WEB_PUBLIC_ORIGIN=https://<web host>`、SSO を使うなら `WEB_OIDC_*`（§7.4。最初は local のままでよい）。旧 `ROMLOGGER_ADMIN_ACCESS_*`・`ROMLOGGER_ADMIN_OWNER_EMAILS` は削除。
4. **Web だけ再作成**：`$C up -d --no-deps web`（volume `web-auth` が新規作成される。api-v1／product-mcp は再作成しない）。
5. **最初の owner**：`$C exec web python -m romlogger_web.auth.cli create-owner --username <name>`。
6. **確認（loopback）**：`/api/health` 200、未ログインの `/api/status` 401。SSH トンネル経由のブラウザ（`http://127.0.0.1:18091/`）で owner ログイン → 既存データの表示、`contract.code=ok`。平文 HTTP の loopback でも、主要ブラウザは `localhost`／`127.0.0.1` を安全な origin として扱うので Secure Cookie でログインできる（できない場合も `WEB_COOKIE_SECURE=false` にせず、HTTPS 入口で確認する）。
7. **（任意）管理**：§6.4 の 10 の管理手順（`db-setup` で `romlogger_admin`、`--profile admin up -d --no-deps web admin-api`）。owner で車両・端末画面が開き、viewer では管理メニューが出ないこと。
8. **（任意・別承認）公開**：HTTPS 入口（[cloudflare-access.md](cloudflare-access.md) の例など）を追加し、`WEB_PUBLIC_ORIGIN` を設定して `up -d --no-deps web`。

**ロールバック**（W6 以前の Web イメージにはアプリのログインが無いので、**外部から届かない状態にしてから**戻す）：

1. **Web の外部入口を先に閉じる**（8 で公開している場合）：Tunnel の Web 専用 route（`<web host>`）を無効化または削除する（Access だけに頼らない）。API／MCP ホストの route は触らない。`https://<web host>/` に外部から届かない（DNS 不解決・404・530 など、オリジンの画面もデータも返らない）ことを実経路で確認する。nginx など別の入口なら、その Web 用 server/location を止める。
2. `$C rm -sf web admin-api` のあと、旧 SHA の clone（または旧イメージの tag）で `up -d --no-deps web`。旧 Web は **127.0.0.1:18091 の loopback 閲覧だけ**で使い、この状態では Web 用の入口を作らない・戻さない。DB は変わっていないので旧 Web はそのまま動く。volume `web-auth` は残す（再度前進したとき、作った owner・設定がそのまま使える）。
3. **再公開は W6（認証あり）の Web に戻してから**：4〜6 をやり直し、loopback で未ログインの `/api/status` が 401 になることを確認してから、[cloudflare-access.md](cloudflare-access.md) B の手順（HTTPS 強制とキャッシュ回避を route より先に設定）で route を戻し、実経路で HTTPS への転送と未ログイン 401 を確かめる。

Lab での予行：`UPG_WORK=<作業ディレクトリ> bash scripts/acceptance/web_w6_upgrade.sh`（既存 0009 環境 → W6 Web、Server 継続、再起動・バックアップ、Web だけのロールバックと再前進）。

## 7. 認証（W6）

契約は [web_auth_v1](../../../docs/interfaces/web_auth_v1.md)、API は [../api.md](../api.md)「認証 API」。CLI はすべてサーバー上で、Web と同じ環境変数で実行します：

```bash
W="docker compose exec web python -m romlogger_web.auth.cli"      # 単独 Compose（§2）
# 本番 overlay：W="$C exec web python -m romlogger_web.auth.cli"
```

パスワードは非表示入力（2 回）か、group/other が読めないファイル（`--password-file`、`chmod 600`）。12〜256 文字。CLI はパスワード・ハッシュ・トークンを表示しません。CLI が使えるのはサーバーにログインできる管理者だけで、Web には初期設定画面・既定の資格情報・認証の迂回経路はありません。

### 7.1 最初の owner

```bash
$W create-owner --username <name>
$W status          # mode・利用者・SSO 紐付け・有効セッション数・ロック数（秘密なし）
```

owner がいない間、ログイン画面は「初期設定が必要です」と出るだけで、データ API はすべて 401 です。既存の auth store があれば再初期化しません。

### 7.2 日常の運用

| 作業 | コマンド | 備考 |
| --- | --- | --- |
| 利用者を追加（車両は画面で共有する） | `$W add-user --username <name> --role viewer` | `--role owner` で owner も追加できる。`--no-password` は SSO 専用（紐付けが必要） |
| パスワード再設定 | `$W set-password --username <name>` | 本人の全セッション失効・ロック解除。本人は画面右上のメニューからも変更できる（現在のパスワードが必要） |
| ロック解除 | `$W unlock --username <name>`（全員は `--all`） | 15 分で 5 回（ユーザー名）／30 回（接続元）失敗で 15 分ロック。時間経過でも解除 |
| 無効化・再有効化 | `$W disable-user --username <name>`／`enable-user` | 無効化で全セッション失効 |
| セッションを切る | `$W revoke-sessions --username <name>`（全員は `--all`） | |

逆プロキシの背後では接続元が全員同じアドレスに見えるため、接続元ごとの制限は全利用者で共有されます（台帳 P2）。ロックされたら `unlock --all`。

### 7.3 セッション・origin

- `WEB_SESSION_MAX_HOURS`（既定 12、絶対期限）、`WEB_SESSION_IDLE_MINUTES`（既定 120、無操作期限）。
- セッションは auth store に保存されるので、Web の再起動・再作成・イメージ更新の後も有効です（volume を消さない限り）。失効するのはログアウト、期限、パスワード変更、無効化、モード変更（許可されなくなった方式）、OIDC の issuer／client_id の変更（OIDC セッション）、`revoke-sessions`。ログイン試行の記録・ロック、モード、SSO 紐付けも再起動後に残ります。
- `WEB_PUBLIC_ORIGIN=https://<web host>`：HTTPS 入口の origin。設定すると POST の `Origin` がこの値と完全一致しなければ 403。入口を置くときは設定してください（未設定時は `Host` と比較）。
- Cookie は `__Host-rl_session`（Secure・HttpOnly・SameSite=Lax）。`WEB_COOKIE_SECURE=false` は隔離 loopback の試験専用で、本番では設定しません（`/api/status` の `auth.insecure_cookie` が true になる）。

### 7.4 汎用 OIDC SSO の設定

1. **IdP に Web 専用のアプリを登録**（MCP 用のアプリ登録とは別。同じ tenant でもよいが、MCP の client・secret・role は流用しない）。
   - 種類：Web（confidential client、client secret あり）。secret なしの public client＋PKCE も可。
   - redirect URI：**`https://<web host>/api/auth/oidc/callback`**（完全一致。末尾 `/` なし）。
   - scope：`openid profile`（メールは使わない。識別子は `(issuer, sub)`）。
   - client secret は有効期限を控え、期限前に更新する（期限切れでは SSO ログインができなくなる。§7.5）。
2. **環境変数**（`.env.production`、Git 管理外）：
   ```
   WEB_PUBLIC_ORIGIN=https://web.example.invalid
   WEB_OIDC_ISSUER=https://idp.example.invalid/<tenant>/v2.0       # https 必須。discovery の issuer と一致すること
   WEB_OIDC_CLIENT_ID=<client id>
   WEB_OIDC_CLIENT_SECRET_FILE=/run/secrets/web_oidc_client_secret  # または WEB_OIDC_CLIENT_SECRET（どちらか一方）
   WEB_OIDC_REDIRECT_URI=https://web.example.invalid/api/auth/oidc/callback
   WEB_OIDC_SCOPES=openid profile
   WEB_OIDC_LABEL=SSO                                                # ボタンの表示名（1〜40 文字）
   # WEB_OIDC_CA_FILE=...（社内 CA の場合のみ）
   ```
   `ISSUER`・`CLIENT_ID`・`REDIRECT_URI` は 3 つ揃って有効。Web UI からは変更できません（表示のみ、secret は「設定済み」かだけ）。`$C up -d --no-deps web` で反映。
3. **local → hybrid**：owner でログインし「アクセス設定」でモードを `hybrid`（または `$W set-mode hybrid`）。ログイン画面にパスワードと SSO ボタンの両方が出ます。
4. **自分の SSO を紐付けて確認**：「アクセス設定」の「SSO を紐付け」→ IdP で認証 → 戻ると紐付け済み。この紐付け（IdP でのコード交換と ID トークン検証の完了）か、SSO ボタンでのログイン成功で「確認済み（sso_verified）」になります（[web_auth_v1](../../../docs/interfaces/web_auth_v1.md)）。CLI の `link-oidc` だけでは未確認です。他の利用者は本人が同じ操作をするか、管理者が `$W link-oidc --username <name> --subject <IdP の sub>`（初回 SSO ログインで確認済みになる）。紐付け先の `sub` を別の値に替えると（画面・CLI とも）、その利用者の既存の SSO セッションは同時に失効します（パスワードでのセッションは残る）。メールアドレスの一致で自動紐付けはしません。未登録の SSO 利用者はログインできません（`sso_not_registered`）。
5. **hybrid → sso_only**（任意）：操作者本人の SSO が確認済みのときだけ画面で切替可能（未確認は 409 `sso_not_verified`）。切替でローカルのパスワードでのセッションは失効し、ログイン画面からパスワード入力が消え、サーバー側でも local ログインを拒否します（403 `local_disabled`）。

### 7.5 例：Microsoft Entra ID（実 Entra は NOT RUN。オーナー立会いで確認する）

- Entra 管理センター → アプリの登録 → 新規登録：Web Console **専用**の登録を作る（MCP 用の既存登録とは別）。サポートするアカウントは「この組織ディレクトリのみ」。
- プラットフォーム「Web」に redirect URI `https://<web host>/api/auth/oidc/callback` を追加（SPA プラットフォームではない）。
- 証明書とシークレット → クライアントシークレットを作成し、**有効期限を運用カレンダーに登録**、値は `WEB_OIDC_CLIENT_SECRET_FILE` のファイル（600）へ。
- `WEB_OIDC_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0`、`WEB_OIDC_CLIENT_ID=<アプリケーション (クライアント) ID>`、scope `openid profile`。
- 確認する項目：discovery の `issuer` が設定値と一致すること、ID トークンの `aud`＝client ID、紐付けに使う `sub`（アプリごとに異なる値）、secret 期限切れ時に SSO が拒否され `set-mode local` で戻せること。
- **`sso_only` にする前に**、`hybrid` のまま「SSO を紐付け」→ ログアウト → SSO ボタンでのログイン成功までを実 Entra で確認する（紐付けだけで sso_verified にはなるが、実際のログイン経路と secret・redirect URI の誤りはログインで初めて分かる）。失敗したら `hybrid`／`local` のまま原因を直す。
- 本スプリントでは模擬 IdP だけで検証しています。実 Entra での動作は未確認です。

### 7.6 環境変数（認証）

| 変数 | 既定 | 説明 |
| --- | --- | --- |
| `WEB_AUTH_DB_PATH` | `/data/auth.sqlite3` | auth store。書けなければ起動しない |
| `WEB_PUBLIC_ORIGIN` | 空 | HTTPS 入口の origin（§7.3） |
| `WEB_SESSION_MAX_HOURS` / `WEB_SESSION_IDLE_MINUTES` | 12 / 120 | セッション期限 |
| `WEB_COOKIE_SECURE` | `true` | `false` は隔離 loopback 試験専用 |
| `WEB_OIDC_ISSUER` / `WEB_OIDC_CLIENT_ID` / `WEB_OIDC_REDIRECT_URI` | 空 | 3 つ揃うと OIDC 有効 |
| `WEB_OIDC_CLIENT_SECRET` / `WEB_OIDC_CLIENT_SECRET_FILE` | 空 | どちらか一方。無ければ public client＋PKCE |
| `WEB_OIDC_SCOPES` / `WEB_OIDC_LABEL` | `openid profile` / `SSO` | `openid` 必須 |
| `WEB_OIDC_CA_FILE` | 空 | IdP の TLS を独自 CA で検証する場合 |
| `WEB_OIDC_ALLOW_INSECURE_LOOPBACK` | `false` | 隔離試験の模擬 IdP（http://127.0.0.1）専用。本番では設定しない |

### 7.7 緊急時の復旧（IdP 障害・secret 期限切れ・設定ミス）

IdP や設定に問題があっても、Web は **自動で local に戻しません**（fail closed）。サーバー管理者が明示的に戻します：

```bash
docker compose -f compose.production.yaml -f compose.webconsole.yaml --env-file .env.production \
  exec web python -m romlogger_web.auth.cli set-mode local
```

OIDC のセッションは失効し、パスワードを持つ利用者が local でログインできます。owner のパスワードが不明なら `set-password --username <name>`、ロック中なら `unlock`。IdP が直ったら §7.4 の 3〜5 をやり直します。IdP が止まっている間も、起動済みの Web が SSO の開始（IdP への遷移）を受け付けることはありますが、ログインは完了しません（台帳 D8）。

### 7.8 auth store のバックアップと復元

```bash
$W backup --out /data/auth-backup-<UTC>.sqlite3          # SQLite online backup、0600、既存ファイルは上書きしない（稼働中に可）
docker compose cp web:/data/auth-backup-<UTC>.sqlite3 ./  # ホストへ取り出し、DB バックアップと同様に暗号化して保管
docker compose exec web rm /data/auth-backup-<UTC>.sqlite3
```

中身はパスワードハッシュ・セッション（SHA-256）・SSO 紐付け・認証監査です。平文のパスワードや secret は含みませんが、共有しないでください。

復元（Web を止めて、volume 内のファイルを置き換える）：

```bash
$C stop web
docker run --rm -v romlogger-prod_web-auth:/data -v "$PWD":/b:ro alpine sh -c \
  'rm -f /data/auth.sqlite3-wal /data/auth.sqlite3-shm && cp /b/auth-backup-<UTC>.sqlite3 /data/auth.sqlite3 && chown 10001:10001 /data/auth.sqlite3 && chmod 600 /data/auth.sqlite3'
$C start web
$W status
```

単独 Compose の volume 名は `romlogger-web_web-auth`。復元するとバックアップ以降の利用者追加・パスワード変更・セッションは失われます（必要なら `revoke-sessions --all` で全員を再ログインさせる）。auth store を失った場合は、新しい空の store で §7.1 から作り直せます（製品データには影響しない）。
