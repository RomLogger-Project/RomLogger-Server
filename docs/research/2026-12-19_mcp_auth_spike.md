# S3-A 製品版MCP認証方式 先行技術検証 報告

| 項目 | 内容 |
| --- | --- |
| 指示書 | [docs/instructions/2026-12-19_S3A_mcp_auth_spike.md](../instructions/2026-12-19_S3A_mcp_auth_spike.md) |
| 対象Issue | #70（先行技術検証のみ。#70は閉じない） |
| 基準SHA | RomRaiderServer `main` = `b9f97cd86119f7ddfea97e390b7f7342d09799a5`（2026-12-19 取得） |
| 実施日 | 2026-12-19（調査資料の取得日も同日〜直近。各URLは下記） |
| 試作 | [research/s3a_mcp_auth/](../../research/s3a_mcp_auth/)（隔離。製品依存・CI・Docker未変更） |
| 結論 | **条件付き推奨：独立 FastMCP 4.x の `AzureProvider`（OAuth Proxy）＋ Entra ID**。実Entra・ChatGPT実接続は NOT RUN のため、S3でその実接続をゲートにする |

## 1. 結論の要約

1. **ChatGPTはOAuth（または認証なし／混在）しか受け付けない。** Basic認証・固定Bearer・APIキーはChatGPTのカスタムMCPでは使えない（OpenAI公式資料）。固定Bearerは Codex／Claude Code 等ヘッダーを送れるクライアント向けの代替に留める。
2. **Entra IDをChatGPTの認可サーバーとして直接使うのは、公式資料の条件上不成立の見込み。** Entra v2 のメタデータは `code_challenge_methods_supported` を広告しない（2026-12-19 実取得）。OpenAIは「AS metadataが `S256` を含まなければ非対応」と明記している。さらにEntraはDCR・CIMD非対応で、`resource` パラメーターとスコープが同一アプリに解決されないと `AADSTS9010010` で拒否される。
3. **公式SDK（`mcp` 1.x）はリソースサーバー側（PRM・401/403・トークン検証フック）は十分。** ただし上記Entraの欠落を埋める機能はない。埋めるには認可サーバーを自作する必要があり、指示書の制約に反する。
4. **FastMCP 4.x の `OAuthProxy`/`AzureProvider` は欠落部分をOSSで埋める。** MCPクライアントに対しては DCR・CIMD・PKCE S256・RFC 9207 `iss`・同意画面を提供し、Entraには静的登録の1クライアントとして接続する。`resource` をEntraへ送らずスコープで対象APIを指定するため `AADSTS9010010` を回避する。Redis不要（既定はファイルストア）。
5. **追加依存の注意:** `fastmcp==4.2.10` は `mcp` 2.x を要求し、製品の `mcp>=1.20,<2` と**解決不能**（pip で確認）。S3では製品MCPを別プロセス／別依存セットにするか、`mcp` 2.x 移行を別PRで判断する必要がある。

## 2. 参照した公式情報と確認バージョン

| 対象 | URL | 確認内容 |
| --- | --- | --- |
| MCP仕様 Authorization（最新 2026-07-28） | https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization | RFC 9728 PRM必須、クライアント登録は CIMD（SHOULD）／事前登録／DCR（**非推奨・後方互換**）、PKCE、RFC 8707 `resource` 必須、audience検証、トークン転送禁止、401/403 `insufficient_scope`、RFC 9207 `iss` |
| MCP仕様 2025-11-25（OpenAI資料が参照） | https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization | OpenAIの認証資料が参照する版 |
| OpenAI 認証（Apps/Plugins） | https://developers.openai.com/plugins/build/auth | OAuth 2.1 code+PKCE(S256)。**AS metadataに `S256` 必須**。CIMD（優先）／DCR／事前定義クライアント。`resource` を認可・トークン両要求に付与。redirect URI：RFC 9207対応ASは `https://chatgpt.com/connector_platform_oauth_redirect`、非対応は `https://chatgpt.com/connector/oauth/{callback_id}`。client credentials・カスタムAPIキー・顧客mTLSは非対応。401 + `WWW-Authenticate: Bearer resource_metadata=...` |
| OpenAI 開発者モード（カスタムMCP追加） | https://developers.openai.com/api/docs/guides/developer-mode | 対応: SSE / streaming HTTP。認証は「OAuth / No authentication / OAuth or no authentication」。「static credentials が与えられればそれを使用」、なければ CIMD/DCR |
| Microsoft Entra OIDCメタデータ（実取得） | https://login.microsoftonline.com/organizations/v2.0/.well-known/openid-configuration | `code_challenge_methods_supported`・`registration_endpoint`・`authorization_response_iss_parameter_supported` **なし**。RFC 8414 の `/.well-known/oauth-authorization-server` は 404 |
| App Service 認証のMCP対応（Microsoft） | https://learn.microsoft.com/azure/app-service/configure-authentication-mcp | 「Microsoft Entra ID は DCR 非対応」「DCRがなければクライアントにclient IDの事前設定が必要」（Preview、2025-11-05更新） |
| Entra + `resource` 不一致（AADSTS9010010） | https://forum.cursor.com/t/ms-fabric-remote-mcp-aadsts9010010-oauth-incompatibility/165426 | Entra v2 は `resource` とスコープが同一アプリに解決されないと拒否（コミュニティ情報、2026-09） |
| FastMCP Azure 統合 | https://gofastmcp.com/v3/integrations/azure | Azure はDCR非対応のため OAuth Proxy パターン。access token v2 必須、本番は `jwt_signing_key` と永続ストレージ＋暗号化推奨 |
| PyPI | https://pypi.org/project/mcp/ , https://pypi.org/project/fastmcp/ , https://pypi.org/project/oidc-provider-mock/ | 2026-12-19時点：`mcp` 最新 2.4.0／1.x系最新 1.30.0、`fastmcp` 4.2.10、`oidc-provider-mock` 0.4.8 |

