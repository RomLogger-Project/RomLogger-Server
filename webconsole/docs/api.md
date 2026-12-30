# API（読み取り専用、v0.1.0）

> 解析 API（`/api/vehicles/{vid}/analysis/{checks,compare,histogram,pairs,quality}`）は [analysis.md](analysis.md)、管理 API の中継（`/api/admin/*`）は [admin-boundary.md](admin-boundary.md) を参照してください。安全上限は `/api/status` の `limits`（解析は `limits.analysis`）で確認できます。

**認証（W6）**：`/api/health`・`/api/auth/config`・`POST /api/auth/login`・`POST /api/auth/oidc/start`・`GET /api/auth/oidc/callback` 以外の `/api/*` はすべてセッションが必要です（未認証は `401 unauthenticated`）。`/api/status` もセッション必須になり、`auth: {mode, insecure_cookie}` を返します。認証 API は下の「認証 API」を参照。

データ API はすべて `GET`。応答は JSON（CSV を除く）。エラーは `{"error": {"code", "message"}}` で、DB の生メッセージ・接続先・SQL は含めません。データ API は DB 読み取り契約の検査に通った場合だけ応答し、通らなければ `503 contract_violation` などを返します（fail closed）。型は `frontend/src/lib/api.ts` と一致させます。

| パス | 主な引数 | 内容 |
| --- | --- | --- |
| `/api/health` | — | 生存確認（DB に触れない） |
| `/api/status` | — | 版、表示 TZ、契約検査の結果（ok/code/schema_version/problems）、上限値、地図タイル既定。契約 NG は 503 |
| `/api/vehicles` | — | 車両と端末（失効状態、端末報告の logger_state/agent_version）と `access`（自分の役割と位置情報の可否）。オーナー以外には共有された車両だけを返し、ほかの車両の API は 404（[車両ごとの権限](../../docs/interfaces/vehicle_access_v1.md)）。トークン類は返さない |
| `/api/vehicles/{vid}/access`、`…/access/user` | `username` | 共有の一覧と利用者の検索（オーナーと車両の管理者。[車両ごとの権限 §4.1](../../docs/interfaces/vehicle_access_v1.md)） |
| `/api/vehicles/{vid}/overview` | `tz` | 種別×区分の最新観測（取得・受信時刻）、run 総数、直近 5 run の件数、推定行数、パラメーター一覧、直近 run |
| `/api/vehicles/{vid}/parameters` | `run_id` | プロファイル改訂が宣言するパラメーター（名称・単位・sensor_kind・units_seen・unit_conflict・capability・is_position） |
| `/api/vehicles/{vid}/calendar` | `month=YYYY-MM`, `tz` | 表示 TZ の日ごとの run 数、実測/合成の観測数、gap 数（`synthetic_gap_records`／`unknown_class_gap_records` は gap/event の区分規則で数える）、センサー種別、data_class |
| `/api/vehicles/{vid}/runs` | `from_date`, `to_date`（両方、最大 92 日）, `data=all|real|synthetic`, `limit≤200`, `offset`, `tz` | 期間内に記録がある run（範囲は run 全体）。`overlaps_with` は時間帯が重なる run、`real_overlaps_with` はそのうち合成だけの run を除いたもの。日付なしは最近作成された run |
| `/api/vehicles/{vid}/runs/{run_id}` | `tz` | run 詳細（segment、gap/event、宣言パラメーター、重複） |
| `/api/vehicles/{vid}/series` | `parameter_ids`（最大 8）, `data=real|synthetic`, `run_id` または `from`/`to`（ISO8601・TZ 必須、最大 24 時間）, `time_basis=captured|received`, `max_points` | 時系列。`points` は `[epoch_ms, value]` または `null`（切れ目）。原本統計、欠測数、間引き有無、gap/event マーカー（`data`=real|synthetic|unknown と原値の `source_kind`） |
| `/api/vehicles/{vid}/trips` | `date` または `run_id`, `data`, `tz` | 日別・run 別の GNSS 軌跡（区間ごと）、推定距離、速度統計。GNSS がない run は `track: null` |
| `/api/vehicles/{vid}/export.csv` | `data`, `run_id` または `from_date`/`to_date`（最大 31 日）, `parameter_ids`, `include_position`, `include_markers`, `tz` | long 形式 CSV のストリーム。見積もり行数が上限（既定 500 万行）を超えると 413。`Accept-Encoding: gzip` なら `Content-Encoding: gzip` で圧縮転送（保存内容は同じ CSV）。中断・打ち切り時は末尾に `#EXPORT_INCOMPLETE` 行。以前の `X-Export-Rows` ヘッダーは廃止（正確な事前件数の問い合わせが実データで時間切れになるため） |
| `/api/vehicles/{vid}/export.zip` | `data`, `include_position`, `include_markers`, `tz`, `run_id` または `from_date`/`to_date`（省略時は全 run）, `parameter_ids`（run か期間の指定時、`long` のみ）, `format`（`long` 既定 / `romraider`） | 車両の全 run（または指定した run・期間）を 1 つの ZIP でストリーム。画面の既定。run ごとに 1 CSV（形式は export.csv と同じ、100 万行ごとに `_part2` 以降へ分割）。対象は指定した区分の観測がある run。行数の上限なし。中断時は `EXPORT_INCOMPLETE.txt` が入る。対象の run がなければ 404 `no_data`、項目の絞り込みで 0 行なら `NO_DATA.txt` だけが入る。`format=romraider` は RomRaider Logger 互換の CSV（ECU のみ、計測項目ごとに 1 ファイル。[仕様](progress/2026-12-25_romraider_export.md)） |
| `/api/vehicles/{vid}/export/estimate` | export.csv と同じ。`all_runs=true` で export.zip の見積もり、`format=romraider` で RomRaider 形式の見積もり | ダウンロード前の目安。`{rows, max_rows, over_limit, estimated_bytes, estimated_gzip_bytes, estimate_basis}`。`rows` は「観測件数 × 定義された項目数」による上限側の見積もりで、値の欠けは引かない。時間内に数えられなければ `rows` とサイズは null（ダウンロードは可能）。サイズは合成 1 時間 run の平均行長（331 B/行、gzip 約 11%）からの目安 |

