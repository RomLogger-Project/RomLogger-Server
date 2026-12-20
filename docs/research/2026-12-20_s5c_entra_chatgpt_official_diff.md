# S5-C 調査：実Entra／ChatGPT接続手順と公式資料・現行コードの差異

| 項目 | 内容 |
| --- | --- |
| 日付 | 2026-12-20（S5-C、指示書 [2026-12-20_S5_production_readiness.md](../instructions/2026-12-20_S5_production_readiness.md) §2 S5-C） |
| 対象コード | `product_mcp/`（fastmcp 4.2.10 / mcp 2.4.0、`AzureProvider`）、基準 `sprint/server-s5-readiness` 96601fe（#88 HEAD 84ae580 起点＝暫定） |
| 正本手順 | [product_mcp_entra_chatgpt_setup.md](../ops/product_mcp_entra_chatgpt_setup.md) A〜D |
| 状態 | 文書調査＋オフライン試験のみ。**実Entra・公開HTTPS・ChatGPT接続は NOT RUN**（公開承認待ち） |

確認方法の区別：「コード確認」＝fastmcp 4.2.10 のインストール済みソースを読んだ、「オフライン試験」＝`tests/product_mcp/test_entra_preflight.py` で実行して確認、「公式資料」＝下記出典（取得日 2026-12-20 前後）、「推測」＝根拠が間接的なもの。

## 1. 差異と対応

