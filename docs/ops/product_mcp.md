# 製品MCP（#70, S3-B）運用ガイド

| 項目 | 内容 |
| --- | --- |
| 対象 | `product_mcp/`（認証付き製品MCP、別プロセス・別イメージ） |
| 状態 | 2026-12-20 実装＋模擬OAuth＋実PG16試験は PASS。その後、専用本番VPSで合成データ限定の公開入口を構築（[VPS 証跡](../handoff/prod_vps_deployment_evidence.md)、実経路は PR #118）。ChatGPT／Claude 実接続（D1〜D6）の現況は [Server MVP 現況 §4](../server_mvp_status.md) を参照（[人間操作手順](product_mcp_entra_chatgpt_setup.md)） |
| 契約 | [共有契約 v0.2](../interfaces/server_s2_s4_shared_contracts.md)、[MCP IF](../interfaces/mcp.md)、[S3-A報告](../research/2026-12-19_mcp_auth_spike.md) |

## 1. 構成

```
ChatGPT/Claude ──HTTPS──> Cloudflare＋cloudflared＋nginx（deploy/ingress/） ──> 127.0.0.1:18090  product-mcp (fastmcp 4.2.10 / mcp 2.4.0)
                                                │  OAuthプロキシ（DCR/CIMD・PKCE S256・同意画面・自前JWT）
                                                │      └─ 上流IdP（Entra ID、単一テナント、静的クライアント1個）
                                                ├─ 付与表 v1_mcp_*（0007_mcp_authz）→ Principal
                                                └─ product_v1.read_model（S2）/ product_v1.measurement（S3-C, draftのみ）
                                                        └─ 同じ PostgreSQL（DATABASE_URL）
```

- 既存PoC（`app/`、匿名合成MCP、`mcp<2`）と製品受信API（`product_v1.api`）の依存・ポート・認証とは分離。`requirements.txt` は変更しない（CIで `mcp<2` を検査）。
- 独自OAuth認可サーバー／broker／Redis／Traefik／Authentikは使わない。TLSは入口で終端し（本番は [deploy/ingress](../../deploy/ingress/README.md) の nginx＋Cloudflare named tunnel）、アプリは特定proxyに依存しない（`MCP_BASE_URL` が外部から見える https origin）。
- 入口からは `/.well-known/*`、`/authorize`、`/token`、`/register`、`/consent`、`/auth/callback`、`/mcp`、`/healthz` を product-mcp に転送する（パス単位で振り分けるより、専用サブドメインごと転送するのが簡単）。

## 2. 認証と認可の分離

| 段階 | 判定者 | 失敗時 |
| --- | --- | --- |
| MCPトークン（署名・issuer・audience=`<base>/mcp`・期限） | FastMCP | HTTP 401 |
| 上流トークン（Entra: JWKS/iss/aud/scp、oidc: id_token の JWKS/iss/aud=client_id/exp） | FastMCP（プロキシが上流トークンを暗号化保存し毎回検証、期限切れは上流refresh） | HTTP 401 |
| サーバー全体の必須スコープ `telemetry.read` | FastMCP | **HTTP 401**（4.2.10 の実挙動。403ではない。§7） |
| ツール別スコープ `plan.draft`（`submit_plan_draft`・`apply_measurement_plan`・`apply_display_preset`・`start_recording`） | FastMCP `require_scopes` | ツールが tools/list に出ず、呼ぶと `Unknown tool`（§7） |
| 役割（reader/planner）・車両 | `product_mcp.authz`＋付与表。`iss|sub` からのみ導出 | ツールエラー `forbidden` / `not_found`（他車両と不存在は同じ） |
| 役割・車両（二重） | 参照層・計画サービス自身 | 同上 |

- トークン内の `roles`/`groups` クレームやリクエスト本文の自己申告は使わない。付与が無い・無効化済みは全拒否（fail closed）。
- `approver`/`admin` を付与表に入れても MCP では無視（承認・配送は S3-C の管理CLIのみ）。
- 車載端末 Bearer（`v1_devices`）は MCP 認証に使えない（別系統）。

