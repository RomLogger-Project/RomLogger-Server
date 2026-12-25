# アーキテクチャ（W1 2026-12-20、モジュール構成 2026-12-21、認証 W6 2026-12-21）

## 1. 全体

```
ブラウザ（PC/スマホ）
   │ HTTPS
   ▼
任意の HTTPS 入口（Cloudflare Tunnel、nginx、Caddy 等。Access 等の外側の認証は任意）
   │
   ▼
web コンテナ（1個, 127.0.0.1 のみ bind）
   ├─ auth guard   全 /api/* でアプリのログイン（セッション）を要求、owner/viewer、Origin/CSRF
   ├─ FastAPI      /api/auth/*（ログイン・OIDC）、/api/*（読み取り専用 API）、/api/admin/*（owner → admin-api）
   └─ 静的配信     /*  Vue 3 SPA（multi-stage build 済み、データを含まない）
        │                                   │                          │
        │ psycopg, pool≤4, READ ONLY        │ SQLite（volume web-auth）  │ 内部トークン＋Web 署名 assertion
        ▼                                   ▼                          ▼
 既存 PostgreSQL 16（Server の DB）     auth store（利用者・セッション・  admin-api（profile admin、内部 network のみ、
 ロール romlogger_web の列単位 SELECT    SSO 紐付け・モード・認証監査）   ロール romlogger_admin）
                                                   ↑ 任意：汎用 OIDC IdP（Discovery/JWKS/トークン交換、Web から外向き）
```

- Server アプリ・MCP・Server の Python パッケージには実行時依存しません。依存するのは DB の表と列（[db-read-contract.md](db-read-contract.md)）だけです。
- 認証はアプリ自身のログイン（[Web 認証 共有契約 v1](../../docs/interfaces/web_auth_v1.md)）。既定 `local`（ユーザー名・パスワード）、任意で汎用 OIDC SSO（`hybrid`／`sso_only`）。Cloudflare Access 等の外側の層があってもアプリのログインは省略しません。
- 永続化は Web 専用の小さな SQLite（auth store、volume `web-auth` の `/data/auth.sqlite3`）だけです。製品 DB への書き込み・認証用の表・migration はありません。IdP サーバー・Redis・キュー・認証用の別コンテナも既定構成に含みません。UI の選択（テーマ、地図タイルの同意、プリセット）はブラウザの localStorage ですが、パスワード・セッション ID・CSRF トークン・OIDC のトークンは保存しません。
- 本番の入口（Tunnel／nginx 等）の設定・公開は別承認です。運用は [ops/operations.md](ops/operations.md)（§7 認証）、入口の例は [ops/cloudflare-access.md](ops/cloudflare-access.md)。

## 2. バックエンド（`backend/romlogger_web/`）

