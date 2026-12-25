# Web Console 認証 共有契約 v1.3（W6-0, 2026-12-21。v1.1 は独立レビュー P1/P2、v1.2 はオーナー最終レビュー P1-1 の反映。v1.3 は 2026-12-25、ブラウザーでの初期設定・利用者と SSO の管理・AI 接続のログイン #141）

指示書 [2026-12-21_WEB_W6_auth_portability.md](../instructions/2026-12-21_WEB_W6_auth_portability.md)、Issue #140。
W6-A〜D はこの契約に合わせて実装する。契約の変更は統括（W6-0）だけが行う。

## 0. 方針の要約

- Web Console はアプリ自身のログイン（ユーザー名＋パスワードのフォームとサーバー側セッション）を**常に**要求する。HTTP Basic challenge は使わない。
- 認証方式は 3 モード：`local`（既定）／`hybrid`（local＋OIDC）／`sso_only`（OIDC のみ）。
- 認証方式に関わらず、内部では共通の **principal**（§2）を使う。認可は principal の `role` だけで決める。
- Cloudflare Access は任意の外側の層。アプリの認証には使わない（`WEB_ACCESS_*` の再検証は従来どおり任意の追加防御として残す）。
- 管理 API（admin-api）への認証は Cloudflare Access JWT から **Web が署名する短寿命の内部 assertion**（§6）へ置き換える。
- 認証データは Web 専用の SQLite（auth store、§3）。製品 DB の権限・schema は変更しない（migration 追加なし）。

## 1. ファイルの担当

| 範囲 | 担当 |
| --- | --- |
| `webconsole/backend/romlogger_web/auth/`（store, passwords, sessions, ratelimit, oidc, routes, guard, cli）、`config.py` の認証設定、`app.py` の組み込み | W6-A / W6-B（統括が実施） |
| `webconsole/backend/romlogger_web/admin_client.py`、`product_v1/admin_api/auth.py`・`app.py`、`tests/test_product_v1_admin_api_*`、`webconsole/backend/tests/test_admin_client.py` | W6-C |
| `webconsole/frontend/**` | W6-D |
| Compose・CI・`.env.webconsole.example`・台帳・運用文書 | 統括（W6-0/E）。W6-C は admin-api の環境変数部分だけ編集してよい |

## 2. Principal

```python
@dataclass(frozen=True)
class WebPrincipal:
    user_id: str          # 内部の安定 ID（UUID4 文字列）。ユーザー名変更・SSO 紐付けで変わらない
    username: str         # 表示用。ログ・監査には出さない
    role: str             # "owner" | "viewer"
    method: str           # "local" | "oidc"（このセッションの認証方式）
    session_ref: str      # セッション ID の SHA-256 先頭 16 桁（ログ相関用、Cookie 値ではない）
```

- `request.state.principal` に格納（guard が設定）。未認証時は属性なし。
- 監査用識別子：`"web:" + user_id`（admin-api 側は従来どおり SHA-256 して保存）。メール・ユーザー名・sub は監査に出さない。
- 役割：`viewer`（画面では「利用者」）は、共有された車両だけを使える（[車両ごとの権限](vehicle_access_v1.md)）。`owner` はすべての車両とアクセス設定。認証成功だけで owner にはならない（owner は CLI で作るか owner が付与）。

## 3. auth store（SQLite）

- パス `WEB_AUTH_DB_PATH`（既定 `/data/auth.sqlite3`、Compose では named volume `web-auth` を `/data` に）。起動時に表を作成（`CREATE TABLE IF NOT EXISTS`）。既存の store を再初期化・削除しない。
- 表：`users`、`oidc_identities(issuer, subject) UNIQUE → user_id`、`sessions`（ID は SHA-256 のみ保存）、`login_failures`、`oidc_pending`（state/nonce/PKCE verifier、10 分、1 回限り）、`settings`（`auth_mode` ほか）、`auth_audit`（時刻、事象、actor の SHA-256 先頭 16 桁、結果）。
- パスワードは argon2-cffi の `PasswordHasher`（Argon2id、ライブラリ既定の作業係数）。平文・可逆暗号で保存しない。
- バックアップは `python -m romlogger_web.auth.cli backup --out <file>`（SQLite online backup）。

