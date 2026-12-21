# Web Console W1〜W4 共有契約（統括所有）

| 項目 | 内容 |
| --- | --- |
| 版 | v0.2（2026-12-21、統括スレッド。v0.2：Web のモジュール構成 `81bd149`、管理 API `/healthz`） |
| 指示書 | [2026-12-21_WEB_W1-W4_parallel.md](../instructions/2026-12-21_WEB_W1-W4_parallel.md) |
| 統合ブランチ | `sprint/web-console-w1-w4`（最新 main `d20e085` 起点、PR #127 の `98cc2f0` を merge 済み、`webconsole/` に配置） |
| 子タスクの branch | `task/web-<id>`（例 `task/web-w3a-admin-api`）。Draft PR の base は `sprint/web-console-w1-w4` |
| 台帳 | [webconsole/docs/progress/WEB_W1-W4.md](../../webconsole/docs/progress/WEB_W1-W4.md) |

> **認証は W6（#140）で [web_auth_v1.md](web_auth_v1.md) に置き換え**（アプリ自身のログイン、管理 API は Web 署名 assertion）。本書の Access JWT／アプリログインなしの記述は履歴です。

この文書は、並列タスクが同じファイルを同時に編集しないための所有者と、タスク間の接続口を決めます。変更が必要なら統括に依頼し、統括が版を上げます。

## 1. 所有者（このファイル群を変更してよいのは所有者だけ）

| 範囲 | 所有者 |
| --- | --- |
| `webconsole/` の骨格：`frontend/src/app/`（shell・nav・router・機能登録）、`frontend/src/shared/`、`backend/romlogger_web/{app,config,db,contract,access,admin_client}.py`、`webconsole/Dockerfile`、compose、CI、`docs/architecture.md`、台帳 | 統括 |
| `frontend/src/features/analysis/`、`backend/romlogger_web/routes/analysis.py`、`backend/romlogger_web/queries/series.py`（と新規の解析用 queries） | W2-A |
| `frontend/src/features/export/`、`backend/romlogger_web/routes/export.py`、`backend/romlogger_web/queries/export.py` | W2-B |
| `product_v1/admin_api/` の `audit.py`・`routers/vehicles.py`・`routers/devices.py`・`routers/enrollment.py`、`product_v1/db_roles.py`、migration `0009_*`、`docs/interfaces/admin_api_v1.md`。骨格 `app.py`・`auth.py`・`errors.py`（統括が `898b99e` で作成）は W3-A が引き継いで変更してよい（W4-A は変更しない） | W3-A |
| `frontend/src/features/vehicles/`（`app/features.ts` への 1 行登録を含む） | W3-B |
| `product_v1/admin_api/routers/plans.py`、`docs/interfaces/admin_api_v1_plans.md`、migration `0010_*`（必要な場合のみ） | W4-A |
| `frontend/src/features/plans/`（`app/features.ts` への 1 行登録を含む） | W4-B |
| 既存 `product_v1/{enrollment,credentials,measurement/*}.py` | 原則変更しない。業務ルールの共通化で変更が要る場合は担当（W3-A／W4-A）が最小限で行い、PR に理由を書く |
| `compose.production.yaml`、既存 migration | 変更禁止 |

`product_v1/admin_api/app.py` のルーター登録リストに W4-A が 1 行追加するのは可（衝突は統括が解消）。W4-A が DB 権限を必要とする場合は W3-A に依頼する（`db_roles.py` は W3-A だけが編集）。

## 2. migration

- `0009_*`（down=`0008_device_enrollment`）：W3-A。監査表など管理 API に必要な最小限。
- `0010_*`（down=`0009_*`）：W4-A。不要なら作らない（既存 0006 の表と関数で足りる見込み）。
- 既存 migration は編集しない。新しい `v1_` 表を作ったら `db_roles.py` の POLICY を同じ PR で更新する（POLICY に無い表は fail closed）。
- Web 読み取りロール `romlogger_web` の列単位 GRANT は `webconsole/contract/romlogger_web_role.sql`（統括）。新しい表を Web に見せる場合は統括に依頼。

## 3. 管理 API（Server 側、`product_v1/admin_api/`）

