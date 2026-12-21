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

## 6. Server の Compose に重ねる構成（W1〜W4 統合後の推奨、別承認）

統合後は Web を Server の本番 Compose に overlay（`compose.webconsole.yaml`）として重ねる構成を推奨します。`compose.production.yaml` 自体は変更しません。適用はオーナーの別承認です。

| サービス | 役割 | DB ロール | 公開 |
| --- | --- | --- | --- |
| `web` | 閲覧（＋管理画面の中継） | `romlogger_web`（列単位 SELECT のみ） | 127.0.0.1:18091（Cloudflare Tunnel＋Access の後ろ） |
| `admin-api`（profile `admin`） | 車両・端末・ペアリング・計測計画の管理 | `romlogger_admin`（POLICY 表で最小権限） | なし（内部ネットワークのみ） |
| `web-role-setup`（profile `ops`） | `romlogger_web` の作成・権限・パスワード設定（owner の一回実行） | owner | なし |

### 導入順

1. `.env.webconsole.example` の内容を `.env.production` に追記し、値を設定（管理を使わないなら `WEB_ADMIN_API_URL` と `ROMLOGGER_ADMIN_DB_PASSWORD` は空のまま）。
2. `docker compose -f compose.production.yaml -f compose.webconsole.yaml --env-file .env.production up -d db-setup`（`ROMLOGGER_ADMIN_DB_PASSWORD` を設定した場合だけ `romlogger_admin` が作られる）。
3. `... --profile ops run --rm web-role-setup`（`romlogger_web`）。
4. 閲覧のみ：`... up -d --build web`。管理も使う：`... --profile admin up -d --build web admin-api`（管理 API は設定が 1 つでも欠けると起動を拒否）。
5. `curl -s http://127.0.0.1:18091/api/status` で `contract.code=ok`、管理を使うなら `admin=ok`。

### ロールバック（段階ごと、データは消さない）

| 戻したいもの | 操作 | 影響 |
| --- | --- | --- |
| 管理機能だけ止める | `... rm -sf admin-api`（または `WEB_ADMIN_API_URL` を空にして `up -d web`） | 閲覧・取り込み・MCP は継続。画面の管理メニューが消え、`/api/status.admin` は `unavailable`/`disabled` |
| Web を止める | `... rm -sf web admin-api` | Server（api-v1・MCP）には影響なし |
| DB ロールを外す | owner で `REVOKE ALL ... FROM romlogger_web; DROP ROLE romlogger_web;`、`romlogger_admin` も同様 | 権限のみ。データ表は変更しない |
| migration 0009 | 下げない（`0009_admin_audit` の downgrade は監査の消失を防ぐため拒否） | 監査表は残す。Web・管理 API を止めても api-v1／MCP は 0009 のまま動作 |

Lab での一式の受入は [lab.md](lab.md) の「W5 統合受入」を参照してください。