## 4. HTTP 契約

すべて JSON、`Cache-Control: no-store`。エラーは従来どおり `{"error":{"code","message"}}`。

### 4.1 認証不要（allowlist はこれだけ）

| メソッド・パス | 内容 |
| --- | --- |
| `GET /api/health` | liveness（DB に触れない）。`WEB_ACCESS_*` 有効時は従来どおり Access JWT 必須 |
| `GET /api/auth/config` | `{"mode","local_enabled","sso":{"available","label"},"setup_required","browser_setup"}`。秘密・issuer・client_id は返さない |
| `POST /api/auth/setup` | v1.3。`{"code","username","password"}` → 200 `session`＋Cookie。最初の owner を作る。`WEB_SETUP=browser` で、利用者がいない間だけ使える（それ以外は 409 `already_set_up`）。コードは起動時に `web` のログへ出し、再起動で変わる。403 `invalid_setup_code`、422 `invalid_username`・`weak_password` |
| `GET /oauth/authorize`、`POST /oauth/token`・`/oauth/introspect` | v1.3。AI 接続のログイン（§8）。`/api` の外。`token` と `introspect` は入口から公開しない |
| `POST /api/auth/login` | `{"username","password"}` → 200 `session`（§4.2 と同形）＋ Cookie。401 `invalid_credentials`（存在しないユーザー・誤パスワード・無効化・パスワード未設定を区別しない）、429 `too_many_attempts`、403 `local_disabled`（sso_only） |
| `POST /api/auth/oidc/start` | `{"purpose":"login"|"link","return_to"?}` → 200 `{"authorization_url"}`（ブラウザが遷移）。`link` はセッション必須（セッションの CSRF トークン必須）。503 `sso_unavailable`、403 `sso_disabled`（local モードで login）、429 `too_many_attempts`（クライアントごと 10 回/分・全体 120 回/分、v1.1） |
| `GET /api/auth/oidc/callback` | IdP からの戻り。成功 302 `/`（link 成功は `/settings/access?linked=1`）、失敗 302 `/login?error=<code>`。code：`sso_failed`、`sso_not_registered`、`sso_disabled`、`sso_expired` |
| `/`、`/login`、SPA 静的資産 | SPA 本体（データを含まない） |

### 4.2 認証必須（それ以外の `/api/*` は全部。未認証は 401 `unauthenticated`）

