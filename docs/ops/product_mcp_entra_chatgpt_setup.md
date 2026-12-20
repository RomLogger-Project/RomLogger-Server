# 製品MCP：実Entra／ChatGPT接続のための人間操作手順（#70 ゲート）

| 項目 | 内容 |
| --- | --- |
| 版 | 2026-12-20（S3-B）。[S3-A報告 §6](../research/2026-12-19_mcp_auth_spike.md) を製品実装向けに更新。2026-12-20 S5-C で公式資料との差異（管理者同意・ChatGPT画面・合成車両の登録ほか）を反映 |
| 一括依頼 | 実施時は [S5-C 受入シート](entra_chatgpt_acceptance_s5.md)（U0〜U4、D1〜D6 判定表）を使う。差異の根拠は [S5-C 調査](../research/2026-12-20_s5c_entra_chatgpt_official_diff.md) |
| 状態 | すべて **NOT RUN / 人間の操作待ち**。AIは実テナント設定・公開配備・コネクタ追加を行わない |
| 前提 | 合成データだけを入れた新しい DB で実施し、実車データで初回接続しない（本番 compose は `MCP_BACKEND=product` 固定。S5-B 以降 `MCP_BACKEND=mock` は使わない） |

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
7. **管理者の同意（S5-C 追加）**：割り当て必須のアプリはユーザー同意ポリシーにかかわらず管理者同意が必要（Microsoft 公式）。API のアクセス許可 → アクセス許可の追加 → 自分の API → このアプリ → 委任 `telemetry.read`・`plan.draft` → 「管理者の同意を与えます」。代替は初回サインイン時の「組織の代理として同意する」。

## B. 公開HTTPSホスト（VPS管理者）

1. 開発用サブドメイン（例 `mcp-dev.<自分のドメイン>`）の DNS を VPS に向ける。
2. TLS入口に、そのホストの全パスを `127.0.0.1:18090` へ転送する設定を追加（[運用ガイド §1](product_mcp.md)）。既存PoCの `/mcp` 経路とは別ホストにする。S5 以降は指示書 §1 のとおり製品専用VMの独立した入口を使い、既存VPSの入口は変更しない（起動・入口は S5-B の製品専用手順に従う）。
3. `.env.production.example` を `.env.production`（chmod 600）にコピーし、A の3値と `MCP_BASE_URL=https://mcp-dev.<ドメイン>` ほかを設定（[本番運用の最小準備 §2・§3](production_readiness.md)）。`MCP_AUTH_PROVIDER=entra`／`MCP_BACKEND=product`／`MCP_GRANTS=db` は `compose.production.yaml` が固定する。
4. `docker compose -f compose.production.yaml --env-file .env.production up -d --build`（db-setup が migrate→check→DBロール適用を行う。PoC の `compose.yaml` とは重ねない）。
5. 外部から確認：`curl https://<host>/.well-known/oauth-authorization-server` の `issuer` が https で `S256` を含む、`POST https://<host>/mcp`（トークンなし）が 401（詳細は受入シート P1〜P5）。
6. **合成車両と合成データ（S5-C 追加）**：`grant-vehicle` は DB に存在する車両しか受け付けない。owner 権限の `ops` プロファイルで、付与する車両A（`product_v1.admin` で登録→`scripts/acceptance/synthetic_client.py` で合成データ送信→端末トークン失効）と、付与しない車両B（車両行のみ INSERT）を用意する。コマンドは [受入シート U2-4](entra_chatgpt_acceptance_s5.md)。

## C. ChatGPT カスタムコネクタ（利用者）

1. ChatGPT（Web のみ）Plugins →「＋」→「Add custom MCP server」（2026-12 時点の画面。旧画面は 設定 → Apps → Create）。公式ヘルプの対象は Business・Enterprise/Edu で、個人 Plus/Pro では Settings → Security の Developer mode が必要／表示されない報告がある（受入シート U0）。
2. URL：`https://<host>/mcp`、認証：OAuth。クライアント情報は空欄（DCR でプロキシに自動登録。CIMD は既定 off）。
3. 画面に表示された redirect URI を確認。プロキシは RFC 9207 の `iss` 応答を広告するため `https://chatgpt.com/connector_platform_oauth_redirect` になる見込み。`https://chatgpt.com/connector/oauth/...` も既定で許可済み（違えば `MCP_ALLOWED_REDIRECTS` に追加し再起動）。
4. 接続 → プロキシの同意画面で承認 → Entra サインイン（本人アカウント）。

## D. 付与と動作確認（利用者＋VPS管理者）

1. ChatGPT 通常チャットで「get_my_access を呼んで」→ `subject` を控える（この時点では `granted: false`、他ツールは `forbidden`）。
2. VPS で owner 接続の `mcp-admin`（`docker compose -f compose.production.yaml --env-file .env.production --profile ops run --rm mcp-admin …`、[production_readiness §2.1](production_readiness.md)）で reader（必要なら planner）と合成車両Aを付与。
3. 確認項目（結果を記録）：

| # | 確認 | 期待 |
| --- | --- | --- |
| D1 | `list_vehicles`、`get_vehicle_status`（合成） | 付与車両のみ、unit・時刻・stale・synthetic付き |
| D2 | 付与のない別Entraアカウント（割り当て外） | Entraでサインイン拒否、または `forbidden` |
| D3 | `disable` 後に再度呼ぶ | `forbidden`（トークン期限を待たない） |
| D4 | 1時間以上後（MCPトークン期限後）に再度呼ぶ | 再認可なしで継続（refresh） |
| D5 | product-mcp コンテナ再起動後に呼ぶ | 再認可なしで継続（永続ストア） |
| D6 | planner なし（管理者同意済みでは `plan.draft` だけを拒否する画面が無いため、スコープ欠落は模擬IdP試験を証跡とする。S5-C G2） | `submit_plan_draft` が `forbidden` |
| D7 | ChatGPT Live（音声）で同じ質問 | 可否と制約を記録（非対応でもMVPは阻害しない） |

D1〜D6 が PASS した後に限り、`MCP_BACKEND=product` と実データ車両の付与へ進む（別途ユーザー判断）。

## E. 判定

- #70 の「ChatGPT対応OAuthを実接続で確認」は D1〜D6 の実施結果でのみ PASS とする。未実施なら #70 は OPEN のまま、S4 最終受入の実認証項目は **BLOCKED（人間操作待ち）** と記載する。
- FAIL 時は失敗点（例：CIMD 取得失敗、Entra の scope 形式、redirect 不一致）を記録し、S3-A 報告の代替（`enable_cimd=False` で DCR 限定等）を検討する。