既存SDKのFastMCP（`mcp.server.fastmcp.FastMCP`、`mcp` 1.x同梱）と独立パッケージ `fastmcp`（PyPI `fastmcp`、現4.x）は別物として扱った。既存 `app/mcp_server.py` は前者を使用。

## 3. 試作と実行結果

環境：クラウドコンテナ、Python 3.13.18、ループバック（127.0.0.1）のみ。鍵・トークンは試験ごとに生成し保存しない。

### 3.1 候補A：公式SDK `mcp==1.30.0` をリソースサーバーとして使用

`research/s3a_mcp_auth/sdk_rs_server.py`：`FastMCP(token_verifier=..., auth=AuthSettings(issuer_url, resource_server_url, required_scopes))`。PyJWT で JWKS 署名・`iss`・`aud`・`exp`・`scp` を検証。ダミーIdPは試験内で生成したRSA鍵とローカルJWKS（Entra v2 形式の `iss`/`scp`）。

```bash
python3 -m venv /tmp/s3a-a && /tmp/s3a-a/bin/pip install -r research/s3a_mcp_auth/requirements-sdk.txt
cd research/s3a_mcp_auth && /tmp/s3a-a/bin/python -m pytest -v -p no:cacheprovider test_sdk_rs.py
```

| 試験 | 結果 |
| --- | --- |
| PRM `/.well-known/oauth-protected-resource/mcp`（resource・authorization_servers・scopes_supported） | PASS |
| 認証なし → 401 + `WWW-Authenticate: Bearer ... resource_metadata="..."` | PASS |
| 不正文字列／別鍵署名／誤issuer／誤audience／期限切れ → 401 | PASS（5件） |
| スコープ外 → 403 `error="insufficient_scope"` | PASS |
| 正当トークンで SDK クライアントから initialize → tools/list → tools/call（合成データ） | PASS |
| 固定Bearer（定数時間比較）：なし/誤り→401、正→200 | PASS |
| 合計 | **10 passed**（1.25s） |

観察：SDK 1.30 の 403 応答は `scope=` パラメーターを含まない（仕様はSHOULD）。必要スコープはサーバー全体で1組でツール単位ではない。`validate_token_resource` 未設定は警告（3.0で既定True予定）。

### 3.2 候補B：独立 `fastmcp==4.2.10` の `OAuthProxy` / `AzureProvider`

`research/s3a_mcp_auth/fastmcp_proxy_server.py`。上流IdPは試験用OSS `oidc-provider-mock`（DCR/CIMDを使わず静的クライアント1つで接続）。試験クライアントはOpenAI資料記載のChatGPT手順（PRM発見→AS metadata→DCR→PKCE S256＋`resource`→同意→上流ログイン→コールバック→トークン）を模倣するもので、**ChatGPT本体ではない**。

```bash
python3 -m venv /tmp/s3a-b && /tmp/s3a-b/bin/pip install -r research/s3a_mcp_auth/requirements-fastmcp.txt
cd research/s3a_mcp_auth && /tmp/s3a-b/bin/python -m pytest -v -p no:cacheprovider test_fastmcp_proxy.py
```