| メソッド・パス | 役割 | 内容 |
| --- | --- | --- |
| `GET /api/auth/session` | any | `{"user":{"id","username","role"},"method","mode","expires_at","idle_expires_at","csrf_token"}` |
| `POST /api/auth/logout` | any | 204。セッション削除、Cookie 消去 |
| `POST /api/auth/password` | any（local パスワードを持つ利用者） | `{"current_password","new_password"}` → 200 `session`（新セッション）。本人の全セッション失効。新パスワード 12〜256 文字 |
| `GET /api/auth/settings` | owner | `{"mode","oidc":{"configured","issuer","client_id","redirect_uri","scopes","client_secret_set","label","locked"},"display_tz":{"value","locked"},"ai_login","users":[{"id","username","role","has_password","sso_linked","disabled","last_login_at"}],"me":{"sso_linked","sso_verified"}}` |
| `POST /api/auth/settings/mode` | owner | `{"mode"}` → 200 `settings`。hybrid/sso_only は OIDC 設定済みが条件、sso_only は**操作者本人の SSO 紐付けが IdP で検証済み**（SSO ログイン成功、または link フローでのコード交換＋ID トークン検証の完了。CLI で紐付けただけの状態は未検証）であることが条件（409 `sso_not_verified`）。許可されなくなった方式のセッションを失効（操作者が local で sso_only にした場合は本人も再ログインが必要） |
| `POST /api/auth/settings/unlink` | owner | `{"user_id"}` → 200 `settings`。SSO 紐付け解除と当該利用者の OIDC セッション失効 |
| `POST /api/auth/settings/user-create` | owner | v1.3。`{"username","role","password"}` → 200 `settings`。409 `username_taken` |
| `POST /api/auth/settings/user-update` | owner | v1.3。`{"user_id","role"?,"disabled"?}`。自分自身は 409 `own_account`。無効化は、その利用者のセッションと AI 接続を失効 |
| `POST /api/auth/settings/user-password` | owner | v1.3。`{"user_id","password"}`。その利用者のセッションと AI 接続を失効。自分自身は 409 `own_account`（`/api/auth/password` を使う） |
| `POST /api/auth/settings/oidc`・`oidc-remove` | owner | v1.3。`{"issuer","client_id","client_secret"?,"label"}`。`client_secret` を省くと保存済みの値を使う。環境変数で設定済みなら 409 `setting_locked`。保存前に discovery を確認する（§5） |
| `POST /api/auth/settings/display-tz` | owner | v1.3。`{"display_tz"}`（IANA 名）。`WEB_DISPLAY_TZ` があれば 409 `setting_locked` |
| `/api/status`・データ API・`/api/vehicles/**` | any | 従来どおり |
| `/api/admin/**` | ログイン済み（できることは admin-api が決める） | admin-api へ転送（§6） |

### 4.3 Cookie・CSRF

- セッション Cookie `__Host-rl_session`（`Secure; HttpOnly; SameSite=Lax; Path=/`、Max-Age は絶対期限まで）。`WEB_COOKIE_SECURE=false`（隔離 loopback の試験専用）のときだけ `rl_session`・Secure なし。
- OIDC 開始時の結び付け Cookie `__Host-rl_oidc`（10 分、callback で消去）。state の照合に加え、この Cookie の SHA-256 が `oidc_pending` と一致しなければ拒否。SameSite=Lax（IdP からのトップレベル GET 遷移で送られる必要があるため）。
- 状態を変えるのは POST だけ（GET は状態を変えない。OIDC callback は IdP 仕様上 GET で、1 回限りの state で保護）。
- `/api/auth/*` の POST は `Content-Length` 必須（無ければ 411、16 KiB 超は 413。v1.1）。
- すべての POST：`Content-Type: application/json`（415）、`Origin` が同一 origin（`WEB_PUBLIC_ORIGIN` 設定時はその値と完全一致、未設定時は `Host` と一致）、`X-RomLogger-CSRF` ヘッダー必須（403 `csrf_rejected`）。セッションがある POST では値がセッションの `csrf_token` と一致すること。未ログインの POST（login、oidc/start purpose=login）は値 `1` でよい（カスタムヘッダー＋JSON で cross-site フォーム送信を防ぐ）。
- CSRF トークン・セッション ID は URL・ログ・localStorage に入れない（フロントはメモリ保持のみ）。

### 4.4 セッション

- ID は `secrets.token_urlsafe(32)`、DB には SHA-256 だけ。ログイン・パスワード変更のたびに新規発行（固定化防止）。
- 絶対期限 `WEB_SESSION_MAX_HOURS`（既定 12）、無操作期限 `WEB_SESSION_IDLE_MINUTES`（既定 120）。再起動後も有効（SQLite に永続）。
- 失効：logout、パスワード変更（本人全セッション）、利用者無効化、モード変更（許可されなくなった方式）、OIDC 設定（issuer・client_id）の変更を起動時に検出した場合の OIDC セッション、CLI `revoke-sessions`。

### 4.5 ログイン試行制限

