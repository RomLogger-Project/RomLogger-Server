# 運用・設定・停止

> 本書は手順の例です。本番 DB へのロール作成、本番ホストでの起動、Cloudflare の設定・公開は、いずれもオーナーの別承認が必要です。

## 1. 前提

- 既存 PostgreSQL 16（Server の DB）に `romlogger_web` ロールがあること（[../db-read-contract.md](../db-read-contract.md)、`contract/romlogger_web_role.sql` を owner で実行し、パスワードは `\password romlogger_web` で設定）。
- Docker / Docker Compose。Web は 1 コンテナで、Server の Compose とは別プロジェクト（`name: romlogger-web`）です。Server のコンテナ・ボリューム・ネットワークには触れません。

## 2. 起動・停止

```bash
cp .env.example .env              # WEB_DATABASE_URL を設定（.env はコミットしない）
docker compose up -d --build      # 127.0.0.1:${WEB_PORT:-8090} だけで待ち受け
docker compose logs -f web        # アクセスログは無効、エラーのみ
docker compose down               # 停止（DB には何も残らない。Web 側に永続データはない）
```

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
| `WEB_DISPLAY_TZ` | `Asia/Tokyo` | 表示タイムゾーン（IANA 名） |
| `WEB_SCHEMA_VERSIONS` | `0008_device_enrollment,0009_admin_audit` | 検証済みの alembic 版（カンマ区切り）。これ以外では停止 |
| `WEB_ACCESS_TEAM_DOMAIN` / `WEB_ACCESS_AUD` | 空 | 両方設定すると Cloudflare Access JWT を全リクエストで再検証 |
| `WEB_STATEMENT_TIMEOUT_MS` | 5000 | 1 問い合わせの上限 |
| `WEB_DB_POOL_MAX` | 4 | 接続数上限（ロール側 CONNECTION LIMIT 5） |
| `WEB_SERIES_MAX_PARAMS` / `WEB_SERIES_MAX_SPAN_HOURS` / `WEB_SERIES_MAX_POINTS` | 8 / 24 / 4000 | 解析グラフの上限 |
| `WEB_RUNS_MAX_DAYS` | 92 | run 一覧の期間上限 |
| `WEB_EXPORT_MAX_ROWS` / `WEB_EXPORT_MAX_SPAN_DAYS` | 1000000 / 31 | CSV の上限 |
| `WEB_TRIP_MAX_POINTS` | 200000 | 走行履歴 1 回の GNSS 点数上限 |
| `WEB_GNSS_BREAK_SECONDS` / `WEB_GNSS_MAX_ACCURACY_M` | 10 / 50 | GNSS 区間の切れ目・除外する精度 |
| `WEB_ADMIN_API_URL` | 空 | 管理 API の内部 URL（例 `http://admin-api:8095`）。空なら管理機能は無効（メニュー非表示、`/api/admin/*` は 404 相当） |
| `WEB_ADMIN_INTERNAL_TOKEN` | 空 | 管理 API へ付ける内部トークン（32 バイト以上、管理 API の `ROMLOGGER_ADMIN_INTERNAL_TOKEN` と同じ値） |

解析の安全上限（比較対象 4 件、ペア 20 万件/項目・40 万件/要求、散布図 5,000 点など）は設定ではなくコード定数です。`/api/status` の `limits.analysis` で確認できます。

## 4. 状態確認と障害時

- `GET /api/health`：プロセスの生存のみ。
- `GET /api/status`：DB 接続と読み取り契約。`contract.problems` に理由が出ます（例：`write privilege present: INSERT on v1_values`、`schema version 0009_x is not in the verified list`）。
- Server が新しい migration を入れると Web は「未検証の schema 版」で停止します。新 schema で契約（列）が変わらないことを確認し、`WEB_SCHEMA_VERSIONS` に追加するか、新版の Web を配備します。
- DB 停止時は各画面に「データベースに接続できません」と出ます。Web 側で復旧操作は不要です（プールが再接続）。

## 5. 負荷への配慮