| ファイル | 責務 |
| --- | --- |
| `config.py` | 環境変数（`WEB_*`）の読み込みと範囲検査。上限値の既定。管理 API の URL・内部トークン・assertion 鍵、認証（`WEB_AUTH_DB_PATH`、Cookie、セッション期限、`WEB_PUBLIC_ORIGIN`、`WEB_OIDC_*`） |
| `db.py` | 接続プール、読み取り専用トランザクション、psycopg 例外を固定文言へ変換（DB の生メッセージを返さない） |
| `contract.py` | 読み取り契約の実行時検査。必要列が読めない・書込権限がある・秘密列や対象外表が読める・schema 版が未検証、のいずれでも全データ API を 503 で停止（fail closed）。結果は成功 60 秒・失敗 10 秒キャッシュ |
| `queries/` | 機能別の SQL（固定 SQL＋パラメーター束縛のみ）。`common`（実測/合成、gap/event の区分）・`catalog`・`overview`・`logs`・`series`・`trips`・`export`。`queries/__init__.py` が再公開するので route からは `from . import queries as q` |
| `routes/` | 機能別の読み取り API。各モジュールは `register(app, ctx)` を持つ（`catalog`・`logs`・`analysis`・`trips`・`export`） |
| `http.py` | 入力検証（UUID、日付、パラメーター ID の文字種、件数・期間上限）、表示 TZ の暦日範囲、CSV セルの無害化、route 共通の `Ctx` |
| `admin_client.py` | 管理機能の転送（`/api/admin/*` → 管理 API `/admin/v1/*`）。owner の principal だけ、GET/POST と許可したパス形だけ。上流へ送るのは内部トークンと、転送ごとに署名する短寿命の owner assertion（HS256、`htm`/`htu` 束縛、`jti`）だけで、ブラウザのヘッダー・Cookie・Access JWT はコピーしない。未設定なら無効 |
| `app.py` | アプリ組み立て（auth guard ミドルウェア、セキュリティヘッダー、`/api/status`（`auth.mode` を含む）、route 登録、SPA 配信） |
| `access.py` | 任意の Cloudflare Access JWT 再検証（RS256、aud、iss、exp）。外側の任意の追加防御で、アプリの認証ではない。設定時は guard の最初に全パスで必須 |
| `auth/principal.py` | 共通の `WebPrincipal`（user_id、username、role、method、session_ref）。local／OIDC のどちらでも同じ形 |
| `auth/store.py` | SQLite auth store（表の作成は冪等、再初期化しない、WAL、ファイル 0600）。online backup |
| `auth/passwords.py` | Argon2id（argon2-cffi）のハッシュ・照合、ユーザー名の正規化、パスワード方針（12〜256 文字） |
| `auth/sessions.py` | サーバー側セッション（ID は SHA-256 だけ保存、ログインごとに再発行、絶対・無操作期限、失効）と Cookie `__Host-rl_session` |
| `auth/ratelimit.py` | ログイン試行制限（ユーザー名ごと・接続元ごと、SQLite に永続、キーは SHA-256） |
| `auth/oidc.py` | 汎用 OIDC RP（Authlib：認可 URL・PKCE S256・トークン交換、PyJWT：ID トークン検証・nonce・azp）。Discovery は設定した issuer からだけ |
| `auth/service.py` | ログイン・パスワード変更・モード規則（local／hybrid／sso_only、切替時の失効、sso_only の条件）・SSO 紐付け。HTTP と CLI で共用 |
| `auth/guard.py` | 全リクエストの検査：allowlist 以外の `/api/*` はセッション必須（401）、`/api/admin/*`・`/api/auth/settings*` は owner（403）、POST は同一 Origin＋`X-RomLogger-CSRF`＋JSON（403/415） |
| `auth/routes.py` | `/api/auth/*`（config、login、logout、session、password、settings、OIDC start/callback） |
| `auth/cli.py` | サーバー上の管理 CLI（`create-owner`、`add-user`、`set-password`、`unlock`、`set-mode`、`link-oidc`、`disable-user`、`revoke-sessions`、`status`、`backup` など）。最初の owner 作成と `set-mode local` による復旧の唯一の経路 |

依存の向き：`routes → http, queries → common`、`app → auth`（guard・routes）、`admin_client → auth.principal`。`auth/` は queries・routes を知りません。route は SQL を持たず、queries は HTTP を知りません。Server 本体（`product_v1`）は import しません。

### 読み取り機能の追加手順

1. `queries/<name>.py` に SQL と整形を書き、`queries/__init__.py` に再公開を 1 行追加。
2. `routes/<name>.py` に `register(app, c)` を書き、`app.py` の `ROUTES` に追加。
3. 新しい表・列を読むなら `contract/romlogger_web_role.sql` と `contract.py` の必要列を同時に更新（契約外は fail closed）。
4. `tests/` に単体試験と（DB が要るなら）`test_api.py` 形式の試験を追加。

### 主要な判断