- 失敗を SQLite に記録（再起動で消えない）。ユーザー名（正規化・存在有無を問わず）ごとに 15 分で 5 回失敗→15 分ロック（ロック中は正しいパスワードでも 429）。クライアントアドレスごとに 15 分で 30 回失敗→15 分ロック。
- クライアントアドレス（v1.1、レビュー P1-2）：TCP の相手が `WEB_TRUSTED_PROXIES`（IP/CIDR）に含まれ、`WEB_CLIENT_IP_HEADER`（例 `CF-Connecting-IP`、`X-Forwarded-For` は末尾の値）があるときだけ実クライアントとして扱い、クライアントロックは正しいパスワードも止める。未設定時は入口の後ろの全員が同じアドレスになるため、クライアントロックは**失敗した試行を 429 にするだけ**で正しいパスワードは止めない（匿名の第三者が全員を締め出せないようにする）。
- パスワードハッシュ（v1.1、レビュー P1-1）：Argon2id m=19 MiB・t=2・p=1（OWASP 最小値）を明示し、同時実行は 2 件まで。空きを 10 秒待てなければ 503 `busy`。既存の別パラメーターのハッシュは照合でき、次回ログインで再ハッシュ。
- 存在しないユーザーにもダミーハッシュ照合を行い応答時間差を減らす。復旧は期限経過か CLI `unlock`。

## 5. OIDC

- issuer は設定値のまま完全一致で比較（末尾 `/` を削らない。discovery URL を作るときだけ除く）。discovery の失敗は 15 秒間キャッシュし、停止中の IdP へ毎回接続しない（v1.1）。
- 設定は環境変数か、owner が画面で保存した値（v1.3）。`WEB_OIDC_ISSUER` があれば環境変数が優先し、画面では変えられない。画面からの issuer は https だけを許し、client secret は auth store の横に置いた鍵（`settings.key`）で暗号化して保存する。応答とログに秘密を出さない。環境変数：`WEB_OIDC_ISSUER`（https 必須）、`WEB_OIDC_CLIENT_ID`、`WEB_OIDC_CLIENT_SECRET` または `WEB_OIDC_CLIENT_SECRET_FILE`（無ければ public client＋PKCE）、`WEB_OIDC_REDIRECT_URI`（https、`/api/auth/oidc/callback` で終わる）、`WEB_OIDC_SCOPES`（既定 `openid profile`、`openid` 必須）、`WEB_OIDC_LABEL`（ボタン表示名、既定 `SSO`）、`WEB_OIDC_CA_FILE`（任意）。`WEB_OIDC_ALLOW_INSECURE_LOOPBACK=true` は issuer が 127.0.0.1/localhost の http のときだけ許可（隔離試験専用）。
- ライブラリ：Authlib（httpx クライアント）で認可 URL 生成・PKCE S256・トークン交換、PyJWT（PyJWKClient）で ID トークン署名・`iss`・`aud`・`exp`・`iat` 検証、`nonce` 照合、`azp`（複数 aud 時）照合。discovery の `issuer` が設定値と一致しなければ拒否。
- 識別子は `(iss, sub)`。メールでの自動紐付けなし。未登録の `(iss, sub)` は `sso_not_registered`。
- 紐付け経路：①ログイン済み利用者が自分で「SSO を紐付け」（purpose=link、IdP で認証した本人を現在の利用者へ）、②サーバー管理者の CLI `link-oidc --username U --subject S`。
- 再紐付け（v1.2）：①②のどちらでも、同じ issuer で `sub` が変わる場合は、紐付けの置き換えと同じトランザクションで当該利用者の OIDC セッションをすべて失効する（local セッションは残す。同じ `sub` の再紐付けでは失効しない）。SSO ログインの callback は、`(iss, sub)` の照合をセッション作成と同じ直列化トランザクション内で行い、旧 `sub` の callback が再紐付け・解除と競合してもセッションを作らない。
- モード設定は auth store の `settings.auth_mode`。OIDC 未設定や IdP 障害で local へ自動では戻さない。復旧は CLI `set-mode local` だけ。

## 6. Web → admin-api（W6-C）