- すべての問い合わせは READ ONLY・5 秒上限・接続 4 本まで。重い問い合わせは時間切れ（504）で打ち切られ、取り込み（ingest）を長時間ブロックしません。
- 月カレンダーと期間指定の run 一覧は、期間内の記録数に比例して重くなります（測定は [../progress/W1-overnight.md](../progress/W1-overnight.md)）。長期運用で遅くなった場合は日別集計の materialized view 等を Server 側の別変更として検討します。

## 6. 本番への導入：Server の Compose に重ねる構成（0008→0009 の更新を含む、別承認）

本番では Web を Server の本番 Compose に overlay（`compose.webconsole.yaml`）として重ねます。`compose.production.yaml` 自体は変更しません。**本番での実施はすべてオーナーの承認後**です。§2 の単独 Compose（127.0.0.1:8090）は開発用で、本番には使いません。

| サービス | 役割 | DB ロール | 公開 |
| --- | --- | --- | --- |
| `web` | 閲覧（＋管理画面の中継） | `romlogger_web`（列単位 SELECT のみ） | 127.0.0.1:18091（cloudflared から専用ホストだけ、[cloudflare-access.md](cloudflare-access.md) §B） |
| `admin-api`（profile `admin`） | 車両・端末・ペアリング・計測計画の管理 | `romlogger_admin`（POLICY 表で最小権限） | なし（内部ネットワークのみ） |
| `web-role-setup`（profile `ops`） | `romlogger_web` の作成・権限・パスワード設定（owner の一回実行） | owner | なし |

### 6.1 なぜ api-v1 と product-mcp も同時に更新するか

この PR は DB を `0008_device_enrollment` から `0009_admin_audit` に上げます。Server の `product_v1/store.py` は schema 版を**完全一致**で要求するため、旧イメージの api-v1／product-mcp は 0009 の DB では起動を拒否します（再起動・再作成・ホスト再起動のどれでも止まる）。逆に新イメージは 0008 の DB で起動を拒否します。したがって **migration と api-v1／product-mcp の新イメージへの置き換えは同じ更新窓で行います**。Web と管理 API はその後に起動します（閲覧だけ先行、管理 API は止めたままでも可）。

### 6.2 事前準備（更新窓の前、サービスは止めない）

以下、`C="docker compose -f compose.production.yaml -f compose.webconsole.yaml --env-file .env.production"`、配備ディレクトリで実行します。

1. **現行の記録**：現行の SHA（`git rev-parse HEAD`）、`.env.production` の複製（権限 600、VM 外にも暗号化して保管）、`docker compose ... images` の出力を控える。
2. **バックアップ**：`scripts/ops/romlogger_backup.sh`（age 暗号化必須）で DB の世代を作り、`pg_restore --list` が通ることを確認。MCP の永続ストア（ボリューム `romlogger-prod_product_mcp_store`）も退避する：
   `docker run --rm -v romlogger-prod_product_mcp_store:/d:ro -v <退避先>:/o alpine tar czf /o/mcp_store_<UTC>.tgz -C /d .`（OAuth クライアント登録・付与を含む。共有しない）
3. **コードの更新**：配備用 clone を新 SHA に更新（`umask 022`）。`.env.webconsole.example` の内容を `.env.production` に追記して値を設定する。管理を使わない間は `WEB_ADMIN_API_URL` と `ROMLOGGER_ADMIN_DB_PASSWORD` を空のまま（`romlogger_admin` は作られない）。
4. **新イメージの事前 build**（稼働中のコンテナには影響しない）：`$C --profile ops --profile admin build`。失敗したらここで中止（何も変わっていない）。

### 6.3 更新窓（数分、取り込みと MCP が止まる）