- **実測/合成の分離**：観測は `source_kind='synthetic'` を合成、それ以外（ecu、device_sensor）を実測とします。系列・統計・CSV は必ずどちらか一方です。カレンダーと run 一覧だけが両方を数え分けて示します。
- **gap/event の区分**（PR #127 レビュー P1 で変更）：`source_kind` が `synthetic` なら合成、`ecu` なら実測です。Android 端末は実測・合成を問わず gap/event を常に `source_kind='agent'` で送るため、agent のマーカーはその run の観測の区分を引き継ぎます（合成の観測だけ → 合成、実測の観測だけ → 実測、混在または観測なし → `unknown`「区分不明」）。`unknown` は実測とも合成とも表示せず、欠測を隠さないために実測・合成どちらの結果にも含めます（API と CSV では `unknown` と明示、画面では区別しません）。API の `markers[].data`、CSV の `data_class`、カレンダーの gap 件数で同じ規則を使います。`source_kind` は原値（agent）のまま返します。
- **時刻**：保存は UTC。表示 TZ の暦日 `[00:00, 翌00:00)` を UTC に変換して検索します（DST にも対応する `zoneinfo`）。日跨ぎ run は両日に現れ、`spans_midnight` を付けます。
- **run の範囲**：run 一覧は「期間内に記録を持つ run」を、その run 全体の範囲で返します。重複は同じ車両の run 同士で取得時刻の範囲が交わるものです（期間内に見つかった run 同士で判定）。
- **単位**：単位はプロファイル改訂ごとに決まります。同じパラメーターで単位が異なる場合は別系列のまま返し、換算しません（`unit_conflict`）。
- **間引き**：範囲内の点数が上限（既定 4000）を超えると、等幅の時間区間ごとに最小値と最大値の 2 点を返します（M4 に近い方式、極値を保持）。原本ではない旨を `downsampled` で返し、統計は原本で計算します。空の区間が `series_break_seconds` を超えると切れ目（null）を入れます。
- **欠測**：値がない観測は点を作りません。`missing_count` は「その項目を宣言したプロファイルの観測なのに値がない件数」です。
- **GNSS 区間と距離**：run／segment の変化、10 秒超の途切れ、緯度経度の組がない GNSS 観測（速度・高度のみ等。その点は除外）、水平精度 50 m 超（その点は除外）、90 m/s 超の跳びで区間を切り、区間内だけでハバーサイン距離を合計します。地図用の点は区間ごとに最大 3000 点へ間引きます（端点は保持）。
- **CSV**：long 形式（1 行 = 1 観測値）。CSV 行は SQL 側で整形します。記録は `(vehicle_id, captured_at, record_id)` の索引順に最大 1000 件ずつ、1 回ごとに短い読み取りトランザクションで読みます。全体を 1 文で数えたり並べ替えたりしないため、データ量が増えても `statement_timeout` に当たらず、受信側が遅い間も接続を占有しません。1 回分が時間切れになったら件数を減らして読み直します。対象は要求時刻の `received_at` 上限でそろえますが、1 つのスナップショットではないため近似です（厳密なスナップショットは #137）。画面の行数・サイズは上限側の見積もりで、数えられなくても出力できます。1 つの CSV は既定 500 万行が上限（見積もり超過は 413、出力中も強制）。全 run の一括出力は `export.zip`（run ごとの CSV、100 万行で分割、上限なし）。`export.zip?format=romraider` は同じ読み取り方で ECU の記録だけを RomRaider Logger 互換の横持ち CSV にします（行の組み立ては `romraider.py`、DB に依存しない）。文字列セルは表計算の数式解釈を防ぐため先頭が `= + - @ タブ CR LF | %` なら `'` を付けます。緯度経度は `include_position=true` のときだけ出力します。途中で失敗した場合はファイル末尾に `#EXPORT_INCOMPLETE` 行（ZIP は `EXPORT_INCOMPLETE.txt` も）を書きます（ヘッダー送信後はステータスを変えられないため）。経緯と計測は [progress/2026-12-24_export_all.md](progress/2026-12-24_export_all.md)。
- **ログ**：コンテナではアクセスログを無効にしています（クエリに日付や run ID が入るため）。パスワード・セッション Cookie・CSRF トークン・OIDC のコード／トークン・assertion・JWT・メールアドレスは記録しません。認証の事象は auth store の `auth_audit` に、actor を SHA-256 先頭 16 桁にして残します。

## 3. フロントエンド（`frontend/src/`）