## 3. 環境変数

| 変数 | 必須 | 説明 |
| --- | --- | --- |
| `MCP_BASE_URL` | ○ | 外部から見える **https** origin（パスなし）。例 `https://mcp.example.net`。http はループバック＋`MCP_ALLOW_INSECURE_LOOPBACK=1` の試験時のみ |
| `MCP_AUTH_PROVIDER` | | `local`（Web Console の利用者でログイン。`MCP_WEB_URL` と、Web の `WEB_MCP_CLIENT_SECRET` と同じ `MCP_WEB_CLIENT_SECRET` が必要。[契約 §8](../interfaces/web_auth_v1.md)）／`entra`（既定・本番、compose は固定）／`oidc`（汎用OIDC。上流 access token の aud/scope を検証せず id_token で本人確認するため**試験・検証済み互換IdP専用**。`MCP_ALLOW_OIDC_TEST_PROVIDER=1` が無いと起動拒否） |
| `MCP_ENTRA_TENANT_ID` / `MCP_ENTRA_CLIENT_ID` / `MCP_ENTRA_CLIENT_SECRET` | entra時○ | 単一テナントGUID（`common`等は起動拒否）、アプリ登録のID・秘密 |
| `MCP_ENTRA_IDENTIFIER_URI` | | 既定 `api://<client_id>` |
| `MCP_OIDC_CONFIG_URL` / `MCP_OIDC_CLIENT_ID` / `MCP_OIDC_CLIENT_SECRET` | oidc時○ | discovery URL（https）と静的クライアント |
| `MCP_JWT_SIGNING_KEY` | ○ | MCPトークン署名鍵（32文字以上）。**変更すると全セッション失効** |
| `MCP_STORAGE_ENCRYPTION_KEY` | ○ | 永続ストア暗号化（Fernet、32文字以上）。変更すると保存済みクライアント・トークンが読めなくなり再認可が必要 |
| `MCP_STORAGE_DIR` | ○ | 永続ストア（compose では volume `product_mcp_store` → `/data/mcp-store`） |
| `DATABASE_URL` | ○ | 製品PG。付与表と参照層 |
| `READ_CURSOR_SECRET` | ○ | 参照層のcursor署名（32 bytes 以上、S2）。未設定だと複数ページ応答が `unavailable` |
| `MCP_SETTINGS` | | `db` にすると、公開 URL・オン/オフ・接続を許すアプリを Web Console の設定から読む（[単独構成](standalone.md)）。オフの間は `/healthz` 以外 503 |
| `MCP_BACKEND` | | `product`（既定、参照層が無ければ起動拒否）／`mock`（合成データのみ） |
| `MCP_GRANTS` | | `db`（既定）。`static` は試験専用で `MCP_ALLOW_STATIC_GRANTS=1` が必要 |
| `MCP_ALLOWED_REDIRECTS` | | 既定は ChatGPT の2種（`https://chatgpt.com/connector_platform_oauth_redirect`、`https://chatgpt.com/connector/oauth/*`）。設定すると既定を**置き換える**ため、Claude も使う場合は ChatGPT の2種と `https://claude.ai/api/mcp/auth_callback` をカンマ区切りで並べる（[接続手順 F.3](product_mcp_entra_chatgpt_setup.md)）。`.env.production.example` に例がある。DCR クライアントは自分が登録した URI 以外を使えない（#117） |
| `MCP_ACCESS_TOKEN_TTL` | | MCPトークン寿命秒（既定3600）。期限後は refresh |
| `MCP_CLIENT_REGISTRATION_TTL` | | 動的登録（未認証の `/register`）の保持秒（既定 604800=7日）。token取得・refreshのたびに延長、放置された登録は失効 |
| `MCP_ENABLE_CIMD` | | CIMD（URL形式 client_id をサーバーが取得）を有効化。既定 off（DCR のみ）。ChatGPT 実接続で CIMD が必須と判明した場合のみ on |
| `MCP_DATABASE_URL` | | compose 用。MCP 専用の DB 接続（未設定なら `DATABASE_URL`）。本番の `compose.production.yaml` では read＋draft のみの専用ロール `romlogger_mcp` を使う（[本番運用の最小準備 §4](production_readiness.md)） |
| `MCP_MAX_RESPONSE_BYTES` | | ツール応答上限（既定 1 MiB）。超過は `limit_exceeded` |