5. `$C stop api-v1 product-mcp`（旧イメージの書き込みを止める。端末は ACK 前のものを再送する）。続けて migration の前に **最終の暗号化バックアップ**を取る（`scripts/ops/romlogger_backup.sh`。停止直前までのコミット済みデータを保護）。鍵・トークン・MCP の署名鍵は変更しない。
6. **migration**：`$C run --rm --no-deps db-setup` が **exit 0** であること（`migrate upgrade` → `migrate check` → `db_roles apply`）。続けて `$C --profile ops run --rm ops`（`schema is current`）、`$C --profile ops run --rm ops python -m product_v1.db_roles check`（`"status": "ok"`）。
   - 失敗した場合：api-v1／product-mcp は止まったまま。原因を直して 6 をやり直すか、§6.5 の全体復旧へ。
7. **Server を新イメージで再作成**：`$C up -d --no-deps --force-recreate api-v1 product-mcp`。
8. **Server の確認**（Web より先）：`curl -fsS http://127.0.0.1:18083/health`、`curl -fsS http://127.0.0.1:18090/healthz`、実経路の API／MCP ホストで既存端末の取り込み（ACK）、ChatGPT／Claude の既存コネクタで MCP の読み取り（再認証が不要であること）、`scripts/ops/romlogger_healthcheck.sh`。ここまでで更新窓は終わり。

### 6.4 Web と管理 API の起動（Server 確認後、いつでも）

9. `$C --profile ops run --rm web-role-setup`（`romlogger_web` の作成・列単位権限・パスワード）。
10. 閲覧のみ：`$C up -d --no-deps web`。管理も使う：`.env.production` に管理の値を入れて `$C run --rm --no-deps db-setup`（`romlogger_admin` を作る）→ `$C --profile admin up -d --no-deps web admin-api`。管理 API は設定が 1 つでも欠けると起動しない。
11. 確認：Access 再検証（`WEB_ACCESS_TEAM_DOMAIN`／`WEB_ACCESS_AUD`）を設定していない間は、オリジンで `curl -s http://127.0.0.1:18091/api/health` が 200。設定後は JWT の検証が全リクエストに掛かるため、オリジンへの `/api/health`・`/api/status` は JWT がないと **どちらも 403 が正常**です（認証を弱めない）。契約・管理の状態は、Access で認証したブラウザから `https://<console-host>/api/status`（`contract.code=ok`、管理を使うなら `admin=ok`）で確認します（[cloudflare-access.md](cloudflare-access.md) §B-6）。

### 6.5 ロールバック（Web だけ戻す／Server 全体を戻す）

| 戻したいもの | 操作 | 影響 |
| --- | --- | --- |
| 管理機能だけ止める | `$C rm -sf admin-api`（または `WEB_ADMIN_API_URL` を空にして `up -d --no-deps web`） | 閲覧・取り込み・MCP は継続。管理メニューが消える |
| Web を止める | `$C rm -sf web admin-api` | api-v1・MCP は継続（0009 のまま）。DB・ボリュームは変えない |
| DB ロールだけ外す | owner で `REVOKE ALL ... FROM romlogger_web; DROP ROLE romlogger_web;`（`romlogger_admin` も同様） | 権限のみ。データ表は変えない |
| **Server 全体を更新前に戻す** | 0009 の downgrade は不可（監査履歴を消さないため拒否）。旧 SHA のイメージだけを戻しても 0009 の DB では起動しない。戻すには **6.2 のバックアップを新しい空 DB に復元**し（[production_readiness §7.2](../../../docs/ops/production_readiness.md)）、旧 SHA で再 build・切替える | **更新後に受け取ったデータ（取り込み・MCP の付与変更・監査）は失われる**。最終手段として、オーナー判断で行う |

- どの段階でも既存の DB ボリューム `romlogger-prod_pgdata` と `romlogger-prod_product_mcp_store` を削除しない（`down -v`・`volume rm`・`system prune` をしない）。
- Lab での予行：`UPG_WORK=<作業ディレクトリ> bash scripts/acceptance/web_upgrade_0008_0009.sh`。旧 main（0008）で既存ボリュームを作ってから、上の 2〜10 と Web だけのロールバックを順に行い、データ・端末トークン・MCP 付与の維持と、旧イメージが 0009 を拒否することを確認します（結果は台帳）。