- 骨格は `898b99e`（`create_app`、`auth.require_owner`、`errors.AdminHTTPError`、`/admin/v1/me`、試験ヘルパー `tests/admin_api_keys.py`）。ルーターは `APIRouter(prefix="/admin/v1", dependencies=[Depends(require_owner)])` で作り、`app._routers()` に登録する（依存が無いルーターは起動時に拒否）。
- 独立した小さな FastAPI サービス。`uvicorn --factory product_v1.admin_api.app:create_app`。`ROMLOGGER_ADMIN_API_ENABLED=true` でなければ起動を拒否する（既存 API・MCP・ingest は一切変更せず、管理 API を止めても取り込み・MCP は継続）。
- 待受は内部 network のみ（既定ポート 8095、ホストへ公開しない。Lab の試験だけ loopback に出してよい）。
- DB は専用ロール `romlogger_admin`（W3-A が `db_roles.py` に追加。app/mcp/owner とは別、必要な表・列だけ）。秘密（DB パスワード、enrollment secret、JWKS 設定）は管理 API コンテナにだけ渡し、Web コンテナには渡さない。
- **（W6-C #140 で置換：以下の Access JWT 方式は廃止。現行は [admin_api_v1](admin_api_v1.md) §1.2／[web_auth_v1](web_auth_v1.md) §6 の Web 署名 assertion）**
- **認証（fail closed）**：すべてのリクエストで `Cf-Access-Jwt-Assertion` を検証する。RS256 のみ、JWKS は `ROMLOGGER_ADMIN_ACCESS_JWKS_URL`（本番：`https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`）または `ROMLOGGER_ADMIN_ACCESS_JWKS_FILE`（試験・Lab：一時生成した鍵）、`ROMLOGGER_ADMIN_ACCESS_AUD`、`ROMLOGGER_ADMIN_ACCESS_ISSUER`、`exp`/`nbf`。さらに `email` クレームが `ROMLOGGER_ADMIN_OWNER_EMAILS`（カンマ区切り）に含まれること。どれかが未設定・不一致なら 401/403。偽認証モードは作らない（試験は鍵を生成して正規に署名する）。
- 多層防御として `X-RomLogger-Admin-Client` ヘッダーに `ROMLOGGER_ADMIN_INTERNAL_TOKEN`（32 バイト以上）と同じ値を要求する（Web の管理クライアントだけが持つ）。比較は定数時間。
- 認証後の呼び出し主体は `product_v1.principal.Principal(subject="access:" + sub, roles={"reader","planner","approver","admin"}, vehicle_ids=<DB の全車両>)`。既存の service/approval 関数はこの Principal で呼ぶ（HTTP 層で業務ルール・状態遷移を再実装しない）。依存関数は `product_v1/admin_api/auth.py` の `require_owner`（FastAPI `Depends`）。
- 変更系は POST のみ、`Content-Type: application/json` 必須。GET で状態を変えない。CORS は付けない。全応答 `Cache-Control: no-store`。
- エラーは `{"error": {"code": "...", "message": "..."}}`。秘密値・コード・トークン・JWT を含めない。アクセスログは無効。
- 監査：`product_v1/admin_api/audit.py` の `record(db, principal, action, target_kind, target_id, result)`（W3-A 提供、W4-A も使う）。記録するのは時刻・操作・対象 ID・結果・subject のハッシュ。秘密値・ペアリングコード・トークン・メールアドレスは記録しない。
- エンドポイント（詳細は各担当の契約文書で確定）：
  - W3-A（`admin_api_v1.md`）：`GET /admin/v1/vehicles`、`POST /admin/v1/vehicles`、`GET /admin/v1/devices`、`POST /admin/v1/devices/{id}/revoke`、`POST /admin/v1/enrollment-codes`、`GET /admin/v1/vehicles/{id}/enrollment-codes`、`POST /admin/v1/vehicles/{id}/enrollment-codes/revoke`、`GET /admin/v1/me`（認証確認用、subject の表示用短縮値と権限）。
  - W4-A（`admin_api_v1_plans.md`）：`GET /admin/v1/vehicles/{id}/plannable-parameters`、`GET /admin/v1/plans?vehicle_id=&state=`、`GET /admin/v1/plans/{id}`、`POST /admin/v1/plans`（下書き）、`POST /admin/v1/plans/{id}/approve`（`confirm_hash` 必須）、`.../reject`、`.../revoke`、`.../issue`（模擬端末のみ）。

## 4. Web 側の管理クライアント（統括）

- Web backend の `/api/admin/{path}` が管理 API の `/admin/v1/{path}` へ転送する（`admin_client.py`）。転送するのは GET と POST だけ、パスは `^[a-z0-9-]+(/[A-Za-z0-9-]+)*$` に限る。転送するヘッダーは `Cf-Access-Jwt-Assertion`、`Content-Type`、`X-RomLogger-Admin-Client`（Web が付与）だけ。メールアドレス等のヘッダーは転送しない。
- 実装は `81bd149`（`webconsole/backend/romlogger_web/admin_client.py`、`webconsole/frontend/src/shared/adminClient.ts`、`src/app/features.ts`）。`/api/status.admin` は管理 API の `/healthz`（内部トークンのみ、JWT 不要、利用者情報なし）で判定する。
- `WEB_ADMIN_API_URL` 未設定なら管理機能は無効（`/api/admin/*` は 404、`/api/status.admin = "disabled"`）。到達不能は 503 `admin_unavailable`（タイムアウト 10 秒）。閲覧機能は管理 API の状態に依存しない。
- CSRF：Web は `/api/admin/*` の POST に `Origin` がリクエストのホストと一致すること（無い場合は拒否）、`Content-Type: application/json`、`X-RomLogger-CSRF: 1` を要求する。
- フロント：`src/shared/adminClient.ts`（統括）の `adminGet<T>(path)` / `adminPost<T>(path, body)` を使う。エラーは `AdminError { status, code, message }`。`/api/status` の `admin` で機能の表示・無効化を判断する。
- 機能の追加は `src/app/features.ts` に 1 件登録する（メニュー名・アイコン・ルート・`requiresAdmin`）。

## 5. 試験・受入の分担

- 各タスクは自分の範囲の単体・契約試験を持つ（管理 API は PG16 の使い捨て DB と一時生成の RSA 鍵で JWT を署名）。
- 結合（実 migration からの隔離 PG、既存 Server/MCP/ingest＋Web＋管理 API の同時起動、模擬 Android でのペアリング・計画配送 E2E、管理 API 無効時の閲覧）は W5（統括）。
- 禁止：本番 VPS、Cloudflare・DNS の実設定、実 Entra/ChatGPT/Claude、実 Android・実車・ECU、本番データ・秘密。