秘密は `.env`（コミット禁止）またはホストの秘密ストアから注入する。compose は `env_file` を使わず上表の変数だけをコンテナへ渡す（旧PoCの `INGEST_TOKEN` 等は渡らない）。

**公開時の必須設定：** `/register` は未認証で呼べるため、TLS入口でレート制限をかける（例：送信元IPあたり 10回/時、Caddy なら rate_limit モジュール等）。登録はTTLで失効するが、TTL内の大量登録は入口で抑える。鍵生成例：`python -c "import secrets;print(secrets.token_urlsafe(48))"`。

## 4. 起動（ローカル、公開しない）

```bash
python -m product_v1.migrate upgrade          # 0007_mcp_authz を含む
docker compose -f compose.poc.yaml -f compose.product-v1.yaml -f compose.product-mcp.yaml up -d --build product-mcp
curl -s http://127.0.0.1:18090/healthz        # {"status":"ok",...}（DB/付与表に到達できなければ 503）
```

## 5. 利用者の付与（管理CLI、MCPには非公開）

> `MCP_AUTH_PROVIDER=local` でオーナー以外の利用者には、この付与ではなく車両の共有（[車両ごとの権限 §5](../interfaces/vehicle_access_v1.md)）を使います。

1. 利用者がChatGPTで接続し、ツール `get_my_access` を呼ぶ → `subject`（`<issuer>|<sub>`）が表示される（付与前は `granted: false`）。
2. サーバーで付与（下はローカル開発用 Compose の例。**本番では `product-mcp` の実行ロールが付与表を変更できないため**、owner 接続の `--profile ops run --rm mcp-admin …` を使う。[production_readiness §2.1](production_readiness.md)）：

```bash
docker compose ... exec product-mcp python -m product_mcp.admin add-subject  --subject '<subject>' --label owner --actor <自分>
docker compose ... exec product-mcp python -m product_mcp.admin grant-role   --subject '<subject>' --role reader --actor <自分>
docker compose ... exec product-mcp python -m product_mcp.admin grant-role   --subject '<subject>' --role planner --actor <自分>   # 計画draftが必要なら
docker compose ... exec product-mcp python -m product_mcp.admin grant-vehicle --subject '<subject>' --vehicle <vehicle_id> --actor <自分>
```

- 変更は次のツール呼出しから即時反映（トークン期限を待たない）。即時停止は `disable`、復帰は `enable`。
- すべての変更は `v1_mcp_grant_audit`（追記のみ）に actor・操作・時刻付きで残る。

## 6. ツール

| ツール | スコープ | 役割 | 備考 |
| --- | --- | --- | --- |
| `get_my_access` | （認証のみ） | 不要 | 自分の subject・役割・車両数 |
| `list_vehicles` / `get_vehicle_status` / `list_parameters` / `list_measurement_runs` / `query_telemetry` / `get_telemetry_stats` / `check_drive` / `get_drive_report` / `find_moments` | telemetry.read | reader | 契約§3の薄いadapter。`where`/`anchor` は `unsupported` |
| `list_plannable_parameters` / `get_plan_status` | telemetry.read | reader | S3-C が在るときのみ登録 |
| `submit_plan_draft` | telemetry.read＋plan.draft | planner | draft保存のみ。承認・配送・車両適用はしない |
| `apply_measurement_plan` | telemetry.read＋plan.draft | planner | #154。技術検証に合格すると、許可済みの端末へ1回で配送登録する。結果は `get_plan_status` の `outcome`。変更系（`readOnlyHint=false`、いまの項目を置き換えるため `destructiveHint=true`）と宣言しており、クライアントが確認を求めることがある |
| `apply_display_preset` | telemetry.read＋plan.draft | planner | S12。車載端末に**表示する**内容だけを変える（計測は変えない）。内蔵5種または項目指定、計測変更の成功への連動も可。受付は反映ではない。変更系の宣言は上と同じ |
| `get_display_status` | telemetry.read | reader | S12。表示要求の結果（`outcome`・`reason`）と、端末が最後に報告した表示 |
| `start_recording` | telemetry.read＋plan.draft | planner | 端末に記録の開始を頼む（既定2分で無効）。**利用者が頼んだときだけ**呼ぶ。受付は開始ではない。開始すると、通常は位置情報も記録される。遠隔の停止はない |
| `get_recording_status` | telemetry.read | reader | 記録開始の結果と、端末が最後に報告した記録の状態（本人が停止・ECU待ちなど） |