| 試験 | 結果 |
| --- | --- |
| 認証なし → 401、PRM の resource が `/mcp` | PASS |
| AS metadata：`code_challenge_methods_supported=["S256"]`、`registration_endpoint`、`client_id_metadata_document_supported=true`、`authorization_response_iss_parameter_supported=true`、およびクライアントへのコールバックに `iss`（= AS metadata の issuer）が付くこと（RFC 9207） | PASS（レビュー指摘を受け `e25221f` 後に assert 追加） |
| DCR（redirect `https://chatgpt.com/connector_platform_oauth_redirect`）→ 同意画面（CSRF付き）→ 上流認可 → 最終リダイレクトがChatGPTのURIに戻り state 一致 | PASS |
| トークン交換（PKCE verifier＋resource）→ 200。発行JWTの `aud` = MCP URL（resource結合） | PASS |
| 発行トークンで initialize → tools/list → tools/call（合成データ） | PASS |
| 改ざんトークン／ランダム（上流トークン相当の転送）／別鍵署名 → 401 | PASS |
| 期限切れ（試験用TTL 4秒）→ 401 | PASS |
| `AzureProvider` オフライン形状：上流リダイレクト先 `login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize`、**`resource` を送らない**、スコープは `api://{client_id}/telemetry.read` に前置、redirect は固定 `{base}/auth/callback`、S256 転送 | PASS |
| 合計 | **2 passed**（9.02s、上記を2関数で検証） |
| スコープ外トークンの403（候補B） | NOT RUN（試験用上流verifierはスコープを扱わず、候補Aとは `mcp` のメジャー版も異なる。候補Aの結果から推定して保証扱いしない） |

観察：DCRで登録されたクライアントはプロキシ内で public client（`token_endpoint_auth_method=none`、PKCE必須）に正規化される。発行JWTは既定TTL 3600秒、refresh token も発行。上流（Entra）トークンはクライアントへ渡らずサーバー側ストアに保持。

### 3.3 依存の両立性

```bash
pip install --dry-run "fastmcp==4.2.10" "mcp>=1.20,<2"
# => ResolutionImpossible（fastmcp-slim[server] 4.2.10 が mcp 2.x を要求）
```
結果：FAIL（両立不可）。製品 `requirements.txt` は変更していない。

## 4. 候補比較

| 候補 | ChatGPT互換 | 追加依存 | 実装量 | 運用負荷 | 根拠 |
| --- | --- | --- | --- | --- | --- |
| A. 公式SDK RS ＋ Entra直接（静的クライアント） | **不成立見込み**：Entraメタデータに S256 広告なし（OpenAI必須条件）、`resource` 不一致の恐れ、RFC 9207 なし。App ID URI をMCP URLにし検証済みドメインを用意すれば `resource` 問題は回避し得るが S256 欠落は残る | なし（PyJWTのみ） | 小 | 小 | Entra実取得・OpenAI資料。実接続 NOT RUN |
| A'. 公式SDK ＋ 自作AS／メタデータ書換えシム | 理論上可 | なし | 中〜大 | 中 | **指示書で禁止（認可サーバー自作）**。不採用 |
| **B. 独立FastMCP `AzureProvider`（OAuth Proxy）＋ Entra** | **条件適合**：S256・DCR・CIMD・RFC 9207・resource結合をクライアントに提供、Entraへは静的クライアント | `fastmcp` 4.x（→ `mcp` 2.x） | 小（設定中心） | 中：Entraアプリ登録・client secret更新、`jwt_signing_key`、永続ストア（ファイル／ボリューム、暗号化推奨）、HTTPS | ダミーIdPで全フロー PASS、Azure形状 PASS。実Entra・ChatGPT NOT RUN |
| C. 固定Bearer（ヘッダー送信可能なクライアント） | **ChatGPT不可**（OpenAI: カスタムAPIキー非対応、開発者モードの選択肢にない） | なし | 極小 | 小（トークン配布・失効） | 試作 PASS。Codex/Claude Code 等の補助経路のみ |
| D. Basic認証 | **ChatGPT不可**（選択肢にない） | — | — | — | 公式資料。試作対象外 |
| 匿名MCP | ChatGPT可だが要件違反 | — | — | — | 指示書・RLG-IF-MCPで禁止。不採用 |

## 5. 推奨構成（条件付き）

**候補B：独立 FastMCP 4.x の `AzureProvider` を製品MCPの認証層に使い、Entra ID を上流IdPとする。** 公式SDKのみでは Entra の欠落（S256広告・DCR/CIMD・resource扱い）を自作なしに埋められないことを確認したため、依存追加を提案する。条件：S3 の最初に実Entra＋ChatGPT実接続（下記6.）が PASS すること。FAILの場合は記録した失敗点に応じて再評価する（例：CIMDでの失敗ならプロキシの `enable_cimd=False` でDCRに限定）。