## CSV の列

`record_id, run_id, segment_id, record_kind(observation|gap|event), captured_at_utc, captured_at_local(<TZ>), received_at_utc, data_class(real|synthetic|unknown), source_kind, sensor_kind, parameter_id, parameter_name, unit, value, event_type, profile_revision_id, sequence`

- UTF-8（BOM 付き、Excel で文字化けしないため）、CRLF。
- 1 行 = 1 観測値。ECU・GNSS・IMU は非同期観測なので、時刻を揃える補間や横持ち変換はしません。
- `gnss.latitude` / `gnss.longitude` は `include_position=true` のときだけ。指定せずに要求すると 422。位置情報を共有されていない利用者は 403 `position_not_shared`。
- `data_class` は観測なら real／synthetic。gap/event は「gap/event の区分」（architecture.md）の規則で決め、`source_kind=agent` のマーカーは run の観測の区分を引き継ぎ、混在または観測なしの run では `unknown` です。
- 文字列セルの先頭が `= + - @ タブ CR LF | %` の場合は `'` を前置（数値列は数値のまま）。

## 入力検証

UUID 形式、日付形式、TZ 名（IANA）、パラメーター ID（`[A-Za-z0-9_.:-]{1,64}`）、件数・期間上限。他車両の run を指定した場合は 404（存在の有無を区別しない）。

## 認証 API（W6、契約 [web_auth_v1.md](../../docs/interfaces/web_auth_v1.md)）

すべて JSON・`Cache-Control: no-store`。エラーは `{"error": {"code", "message"}}`。

