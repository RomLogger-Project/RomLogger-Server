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
| `WEB_SCHEMA_VERSIONS` | `0008_device_enrollment` | 検証済みの alembic 版（カンマ区切り）。これ以外では停止 |
| `WEB_ACCESS_TEAM_DOMAIN` / `WEB_ACCESS_AUD` | 空 | 両方設定すると Cloudflare Access JWT を全リクエストで再検証 |
| `WEB_STATEMENT_TIMEOUT_MS` | 5000 | 1 問い合わせの上限 |
| `WEB_DB_POOL_MAX` | 4 | 接続数上限（ロール側 CONNECTION LIMIT 5） |
| `WEB_SERIES_MAX_PARAMS` / `WEB_SERIES_MAX_SPAN_HOURS` / `WEB_SERIES_MAX_POINTS` | 8 / 24 / 4000 | 解析グラフの上限 |
| `WEB_RUNS_MAX_DAYS` | 92 | run 一覧の期間上限 |
| `WEB_EXPORT_MAX_ROWS` / `WEB_EXPORT_MAX_SPAN_DAYS` | 1000000 / 31 | CSV の上限 |
| `WEB_TRIP_MAX_POINTS` | 200000 | 走行履歴 1 回の GNSS 点数上限 |
| `WEB_GNSS_BREAK_SECONDS` / `WEB_GNSS_MAX_ACCURACY_M` | 10 / 50 | GNSS 区間の切れ目・除外する精度 |

## 4. 状態確認と障害時

- `GET /api/health`：プロセスの生存のみ。
- `GET /api/status`：DB 接続と読み取り契約。`contract.problems` に理由が出ます（例：`write privilege present: INSERT on v1_values`、`schema version 0009_x is not in the verified list`）。
- Server が新しい migration を入れると Web は「未検証の schema 版」で停止します。新 schema で契約（列）が変わらないことを確認し、`WEB_SCHEMA_VERSIONS` に追加するか、新版の Web を配備します。
- DB 停止時は各画面に「データベースに接続できません」と出ます。Web 側で復旧操作は不要です（プールが再接続）。

## 5. 負荷への配慮

- すべての問い合わせは READ ONLY・5 秒上限・接続 4 本まで。重い問い合わせは時間切れ（504）で打ち切られ、取り込み（ingest）を長時間ブロックしません。
- 月カレンダーと期間指定の run 一覧は、期間内の記録数に比例して重くなります（測定は [../progress/W1-overnight.md](../progress/W1-overnight.md)）。長期運用で遅くなった場合は日別集計の materialized view 等を Server 側の別変更として検討します。