- Web はログイン中の principal の役割を assertion の `role` に入れて転送し、可否は admin-api が決める（[車両ごとの権限 §4.3](vehicle_access_v1.md)）。外部から来た `X-RomLogger-Admin-*`・`Cf-Access-Jwt-Assertion` は転送しない。
- 転送ヘッダー：`X-RomLogger-Admin-Client: <内部トークン>`（従来）＋ `X-RomLogger-Admin-Assertion: <JWT>`。
- assertion：HS256、鍵は `WEB_ADMIN_ASSERTION_KEY`（Web）＝`ROMLOGGER_ADMIN_WEB_ASSERTION_KEY`（admin-api）、32 バイト以上、内部トークン・他の鍵と別の値。claims：`iss="romlogger-web"`、`aud="romlogger-admin-api"`、`sub="web:<user_id>"`、`role="owner"`、`amr=["pwd"|"oidc"]`、`iat`、`exp=iat+60`、`jti`、`htm`（HTTP メソッド）、`htu`（admin-api 側のパス `/admin/v1/...`、クエリなし）。
- admin-api は alg=HS256 固定、全 claim 必須、`exp-iat ≤ 120`、leeway 30 秒、`role=="owner"`、`htm/htu` が実リクエストと一致、内部トークン一致を検査し、どれか欠ければ 401/403（fail closed）。鍵未設定なら起動しない。principal の subject は `sub`。
- 信頼境界：鍵を持つのは Web と admin-api だけ。owner 判定は Web の auth store が正本で、admin-api は署名済み role を信頼する。Web 自体が侵害されると管理操作も可能になる（脅威モデルに明記）。

## 7. 設定・秘密の置き場所

| 値 | 置き場所 |
| --- | --- |
| パスワードハッシュ・セッション・OIDC 紐付け・モード | auth store（volume、0600 相当、コンテナ uid 10001） |
| OIDC client secret、assertion 鍵、内部トークン、DB パスワード | `.env.production`（Git 管理外）または `*_FILE` |
| OIDC issuer/client_id/redirect_uri/scopes | 環境変数（UI は表示のみ） |
| 画面で保存した OIDC 設定・タイムゾーン（v1.3） | auth store。client secret は暗号化 |
| `WEB_SETUP=browser`（v1.3） | ブラウザーでの初期設定を許す。既定は `cli` |
| `WEB_COOKIE_SECURE=auto`（v1.3） | https で届いた要求だけ `__Host-`＋Secure の Cookie。LAN の http でも使えるようにする単独構成用。既定は常に Secure |
| `WEB_MCP_CLIENT_SECRET`（v1.3） | AI 接続のログイン（§8）を有効にする、`product-mcp` との共有の秘密。32文字以上。未設定なら `/oauth/*` は 404 |

## 8. AI 接続のログイン（v1.3、#141）

外部の IdP なしで、Web Console の利用者として AI アプリに接続するための経路。`product-mcp` は `MCP_AUTH_PROVIDER=local` で動かす。

- AI アプリに対する OAuth サーバー（登録、PKCE、同意、トークン）は、従来どおり `product-mcp`（FastMCP の OAuth プロキシ）。Web Console はその上流で、クライアントは `product-mcp` の1つだけ。
- `GET /oauth/authorize`：ログインしていなければログイン画面へ送り、ログイン後に戻す。認可コードは短時間・1回限りで、戻り先は公開 URL の `/auth/callback` に固定。
- `POST /oauth/token`：`product-mcp` だけが呼ぶ（クライアント認証、PKCE S256）。`POST /oauth/introspect`：要求のたびに、利用者が有効かを確かめる。
- 利用者の無効化・パスワードの変更で、AI 接続も切れる。
- 本人の識別子は `romlogger|<user_id>`。何ができるかは、これまでどおり MCP の付与表が決める（[管理 API §9](admin_api_v1.md)）。ログインできるだけでは、何も見えない。