| メソッド・パス | 認証 | 内容 |
| --- | --- | --- |
| `GET /api/auth/config` | 不要 | `{mode, local_enabled, sso: {available, label}, setup_required}`。issuer・client_id・秘密は返さない。`setup_required` は有効な owner がいないとき true（作成はサーバーの CLI だけ） |
| `POST /api/auth/login` | 不要（`X-RomLogger-CSRF: 1`） | `{username, password}` → 200 セッション＋Cookie。401 `invalid_credentials`（存在しない・誤り・無効化・パスワード未設定を区別しない）、429 `too_many_attempts`、403 `local_disabled`（sso_only） |
| `POST /api/auth/logout` | 要 | 204。セッション削除・Cookie 消去 |
| `GET /api/auth/session` | 要 | `{user: {id, username, role}, method, mode, expires_at, idle_expires_at, csrf_token}`（時刻は UTC の ISO 8601） |
| `POST /api/auth/password` | 要 | `{current_password, new_password}` → 200 新セッション（本人の他セッションは失効）。403 `invalid_credentials`、422 `weak_password`（12〜256 文字）、409 `no_password`、429 |
| `GET /api/auth/settings` | owner | `{mode, oidc: {configured, issuer, client_id, redirect_uri, scopes, client_secret_set, label}, users: [...], me: {sso_linked, sso_verified}}` |
| `POST /api/auth/settings/mode` | owner | `{mode}` → 200 settings。409 `sso_not_configured`／`sso_not_verified`。許可されなくなった方式のセッションを失効（自分のセッションが失効したら Cookie も消去） |
| `POST /api/auth/settings/unlink` | owner | `{user_id}` → 200 settings。対象の SSO 紐付けと OIDC セッションを削除。404 `not_found`、409 `would_lock_out`（sso_only で SSO 紐付けのある最後の owner） |
| `POST /api/auth/oidc/start` | `login` は不要（`1`）、`link` は要（セッションの CSRF トークン） | `{purpose: "login"|"link"}` → 200 `{authorization_url}`＋結び付け Cookie `__Host-rl_oidc`（10 分）。503 `sso_unavailable`、403 `sso_disabled`、401 |
| `GET /api/auth/oidc/callback` | 不要 | IdP からの戻り。成功 302 `/`（link は `/settings/access?linked=1`）、失敗 302 `/login?error=sso_failed|sso_not_registered|sso_disabled|sso_expired` |

- **POST 共通**：`Origin` が同一 origin（`WEB_PUBLIC_ORIGIN` 設定時は完全一致）、`X-RomLogger-CSRF`（ログイン後は `session.csrf_token`、ログイン前の 2 つだけ `1`）、`Content-Type: application/json`。違反は 403 `csrf_rejected`／415。`/api/admin/*` の POST も同じ検査を Web 側で行ってから転送する（owner のみ、viewer は 403 `forbidden`）。
- **Cookie**：`__Host-rl_session`（`Secure; HttpOnly; SameSite=Lax; Path=/`、Max-Age は絶対期限）。`WEB_COOKIE_SECURE=false`（隔離 loopback 試験専用）のときだけ `rl_session`・Secure なし、`/api/status` の `auth.insecure_cookie` が true。
- **セッション**：ID は `token_urlsafe(32)`、保存は SHA-256 だけ。絶対期限 `WEB_SESSION_MAX_HOURS`（既定 12）、無操作 `WEB_SESSION_IDLE_MINUTES`（既定 120、最終アクセスの記録は 30 秒単位）。auth store（SQLite）に永続するので再起動後も有効。
- **試行制限**：ユーザー名ごと 15 分 5 回、クライアントアドレスごと 15 分 30 回で 15 分ロック（SQLite に永続）。クライアントアドレスは直接の接続元（逆プロキシの背後では全員同じアドレスになる）。復旧は時間経過か CLI `unlock`。
- **設定（環境変数）**：`WEB_AUTH_DB_PATH`（既定 `/data/auth.sqlite3`、書けなければ起動失敗）、`WEB_COOKIE_SECURE`、`WEB_PUBLIC_ORIGIN`、`WEB_SESSION_MAX_HOURS`、`WEB_SESSION_IDLE_MINUTES`、`WEB_OIDC_ISSUER`／`WEB_OIDC_CLIENT_ID`／`WEB_OIDC_REDIRECT_URI`（3 つ揃って有効）、`WEB_OIDC_CLIENT_SECRET` または `WEB_OIDC_CLIENT_SECRET_FILE`（無ければ public client＋PKCE）、`WEB_OIDC_SCOPES`（既定 `openid profile`）、`WEB_OIDC_LABEL`、`WEB_OIDC_CA_FILE`、`WEB_OIDC_ALLOW_INSECURE_LOOPBACK`（隔離試験専用）。

### CLI（サーバー上で実行）

`python -m romlogger_web.auth.cli <command>`（アプリと同じ環境変数を使う）。パスワードは非表示入力 2 回か、group/other が読めないファイル（`--password-file`）。パスワード・ハッシュ・トークンは表示しない。

`create-owner --username U`、`add-user --username U --role owner|viewer [--no-password]`、`set-password --username U`（全セッション失効・ロック解除）、`unlock (--username U | --all)`、`set-mode local|hybrid|sso_only`（復旧は `set-mode local`）、`link-oidc --username U --subject S [--issuer I]`、`unlink-oidc --username U`、`disable-user`／`enable-user --username U`、`revoke-sessions (--username U | --all)`、`status`、`backup --out FILE`（SQLite online backup、0600、上書きしない。復元は停止中にファイルを置き換える）。