| 場所 | 内容 |
| --- | --- |
| `app/` | シェル（`App.vue`：ナビ・車両選択・テーマ）、`router.ts`、`guard.ts`（未ログインは `/login`、役割で画面を制限。表示の制御だけで、認可はサーバー）、`UserMenu.vue`・`PasswordDialog.vue`（ログイン中の利用者・役割、パスワード変更、ログアウト）、`features.ts`（機能の登録一覧）、`feature.ts`（`FeatureDef` 型）、`nav.ts`、`vuetify.ts`（配色）、`chrome.css`（メニュー・上部バー・カードの塗り分け）、`BrandMark.vue`（アイコンと名称） |
| `shared/` | 機能をまたぐものだけ：ログイン状態（`auth.ts`、メモリだけに保持し localStorage へ書かない）と認証 API クライアント（`authApi.ts`）、読み取り API クライアントと型（`api.ts`、401 で再ログインへ）、管理 API クライアント（`adminClient.ts`）、UI 状態（`store.ts`）、時刻（`time.ts`・`datetime.ts`）、アイコン、ECharts 登録（`charts/`）、共通部品（`components/`：区分チップ、状態表示、run 表、パラメーター表） |
| `locales/`・`shared/i18n.ts` | 言語ごとの文言と `tx()`（vue-i18n、MIT）。`main.ts` が 1 言語分だけ読み込んでから `start.ts` でアプリを起動するので、モジュール直下の表（メニュー名など）でも `tx()` を使える。サーバーのエラー文は日本語なので、ほかの言語ではエラーコードから表示する（`shared/serverMessage.ts`） |
| `features/dashboard` | 概況 |
| `features/logs` | ログカレンダー、run 詳細 |
| `features/analysis` | 解析（系列グラフ、比較・統計、分布・散布図、データ品質、プリセット。詳細は [analysis.md](analysis.md)） |
| `features/trips` | 走行履歴（地図、速度グラフ、GNSS 補助） |
| `features/export` | CSV エクスポート |
| `features/info` | 情報・設定 |
| `features/auth` | ログイン画面（`/login`。モードに応じてフォーム／SSO ボタン、初期設定が必要な旨の表示） |
| `features/access` | アクセス設定（`/settings/access`、owner のみ）。認証モード、OIDC 設定の表示、利用者一覧、SSO 紐付け。Web のログインだけを扱い、MCP の設定とは別 |
| `features/vehicles`・`features/plans`・`features/display` | 管理機能（W3・W4・S12）。`requiresAdmin: true` |

依存の向き：`features → shared`、`app → features`。機能どうしは import しません（共有が必要になったら `shared/` へ移す）。

### 画面（機能）の追加手順

1. `features/<id>/` を作り、画面・部品・Composable・型・テストをその中に置く。
2. `features/<id>/index.ts` で `FeatureDef`（`id`、`nav`、`routes`、管理機能なら `requiresAdmin: true`）を default export。
3. `app/features.ts` の `FEATURES` に 1 行追加。メニュー・ルーターは自動で反映され、管理機能は `/api/status` の `admin` が `ok` のときだけメニューに出ます。
4. 管理 API は `shared/adminClient.ts` の `adminGet`/`adminPost` を使う（CSRF ヘッダー・タイムアウト・エラー型は共通）。

- UI キットは Vuetify 4（MIT）。PrimeVue は 5.x で非 OSS ライセンスに移行したため不採用（[research/library_comparison.md](research/library_comparison.md)）。
- アイコンは `@mdi/js` の SVG を同梱。外部 CDN・フォント・解析サービスなし。
- 地図タイルは既定 OFF。ON は確認ダイアログを経て `store.tilesConsent` を立てたときだけ `tile.openstreetmap.org` を読み込みます（CSP の img-src もこの origin だけ許可）。
- グラフの時刻表示は表示 TZ で自前整形（ECharts はブラウザ TZ で目盛を選ぶため、ラベルだけ TZ 変換）。
- 解析の URL に run・範囲・項目・プリセット・時刻基準を保持し、共有・再読込で同じ表示に戻ります。

## 4. UI レイアウト案と採用

[research/ui_layouts.md](research/ui_layouts.md) の 3 案（監視ダッシュボード型／解析ワークスペース型／走行ジャーナル型）を、共通ナビゲーション 1 本の上で画面ごとに使い分ける折衷案を採用しました。解析画面では「重ね表示（単位別軸）」と「縦に並べる（項目ごと）」の 2 種類のパネル配置を切り替えられます。汎用のダッシュボード編集基盤は作っていません。

## 5. 将来の管理機能（W3/W4）との境界

[admin-boundary.md](admin-boundary.md)、[admin_api_v1](../../docs/interfaces/admin_api_v1.md) §1.2、[web_auth_v1](../../docs/interfaces/web_auth_v1.md) §6 を参照。Web から DB へは書き込みません。管理操作は Web backend の `/api/admin/*` から、owner の principal についてだけ、内部トークンと Web が署名した短寿命の owner assertion を付けて内部の管理 API（`product_v1/admin_api`、専用 DB ロール `romlogger_admin`）へ転送します。assertion の検証・業務ルール・監査は Server 側で行います。管理 API が無効・停止中でも閲覧機能（ログインを含む）はそのまま動きます。