| # | 論点 | 公式資料／コードの事実 | 旧手順（S3-B版）の記述 | 影響 | 対応 |
| --- | --- | --- | --- | --- | --- |
| G1 | **割り当て必須アプリの同意** | Microsoft：「ユーザー割り当てが必要なアプリは、ディレクトリのユーザー同意ポリシーが許していても、管理者がアクセス許可に同意しなければならない」（公式資料 M3） | A3 でスコープ同意を「管理者とユーザー」とし、A5 で割り当て必須にするだけ。管理者同意の手順なし | 初回サインインで同意要求エラー（AADSTS65001 等、推測）となり接続できない | A に「管理者の同意を与える」手順を追加（API のアクセス許可→自アプリの `telemetry.read`/`plan.draft` を追加→管理者の同意、または初回サインイン時に「組織の代理として同意」）。[受入シート](../ops/entra_chatgpt_acceptance_s5.md) U1-7 |
| G2 | **D6「plan.draft に同意しない」が実Entraでは再現しにくい** | プロキシは常に `telemetry.read` と `plan.draft` の両方を Entra へ要求（オフライン試験）。ChatGPT は `scopes_supported` の範囲で要求（公式資料 O1）。管理者同意済みなら利用者が片方だけ拒否する画面はない。未同意スコープを含む要求はサインイン全体が失敗（推測） | D6 を「同意しない／planner なし」と一括 | スコープ単位の拒否を実Entraで観測できない | D6 を「planner 未付与で `submit_plan_draft` が `forbidden`」で判定。スコープ欠落時にツールが消える挙動は模擬IdP試験 `test_tool_scope_without_plan_scope` を証跡とし、実Entraでは任意（`plan.draft` の管理者同意を外すと全体失敗になることの確認は任意） |
| G3 | **ChatGPT 側の画面と提供プラン** | 現行は「Plugins」→「＋」→「Add custom MCP server」→接続URL・認証→「I understand and want to continue」→「Create as a plugin」。旧経路は設定→Apps→Create。ヘルプ記事は「Business と Enterprise/Edu、Web のみ」「Developer Mode を先に有効にする必要はない」と記載（公式資料 O2/O3）。個人 Plus/Pro は Settings→Security の Developer mode が必要との報告があり、表示されない例もある（コミュニティ報告 O4、公式未確認） | C1「設定→アプリとコネクタ→開発者モード→作成」 | 利用者のプランによっては作成メニュー自体が出ない | C を現行画面名に更新。**U0 で利用者のプランと「Add custom MCP server」表示有無を事前確認**。出ない場合は D 系を BLOCKED（ChatGPT 側制約）として記録し、認証を緩めない |
| G4 | **ChatGPT の redirect URI** | 認可サーバーが発行者識別（RFC 9207 の `iss` 応答）要件を満たせば固定 `https://chatgpt.com/connector_platform_oauth_redirect`、満たさなければ `https://chatgpt.com/connector/oauth/{callback_id}`（公式資料 O1）。fastmcp は `authorization_response_iss_parameter_supported: true` を広告し全応答に `iss` を付ける（コード確認・オフライン試験） | C3「どちらかを確認、違えば追加」 | 固定URIになる見込み。どちらでもDCR登録・認可開始が通る（オフライン試験で両方確認） | 既定許可リストで足りる。想定外のURIが表示された場合のみ `MCP_ALLOWED_REDIRECTS` を追加 |
| G5 | **クライアント登録方式** | ChatGPT は CIMD があれば優先、無ければ DCR、または事前登録クライアント（公式資料 O1/O2）。現行は `MCP_ENABLE_CIMD` 既定 off で `client_id_metadata_document_supported` を広告しない（オフライン試験） | C2「クライアント情報は空欄（DCR/CIMD をプロキシが提供）」 | DCR が使われる。手順の要旨は正しいが CIMD は無効 | C2 を「DCR を使用。CIMD は既定 off」に修正 |
| G6 | **refresh と offline_access** | ヘルプ記事：接続維持には refresh token が必要で、OIDC では `offline_access` を要求し discovery に広告すること、無いと再認証が必要になり得る（公式資料 O3）。現行プロキシは `scopes_supported` に `offline_access` を出さないが、上流（Entra）には常に `offline_access` を付けて要求し（コード確認）、上流 refresh token があれば ChatGPT にも自前 refresh token を返す（コード確認、模擬IdP試験 `test_tampered_forged_expired_and_refresh`） | 記載なし | ChatGPT が refresh token を使うかは未確認（D4 で判明） | D4 の観察点に追加。D4 FAIL 時の最小修正候補：`update_default_scopes` に `offline_access` を加えて広告（AzureProvider は OIDC スコープを接頭辞なしで Entra に送り、検証対象から除外する＝コード確認）。**今は変更しない** |
| G7 | **アクセストークン v2 は必須** | fastmcp 公式：v2 が必須（公式資料 F1）。検証器は issuer `https://login.microsoftonline.com/<tenant>/v2.0`、audience `{client_id, api://<client_id>}`、必須スコープ `telemetry.read`（オフライン試験）。v1 トークンは iss が `sts.windows.net` 形式になり 401 | A4 に記載あり | 手順どおりなら問題なし | 現行マニフェストでの表記は `requestedAccessTokenVersion: 2`（Microsoft の現行参照はトップレベル属性。Graph形式エディタでは `api.requestedAccessTokenVersion`）（公式資料 M2/F1）。A4 に両表記を併記済み |
| G8 | **Entra へ送るスコープ** | `api://<client_id>/telemetry.read`、`api://<client_id>/plan.draft`、`offline_access` の3つ。`openid`/`profile` は送らない。`prompt=select_account` 付き、`resource` は除去（オフライン試験） | 運用ガイド §7「Entra モードは AzureProvider 既定の openid/profile/offline_access を使う」 | 誤記（動作への影響なし。本人識別はアクセストークンの `iss`/`sub`） | [運用ガイド](../ops/product_mcp.md) §7 を訂正 |
| G9 | **D の付与で mock 車両が登録できない** | `product_mcp.admin grant-vehicle` は `v1_vehicles` に存在する車両しか受け付けない。`MCP_BACKEND=mock` の合成車両 `00000000-0000-4000-8000-0000000000a1/a2` は DB に無いので `unknown vehicle`（ローカルPG16で再現） | D2「CLIで reader と合成車両を付与」 | 手順どおりでは D1 に進めない | 当初は mock 車両の行を追加する手順とした。S5-B の `compose.production.yaml` が `MCP_BACKEND=product` を固定したため、追補で「合成データだけの新しい DB に、owner 権限の `ops` プロファイルで車両A（登録→合成送信→端末トークン失効）と付与しない車両B（行のみ）を用意」に変更（受入シート U2-4） |
| G10 | **D2 の確認用アカウント** | 単一テナント＋割り当て必須では、割り当てのないテナント内ユーザーは `AADSTS50105` でサインイン拒否（公式資料 M4） | 「付与のない別Entraアカウント」 | テナントに別ユーザーが無いと実施不可 | U1 で割り当てのない試験ユーザー（ライセンス不要のクラウドユーザー）を1つ用意。用意しない場合 D2 は「サーバー側 `forbidden`」のみで判定せず NOT RUN と記録 |
| G11 | **TLS入口** | S5 指示書 §1：独立した Caddy/nginx 等の入口、既存VPS・Traefik/Authentik は変更しない | B2「既存TLS入口（Caddy等）に追加」 | 指示書と表現が衝突 | B は S5-B の製品専用手順に従う旨へ更新。`/register` レート制限を公開前必須として維持 |
| G12 | **書込みツールの確認** | ChatGPT は `readOnlyHint` の無いツールを書込みとして扱い、既定で確認を求める（公式資料 O2） | 記載なし | `submit_plan_draft` 実行時に ChatGPT が確認を出す（正常） | D の観察メモに追加 |
| G13 | **音声（Live）** | 公式資料に custom MCP と音声モードの関係の記載を見つけられなかった | D7「可否と制約を記録」 | 不明 | 変更なし。D7 は記録のみで MVP 判定に含めない |
| G14 | **上流 refresh の寿命** | プロキシの自前 refresh token は上流が期限を返さない場合 1年（fastmcp 既定、コード確認）。実際の継続性は Entra の refresh token の有効期限・失効ポリシーに依存 | 記載なし | 長期未使用後は再接続が必要になり得る | 運用メモとして記録（D4 は1時間超の継続のみ判定） |

