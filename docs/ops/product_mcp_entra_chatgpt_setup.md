# 製品MCP：実Entra／ChatGPT接続のための人間操作手順（#70 ゲート）

| 項目 | 内容 |
| --- | --- |
| 版 | 2026-12-20（S3-B）。[S3-A報告 §6](../research/2026-12-19_mcp_auth_spike.md) を製品実装向けに更新 |
| 状態 | すべて **NOT RUN / 人間の操作待ち**。AIは実テナント設定・公開配備・コネクタ追加を行わない |
| 前提 | 合成データ（`MCP_BACKEND=mock`）または合成のみのDBで実施し、実車データで初回接続しない |

実施順に並べる。各手順の結果（秘密を除く）を #70 に記録すると、S3-B の残ゲート判定と S4 最終受入に使える。

## A. Entra ID アプリ登録（テナント管理者）

1. Entra 管理センター → アプリの登録 → 新規登録
   - 名前：任意（例 `RomLogger MCP`）。**この組織ディレクトリのみ（単一テナント）**。
   - リダイレクトURI：プラットフォーム「Web」、`https://<公開ホスト>/auth/callback`（ChatGPT の URL ではない。プロキシの固定コールバック1個）。
2. 証明書とシークレット → 新しいクライアントシークレット（期限を控える）。値は `.env` の `MCP_ENTRA_CLIENT_SECRET` にのみ保存。
3. API の公開 → アプリケーションID URI を `api://<client_id>` に設定 → スコープ追加
   - `telemetry.read`（同意：管理者とユーザー、表示名「RomLogger テレメトリ参照」）
   - `plan.draft`（同意：管理者とユーザー、表示名「RomLogger 計測計画の下書き作成」）
4. マニフェスト：`"requestedAccessTokenVersion": 2`（旧表記 `accessTokenAcceptedVersion: 2`）。
5. エンタープライズアプリケーション → 該当アプリ → プロパティ「割り当てが必要」= はい → ユーザーとグループで本人のみ割り当て。
6. 控える値：テナントID（GUID）→ `MCP_ENTRA_TENANT_ID`、アプリケーション（クライアント）ID → `MCP_ENTRA_CLIENT_ID`。

## B. 公開HTTPSホスト（VPS管理者）

1. 開発用サブドメイン（例 `mcp-dev.<自分のドメイン>`）の DNS を VPS に向ける。
2. 既存TLS入口（Caddy等）に、そのホストの全パスを `127.0.0.1:18090` へ転送する設定を追加（[運用ガイド §1](product_mcp.md)）。既存PoCの `/mcp` 経路とは別ホストにする。
3. VPS の `.env` に [運用ガイド §3](product_mcp.md) の変数を設定（`MCP_BASE_URL=https://mcp-dev.<ドメイン>`、`MCP_AUTH_PROVIDER=entra`、初回は `MCP_BACKEND=mock`）。
4. `python -m product_v1.migrate upgrade` → `docker compose -f compose.yaml -f compose.product-v1.yaml -f compose.product-mcp.yaml up -d --build product-mcp`。
5. 外部から確認：`curl https://<host>/.well-known/oauth-authorization-server` の `issuer` が https で `S256` を含む、`POST https://<host>/mcp`（トークンなし）が 401。

## C. ChatGPT カスタムコネクタ（利用者）

1. ChatGPT（Web）設定 → アプリとコネクタ → 開発者モードを有効化 → 作成。
2. URL：`https://<host>/mcp`、認証：OAuth。クライアント情報は空欄（DCR/CIMD をプロキシが提供）。
3. 画面に表示された redirect URI が `https://chatgpt.com/connector_platform_oauth_redirect` または `https://chatgpt.com/connector/oauth/...` であることを確認（違えば `MCP_ALLOWED_REDIRECTS` に追加し再起動）。
4. 接続 → プロキシの同意画面で承認 → Entra サインイン（本人アカウント）。

## D. 付与と動作確認（利用者＋VPS管理者）

1. ChatGPT 通常チャットで「get_my_access を呼んで」→ `subject` を控える（この時点では `granted: false`、他ツールは `forbidden`）。
2. VPS で [運用ガイド §5](product_mcp.md) の CLI で reader（必要なら planner）と合成車両を付与。
3. 確認項目（結果を記録）：

| # | 確認 | 期待 |
| --- | --- | --- |
| D1 | `list_vehicles`、`get_vehicle_status`（合成） | 付与車両のみ、unit・時刻・stale・synthetic付き |
| D2 | 付与のない別Entraアカウント（割り当て外） | Entraでサインイン拒否、または `forbidden` |
| D3 | `disable` 後に再度呼ぶ | `forbidden`（トークン期限を待たない） |
| D4 | 1時間以上後（MCPトークン期限後）に再度呼ぶ | 再認可なしで継続（refresh） |
| D5 | product-mcp コンテナ再起動後に呼ぶ | 再認可なしで継続（永続ストア） |
| D6 | `plan.draft` に同意しない／planner なし | `submit_plan_draft` が使えない |
| D7 | ChatGPT Live（音声）で同じ質問 | 可否と制約を記録（非対応でもMVPは阻害しない） |

D1〜D6 が PASS した後に限り、`MCP_BACKEND=product` と実データ車両の付与へ進む（別途ユーザー判断）。

## E. 判定

- #70 の「ChatGPT対応OAuthを実接続で確認」は D1〜D6 の実施結果でのみ PASS とする。未実施なら #70 は OPEN のまま、S4 最終受入の実認証項目は **BLOCKED（人間操作待ち）** と記載する。
- FAIL 時は失敗点（例：CIMD 取得失敗、Entra の scope 形式、redirect 不一致）を記録し、S3-A 報告の代替（`enable_cimd=False` で DCR 限定等）を検討する。
