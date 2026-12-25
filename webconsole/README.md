# RomLogger Web Console

RomLogger（ECU・GNSS・IMU）の蓄積データを、ブラウザから日付・run 単位で確認・解析・エクスポートする個人用の Web コンソールです。閲覧は **読み取り専用** の DB ロールだけで動き、車両・端末・ペアリング・計測計画の管理（W3/W4）は Server 側の管理 API（`product_v1/admin_api`）を経由します（Web 自身は書き込み権限を持ちません）。AI／MCP とは独立しています。利用には **アプリ自身のログイン** が必要です（W6、既定はユーザー名・パスワード。汎用 OIDC SSO は任意）。親要件は [RomLogger-Server #126](https://github.com/RomLogger-Project/RomLogger-Server/issues/126)、作業指示は Server の `docs/instructions/2026-12-20_W1-W2_web_console_overnight.md` です。

> **置き場所**：RomRaiderServer のモノレポ内の独立 Web アプリ `webconsole/` です（2026-12-21 オーナー決定、[統合指示書](../docs/instructions/2026-12-21_WEB_W1-W4_parallel.md)）。独立した Docker イメージ・Compose・DB ロール・CI（`.github/workflows/webconsole-ci.yml`）を持ち、Server 本体の Python パッケージを import しません。経緯は PR #127（移送元）。

## 画面

| 画面 | 内容 |
| --- | --- |
| ダッシュボード | 最近の記録、センサー別の最終受信・取得（経過時間）、車両・端末、件数、計測項目（「オンライン」とは表示しない） |
| ログカレンダー | 月カレンダー（記録の件数、GNSS の有無、欠測）と選んだ日の記録、期間検索。メニューから開くと最新の記録の日を表示 |
| 記録の詳細 | 取得時刻と受信時刻の範囲、センサー別件数、区間、欠測・イベント、計測項目 |
| 解析 | 点検（目安の範囲から外れた値と根拠のグラフ）、系列グラフ（run または時間範囲、パラメーター検索・最大8系列、単位ごとの軸（重ね表示）／項目ごとの縦並び、時刻カーソル共有、ズーム/パン、範囲の再取得、captured_at／received_at 切替、統計（件数・欠測・最小/最大/平均）、プリセット）、比較・統計（最大 4 件）、分布・散布図（補間なしの最近傍ペア）、データ品質（周期・途切れ・遅延・欠測）。詳細は [docs/analysis.md](docs/analysis.md) |
| 走行履歴 | 日別・run別の推定距離（連続した有効GNSS区間のみ）、速度統計、地図上の軌跡（区間ごとに分割、開始=緑・終了=赤）、速度グラフと地図の時刻連動（W2） |
| エクスポート | run／期間・項目を指定した long 形式 CSV（緯度経度は明示選択時のみ）。事前に行数・サイズを表示、gzip 転送 |
| 車両・端末（管理） | 車両登録、ペアリングコード発行（1 回だけ表示）、端末一覧・失効、コード履歴（コード値は出さない） |
| 計測計画（管理） | 草案の確認、内容ハッシュ先頭 12 桁の復唱による承認、却下・取消、許可した端末への配送と適用状態の確認 |
| 車載表示（管理） | 車載端末に出す表示の要求（内蔵5種または項目指定、計測変更への連動）、反映・拒否の確認、取消 |
| 情報・設定 | DB読み取り契約の状態、上限値、テーマ、地図タイルの同意（既定 OFF）、使い方、管理機能の状態 |
| ログイン | ユーザー名・パスワード（`local`・`hybrid`）、SSO ボタン（`hybrid`・`sso_only`、OIDC 設定時だけ表示）。右上のメニューでログイン中の利用者・役割の確認、パスワード変更、ログアウト |
| サーバー設定（owner） | 公開 URL、遠隔変更と圧縮のスイッチ、タイムゾーン |
| AI 接続（owner） | AI 接続のオン・オフ、接続用の URL、接続できるアプリ、利用者ごとの許可と車両 |
| アクセス設定（owner） | 認証モード（local／hybrid／sso_only）の切替、SSO の設定、利用者の追加・役割・無効化・パスワード再設定、自分の SSO 紐付けと解除。環境変数で決めた項目は表示だけ |

役割は `owner`（閲覧＋管理＋アクセス設定）と `viewer`（共有された車両だけ。[車両ごとの権限](../docs/interfaces/vehicle_access_v1.md)）だけです。管理画面は owner か車両の管理者で、かつ管理 API が有効で到達できるとき（`/api/status.admin=ok`）だけメニューに出ます（viewer は API でも 403）。管理 API を止めても閲覧は続きます。

スクリーンショット（架空の試験データ）: [docs/screenshots/](docs/screenshots/)

## データの扱い（重要）

- 画面に出すのは実測データだけです。合成データは開発・試験用で、画面に表示する手段はありません（API では `data=synthetic` を指定できます）。両者は **混ぜません**。
- 表示言語は日本語と英語です。ブラウザーの設定に合わせ、「情報・設定」とログイン画面で変えられます（変えるとページを読み込み直します）。言語を増やすときは `frontend/src/locales/` にファイルを足し、`frontend/src/shared/i18n.ts` の `LANGUAGES` に 1 行加えます。
- 画面の文言（日本語）：run は「記録」、gap は「欠測」、segment は「区間」と書きます。内部の名前（captured_at、fail closed など）、「〜しません」という設計の断り書き、画面を見れば分かる説明は書きません。
- 欠測は 0 や直前値で埋めません。グラフは欠測・別 run・別 segment・gap 記録で線を切ります。
- 長い範囲のグラフは間引き表示（区間ごとの最小・最大）で、「間引き表示（元データ N 点）」と表示します。統計は原本の値から計算します。
- IMU は端末（スマホ）座標系の生値で、重力を含みます。車両の前後G・横Gとしては扱いません。
- 日付は表示タイムゾーン（既定 Asia/Tokyo）の暦日です。保存は UTC です。
- 地図の背景タイルは既定で取得しません。有効にすると、表示中の地図範囲（＝位置）がタイル提供者に伝わります。

## 構成

FastAPI + psycopg（API と静的配信を 1 コンテナ）、Vue 3 + TypeScript + Vite、Vuetify 4、Apache ECharts 6（vue-echarts）、Leaflet 1.9。認証はアプリ自身のログイン（[Web 認証 共有契約 v1](../docs/interfaces/web_auth_v1.md)）で、利用者・セッション・SSO 紐付けは Web 専用の SQLite（volume `web-auth`）に保存します。Cloudflare Access などは任意の外側の層です。DB は既存 PostgreSQL 16 に専用ロール `romlogger_web` の列単位 SELECT だけで接続します。詳細と機能の追加手順は [docs/architecture.md](docs/architecture.md)、管理の境界は [docs/admin-boundary.md](docs/admin-boundary.md)、DB 契約は [docs/db-read-contract.md](docs/db-read-contract.md)、API は [docs/api.md](docs/api.md)。

## 起動（ローカル／Lab）

隔離した合成データ環境（PostgreSQL 16 込み）:

```bash
cp lab.env.example lab.env          # パスワードを生成して記入（openssl rand -hex 16 など）
docker compose -f compose.lab.yaml --env-file lab.env up -d --build
docker compose -f compose.lab.yaml --env-file lab.env run --rm seed
docker compose -f compose.lab.yaml --env-file lab.env exec web python -m romlogger_web.auth.cli create-owner --username lab
# → http://127.0.0.1:28091/ でログイン（Lab は平文 HTTP の loopback なので WEB_COOKIE_SECURE=false）
docker compose -f compose.lab.yaml --env-file lab.env down -v   # このプロジェクトだけ削除
```

Server＋管理 API＋Web を一式で起動する隔離 Lab（W5 受入）は、リポジトリ直下で `sh scripts/acceptance/web_w5_lab.sh`（[docs/ops/lab.md](docs/ops/lab.md)）。

既存 DB に接続する場合（`romlogger_web` ロールが必要。本番 DB への作成は別承認。Server の Compose に重ねる構成は [docs/ops/operations.md](docs/ops/operations.md) §6）:

```bash
cp .env.example .env   # WEB_DATABASE_URL を設定
docker compose up -d --build        # 127.0.0.1:8090 のみで待ち受け
docker compose exec web python -m romlogger_web.auth.cli create-owner --username <name>   # 最初の owner（パスワードは非表示入力 2 回）
```

最初の owner はサーバー上の CLI でだけ作れます（公開の初期設定画面・既定パスワードはありません。owner がいない間はログイン画面に「初期設定が必要」と出るだけでデータは見えません）。利用者の追加・パスワード再設定・ロック解除・OIDC SSO（hybrid／sso_only）・復旧（`set-mode local`）・auth store のバックアップは [docs/ops/operations.md](docs/ops/operations.md) §7。外部から使うときは任意の HTTPS 入口（nginx、Caddy、Cloudflare Tunnel など）を前に置き、`WEB_PUBLIC_ORIGIN` を設定します。

開発: `backend/` で `pip install -r requirements-dev.txt`、`uvicorn --factory romlogger_web.app:create_app --port 8090`、`frontend/` で `npm ci && npx vite`（/api を 8090 へプロキシ）。開発で `uvicorn` を直接使う場合も最初の owner は `python -m romlogger_web.auth.cli create-owner --username <name>`（`WEB_AUTH_DB_PATH` を書ける場所に設定し、平文 HTTP なら `WEB_COOKIE_SECURE=false`）。運用・停止・設定値・認証は [docs/ops/operations.md](docs/ops/operations.md)、HTTPS 入口の例（Cloudflare Tunnel、任意で Access を外側に追加）は [docs/ops/cloudflare-access.md](docs/ops/cloudflare-access.md)。

## 試験

| 種類 | コマンド | 内容 |
| --- | --- | --- |
| API・DB | `WEB_TEST_PG_ADMIN_URL=postgresql://admin:pw@127.0.0.1:5432/postgres python -m pytest -q backend/tests` | 使い捨て DB（`rlweb_test_*`）に Server schema（`contract/server_schema.sql`、0009）と合成データを作り、権限・fail closed・境界条件・CSV を検査（未設定は skip、CI は `WEB_TEST_REQUIRED=1` で失敗扱い）。認証（`test_auth_local.py`・`test_auth_oidc.py`・`test_auth_cli.py`、模擬 IdP）は DB なしで動く |
| フロント | `cd frontend && npm run typecheck && npm test` | 型検査、時刻・プリセット・グラフ設定の単体試験 |
| E2E | `cd frontend && E2E_BASE_URL=http://127.0.0.1:8091 E2E_USERNAME=<owner> E2E_PASSWORD=<pw> npx playwright test --trace off`（owner は CLI で作成、平文 loopback の Web は `WEB_COOKIE_SECURE=false`） | ログイン（実 backend に UI でログイン）、日付→run→解析→走行履歴→CSV、解析タブ、車両・端末、計測計画（管理 API はブラウザ内モック）、ログイン画面・アクセス設定の各モード（`auth.spec.ts`、認証 API はモック）（PC/スマホ）、外部通信なし |
| 結合（W5/W6） | `python scripts/acceptance/web_w5_flow.py ...`・`web_w6_auth_flow.py ...`（リポジトリ直下、Lab ランナー `web_w5_lab.sh` が実行） | Web→管理 API→api-v1 の実プロセスでペアリング・失効・計画承認〜模擬配送・CSRF、local/hybrid/sso_only・模擬 IdP・assertion 偽造拒否・CLI 復旧 |

結果は台帳 [docs/progress/WEB_W6.md](docs/progress/WEB_W6.md)（認証、W6）、[docs/progress/WEB_W1-W4.md](docs/progress/WEB_W1-W4.md)（W1/W2 の夜間作業は [W1-overnight.md](docs/progress/W1-overnight.md)）。

## ライセンス・データ

リポジトリには架空データだけを置きます（実ホスト名・秘密・実位置履歴・実車 ID なし）。使用ライブラリのライセンスは [docs/research/library_comparison.md](docs/research/library_comparison.md)。画面のフォントは Noto Sans JP（OFL-1.1、`frontend/public/licenses/`）を同梱しています。本プロジェクト自体は [MIT License](../LICENSE) です。