## 2. 変わらない点（手順の妥当性を確認できたもの）

- Entra 直接ではなくプロキシ方式が必要（S3-A）。プロキシは `code_challenge_methods_supported: ["S256"]`、`registration_endpoint`、`authorization_response_iss_parameter_supported: true` を広告し、`token_endpoint_auth_methods_supported` は `["none"]`（DCR クライアントは公開クライアント＋PKCE）（オフライン試験）。
- Entra に登録する redirect URI は `https://<公開ホスト>/auth/callback` の1個だけ（オフライン試験で upstream `redirect_uri` を確認、fastmcp 公式 F1）。
- ChatGPT は認可・トークン要求に `resource=<https://host/mcp>` を付ける（公式資料 O1）。プロキシは Entra への転送時に `resource` を除去し（AADSTS9010010 回避）、自前トークンの audience に使う（オフライン試験・S3-A）。
- 未認証 `/mcp` は 401 と `WWW-Authenticate: resource_metadata=...`（オフライン試験）。
- 付与表は `iss|sub`（Entra v2 アクセストークンの `iss`＝`https://login.microsoftonline.com/<tenant>/v2.0`）。`roles`/`groups` クレームは使わない（コード確認）。

## 3. 出典

- O1 OpenAI Apps SDK「Authentication」 https://developers.openai.com/apps-sdk/build/auth （redirect URI、CIMD/DCR、S256、resource、scopes）
- O2 OpenAI「ChatGPT Developer mode」 https://developers.openai.com/api/docs/guides/developer-mode.md （Add custom MCP server、OAuth/No auth、readOnlyHint と確認）
- O3 OpenAI Help「Developer mode, apps and full MCP connectors in ChatGPT」 https://help.openai.com/en/articles/12584461 （対象プラン、Web のみ、offline_access）
- O4 OpenAI Community「Create MCP App missing from Plugins + menu on personal ChatGPT accounts」 https://community.openai.com/t/create-mcp-app-missing-from-plugins-menu-on-personal-chatgpt-accounts/1401436 （個人アカウントでの表示差。非公式）
- M2 Microsoft Learn「Microsoft Entra app manifest」 https://learn.microsoft.com/entra/identity-platform/reference-app-manifest
- M3 Microsoft Learn「Configure how users consent to applications」 https://learn.microsoft.com/entra/identity/enterprise-apps/configure-user-consent
- M4 Microsoft Learn「Error AADSTS50105」 https://learn.microsoft.com/troubleshoot/azure/active-directory/error-code-aadsts50105-user-not-assigned-role
- F1 FastMCP「Azure (Microsoft Entra ID) OAuth」 https://github.com/prefecthq/fastmcp/blob/main/docs/integrations/azure.mdx （Context7 `/prefecthq/fastmcp` 経由。main の文書であり 4.2.10 の挙動はコード確認で補った）