- **`planner` は #154 から実際の計測変更（S12 からは表示変更、2026-12-24 の版からは記録開始も）を許す役割**（スコープ名 `plan.draft` は歴史的な名前）。許可した端末がなければ何も配送されない。下書きだけ許す役割はない。
- 応答は単位・時刻（captured/received）・鮮度・欠測理由・合成フラグを保持。合成は既定で除外。
- エラーは `{"error":{"code","message","details?"}}`。message は固定文、details は `field/max/min/limit/supported` のみ。SQL・token・位置値は返さず、ログにも subject は12桁ハッシュのみ。

## 7. 実測した挙動・制約（fastmcp 4.2.10）

- 上流が `telemetry.read` を付与しなかったトークンは 403 insufficient_scope ではなく **401 invalid_token**（プロキシが必須スコープ欠落を無効トークン扱いするため）。拒否である点は同じ。
- ツール別スコープ不足は HTTP 403 ではなく、ツールが一覧から消え呼出しは `Unknown tool`（stateless JSON 応答時）。ステップアップ認可は発生しない。
- 汎用OIDCモードでは ChatGPT が `openid` を要求しないため、プロキシが上流へ `openid` を自動付加する（`product_mcp/auth.py` の `OpenIdProxy`）。Entra モードは `api://<client_id>/telemetry.read`・`api://<client_id>/plan.draft`・`offline_access` だけを送り、`openid`/`profile` は送らない（本人識別は Entra v2 アクセストークンの `iss`/`sub`。`tests/product_mcp/test_entra_preflight.py` で固定）。
- 永続ストアはファイル（暗号化）で単一プロセス前提。多重起動・水平分割はしない（FileTreeStore はファイルロックなし）。
- アプリ内のレート制限（429）・メトリクスは未実装（#6/#72 の残課題）。`/register` は入口での制限を必須とする（§3）。

## 8. バックアップ・鍵ローテーション

- 付与表は製品PGのバックアップに含まれる。`product_mcp_store` volume は失っても再認可で復旧可能（利用者は ChatGPT で再接続）。
- `MCP_ENTRA_CLIENT_SECRET` は Entra 側で期限前に新秘密を作成→`.env.production` 更新→`docker compose … up -d product-mcp` でコンテナを作り直す（`restart` は env を読み直さない。[接続手順 F.5](product_mcp_entra_chatgpt_setup.md)）。`MCP_JWT_SIGNING_KEY`／`MCP_STORAGE_ENCRYPTION_KEY` の変更は全セッション再認可を伴う（試験で確認）。

## 9. 試験

```bash
python -m venv /tmp/pmcp && /tmp/pmcp/bin/pip install -r product_mcp/requirements-dev.txt
DATABASE_URL=postgresql://... READ_CURSOR_SECRET=<32+> /tmp/pmcp/bin/python -m pytest -v tests/product_mcp
```

既存の `requirements.txt` 環境とは venv を分ける（`mcp` のメジャー版が異なる）。CI は `.github/workflows/product-mcp-ci.yml`。