構成案：
- 製品MCPは別プロセス（例：`product_mcp` サービス）として `fastmcp` 4.x 用の独立依存セットで動かし、既存PoC（`app/`、`mcp` 1.x）と製品受信API（`product_v1`）の依存を変えない。もしくは `mcp` 2.x への全体移行を別PRで判断する。
- `AzureProvider(client_id, client_secret, tenant_id=<単一テナントGUID>, base_url=https://<公開ホスト>, identifier_uri=api://<client_id>, required_scopes=["telemetry.read"], allowed_client_redirect_uris=[ChatGPTの2種], jwt_signing_key=<秘密>, client_storage=<永続ストア＋暗号化>, require_authorization_consent=True)`。
- 単一テナント限定（`common`/`organizations` を使わない）。さらに許可ユーザーを Entra の「割り当て必須」またはサーバー側 `sub`/`oid` 許可リストで1名に制限。
- TLSは既存Caddy等で終端（今回は変更しない）。車載API `/api/agent/v1/` の端末別Bearerとは別系統のまま。
- 車両スコープ・ツール単位の権限は S3 本体で、検証済みトークンの `sub`/scope から判定する（今回未実装）。

## 6. 人間が行う操作（S3で必要、今回 NOT RUN / BLOCKED）

| # | 操作 | 状態 |
| --- | --- | --- |
| 1 | Entraテナントでアプリ登録：単一テナント、Web プラットフォームの redirect `https://<公開ホスト>/auth/callback`、client secret 作成、「APIの公開」で `api://<client_id>` と `telemetry.read` を追加、マニフェスト `requestedAccessTokenVersion: 2`、エンタープライズアプリで「割り当て必須」＋本人のみ割当 | BLOCKED（実テナント操作は人間） |
| 2 | 公開HTTPSホスト（開発用サブドメイン）に試作Bを合成データのまま配備し、秘密はサーバーの環境変数／秘密ストアで渡す | BLOCKED（VPS配備・外部公開は無断で行わない） |
| 3 | ChatGPT（Web、開発者モード）でカスタムMCPを追加：URL `https://<公開ホスト>/mcp`、認証 OAuth。管理画面に表示される redirect URI／CIMD client ID を確認し、プロキシの許可リストと一致させる | NOT RUN |
| 4 | ChatGPT通常チャットで `get_synthetic_status` 呼出し、未認証拒否、トークン失効後の再認可、別アカウントでの拒否を確認しログ（秘密を除く）を残す | NOT RUN |

## 7. 未検証事項

- 実Entra IDでの認可・トークン発行・`AzureProvider` の JWT 検証（iss/aud/v2形式）：NOT RUN。
- ChatGPT実接続（Web通常チャット、開発者モード）、CIMD と DCR のどちらが選ばれるか、`https://chatgpt.com/oauth/client.json` 取得の可否：NOT RUN。
- ChatGPT「静的認証情報」入力で Entra を直接指定した場合の実挙動（S256 広告欠落で本当に拒否されるか）：NOT RUN（公式資料記載に基づく推定。PASS扱いしない）。
- ChatGPT Live（音声）での利用可否：NOT RUN。
- リフレッシュトークンでの更新、プロセス再起動後のクライアント/トークン永続性（ファイルストア）：NOT RUN。
- 候補Bでのスコープ外403：NOT RUN。
- `mcp` 2.x 移行時の既存PoC `app/mcp_server.py` 互換性：未調査（S3で別判断）。

## 8. S3 で必要な実装（提案、今回は実施しない）

1. 製品MCPの依存方針決定（別サービス＋`fastmcp` 4.x、または `mcp` 2.x 全体移行）。
2. `AzureProvider` 設定・永続ストア（Docker ボリューム＋暗号化ラッパー）・秘密の注入・ヘルスチェック。
3. 検証済みトークンからの利用者特定と車両スコープ／ツール単位の権限判定、403応答。
4. #69 の製品DB参照層に対する最小6ツール、過大query拒否、位置情報非公開。
5. 上記 6. の人間操作後に ChatGPT 実接続試験を行い、#70 の受入条件「ChatGPT対応のOAuth等を実接続で確認」を判定。
6. 本番前ゲート（すべて実環境で確認）：実Entra＋ChatGPT認証、スコープ外403と車両スコープ認可、別アカウントの拒否、プロセス再起動後の永続性とrefresh tokenによる更新。

## 9. 試作テストの運用上の注意

- 候補A・Bは依存が衝突するため、必ず別venvでファイルを指定して実行する。一方のvenvで `research/` を含むルートから `pytest` を自動収集しない。候補Bのテストは `fastmcp` が無い環境では `importorskip` でスキップする。
- 既存CIはテストファイルを明示指定しており、本試作は収集されない。
