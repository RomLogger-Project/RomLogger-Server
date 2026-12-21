# アーキテクチャ（W1 2026-12-20、モジュール構成 2026-12-21）

## 1. 全体

```
ブラウザ（PC/スマホ）
   │ HTTPS（本番は Cloudflare Access で本人限定。アプリにログイン機能なし）
   ▼
Cloudflare Tunnel ─▶ web コンテナ（1個, 127.0.0.1 のみ bind）
                      ├─ FastAPI  /api/*  読み取り専用 API
                      └─ 静的配信  /*     Vue 3 SPA（multi-stage build 済み）
                           │ psycopg, pool≤4, READ ONLY + REPEATABLE READ, statement_timeout 5s
                           ▼
                   既存 PostgreSQL 16（Server の DB）: ロール romlogger_web の列単位 SELECT のみ
```

- Server アプリ・MCP・Server の Python パッケージには実行時依存しません。依存するのは DB の表と列（[db-read-contract.md](db-read-contract.md)）だけです。
- 追加の認証基盤・Redis・キュー・別 DB はありません。W2 の設定保存もブラウザの localStorage（UI 選択のみ）で済ませ、サーバー側の永続化はしていません。
- 本番の入口（Access／Tunnel）の設定・公開は別承認です。例は [ops/cloudflare-access.md](ops/cloudflare-access.md)。

## 2. バックエンド（`backend/romlogger_web/`）

| ファイル | 責務 |
| --- | --- |
| `config.py` | 環境変数（`WEB_*`）の読み込みと範囲検査。上限値の既定。管理 API の URL・内部トークン |
| `db.py` | 接続プール、読み取り専用トランザクション、psycopg 例外を固定文言へ変換（DB の生メッセージを返さない） |
| `contract.py` | 読み取り契約の実行時検査。必要列が読めない・書込権限がある・秘密列や対象外表が読める・schema 版が未検証、のいずれでも全データ API を 503 で停止（fail closed）。結果は成功 60 秒・失敗 10 秒キャッシュ |
| `queries/` | 機能別の SQL（固定 SQL＋パラメーター束縛のみ）。`common`（実測/合成、gap/event の区分）・`catalog`・`overview`・`logs`・`series`・`trips`・`export`。`queries/__init__.py` が再公開するので route からは `from . import queries as q` |
| `routes/` | 機能別の読み取り API。各モジュールは `register(app, ctx)` を持つ（`catalog`・`logs`・`analysis`・`trips`・`export`） |
| `http.py` | 入力検証（UUID、日付、パラメーター ID の文字種、件数・期間上限）、表示 TZ の暦日範囲、CSV セルの無害化、route 共通の `Ctx` |
| `admin_client.py` | 管理機能の転送（`/api/admin/*` → 管理 API `/admin/v1/*`）。GET/POST と許可したパス形だけ、CSRF 検査、JWT と内部トークンだけ転送。未設定なら無効 |
| `app.py` | アプリ組み立て（ミドルウェア、セキュリティヘッダー、`/api/status`、route 登録、SPA 配信） |
| `access.py` | 任意の Cloudflare Access JWT 再検証（RS256、aud、iss、exp）。設定時は全パスで必須 |

依存の向き：`routes → http, queries → common`。route は SQL を持たず、queries は HTTP を知りません。Server 本体（`product_v1`）は import しません。

### 読み取り機能の追加手順

1. `queries/<name>.py` に SQL と整形を書き、`queries/__init__.py` に再公開を 1 行追加。
2. `routes/<name>.py` に `register(app, c)` を書き、`app.py` の `ROUTES` に追加。
3. 新しい表・列を読むなら `contract/romlogger_web_role.sql` と `contract.py` の必要列を同時に更新（契約外は fail closed）。
4. `tests/` に単体試験と（DB が要るなら）`test_api.py` 形式の試験を追加。

### 主要な判断

- **実測/合成の分離**：観測は `source_kind='synthetic'` を合成、それ以外（ecu、device_sensor）を実測とします。系列・統計・CSV は必ずどちらか一方です。カレンダーと run 一覧だけが両方を数え分けて示します。
- **gap/event の区分**（PR #127 レビュー P1 で変更）：`source_kind` が `synthetic` なら合成、`ecu` なら実測です。Android 端末は実測・合成を問わず gap/event を常に `source_kind='agent'` で送るため、agent のマーカーはその run の観測の区分を引き継ぎます（合成の観測だけ → 合成、実測の観測だけ → 実測、混在または観測なし → `unknown`「区分不明」）。`unknown` は実測とも合成とも表示せず、欠測を隠さないために実測・合成どちらの表示にも区分不明と明示して含めます。API の `markers[].data`、画面のチップ、CSV の `data_class`、カレンダーの gap 件数で同じ規則を使います。`source_kind` は原値（agent）のまま返します。
- **時刻**：保存は UTC。表示 TZ の暦日 `[00:00, 翌00:00)` を UTC に変換して検索します（DST にも対応する `zoneinfo`）。日跨ぎ run は両日に現れ、`spans_midnight` を付けます。
- **run の範囲**：run 一覧は「期間内に記録を持つ run」を、その run 全体の範囲で返します。重複は同じ車両の run 同士で取得時刻の範囲が交わるものです（期間内に見つかった run 同士で判定）。
- **単位**：単位はプロファイル改訂ごとに決まります。同じパラメーターで単位が異なる場合は別系列のまま返し、換算しません（`unit_conflict`）。
- **間引き**：範囲内の点数が上限（既定 4000）を超えると、等幅の時間区間ごとに最小値と最大値の 2 点を返します（M4 に近い方式、極値を保持）。原本ではない旨を `downsampled` で返し、統計は原本で計算します。空の区間が `series_break_seconds` を超えると切れ目（null）を入れます。
- **欠測**：値がない観測は点を作りません。`missing_count` は「その項目を宣言したプロファイルの観測なのに値がない件数」です。
- **GNSS 区間と距離**：run／segment の変化、10 秒超の途切れ、緯度経度の組がない GNSS 観測（速度・高度のみ等。その点は除外）、水平精度 50 m 超（その点は除外）、90 m/s 超の跳びで区間を切り、区間内だけでハバーサイン距離を合計します。地図用の点は区間ごとに最大 3000 点へ間引きます（端点は保持）。
- **CSV**：long 形式（1 行 = 1 観測値）。CSV 行は SQL 側で整形し（W2-B、旧出力とバイト一致）、サーバー側カーソルで 5000 行ずつストリームします。`Accept-Encoding: gzip` なら gzip で送ります。画面は `GET /api/vehicles/{vid}/export/estimate` で行数・サイズを事前表示し、上限超過時は分割を案内します（計測は [progress/W2-B-export.md](progress/W2-B-export.md)）。事前に件数を数えて上限（既定 100 万行）超は 413。事前件数と出力は同じ受信時刻の上限（事前件数を数えたトランザクションの開始時刻、`received_at <=`）で対象をそろえますが、別トランザクションのため**近似**です（cut 時点で未コミットだった行が後からコミットされた場合や、gap/event の区分判定が cut 以後の観測で変わった場合に、件数・区分がずれうる。厳密なスナップショットは後続 Issue）。行上限は出力中にも強制するので上限超過は起きません。名称・単位の定義は出力と同じトランザクションで読みます。出力中も行上限を強制し、超えたら打ち切って `#EXPORT_INCOMPLETE` 行を書きます。文字列セルは表計算の数式解釈を防ぐため先頭が `= + - @ タブ CR LF | %` なら `'` を付けます。緯度経度は `include_position=true` のときだけ出力します。途中で失敗した場合はファイル末尾に `#EXPORT_INCOMPLETE` 行を書きます（ヘッダー送信後はステータスを変えられないため）。
- **ログ**：コンテナではアクセスログを無効にしています（クエリに日付や run ID が入るため）。JWT・利用者情報は記録しません。

## 3. フロントエンド（`frontend/src/`）

| 場所 | 内容 |
| --- | --- |
| `app/` | シェル（`App.vue`：ナビ・車両選択・実測/合成切替・テーマ）、`router.ts`、`features.ts`（機能の登録一覧）、`feature.ts`（`FeatureDef` 型）、`nav.ts`、`vuetify.ts` |
| `shared/` | 機能をまたぐものだけ：読み取り API クライアントと型（`api.ts`）、管理 API クライアント（`adminClient.ts`）、UI 状態（`store.ts`）、時刻（`time.ts`・`datetime.ts`）、アイコン、ECharts 登録（`charts/`）、共通部品（`components/`：区分チップ、状態表示、run 表、パラメーター表） |
| `features/dashboard` | 概況 |
| `features/logs` | ログカレンダー、run 詳細 |
| `features/analysis` | 解析（系列グラフ、比較・統計、分布・散布図、データ品質、プリセット。詳細は [analysis.md](analysis.md)） |
| `features/trips` | 走行履歴（地図、速度グラフ、GNSS 補助） |
| `features/export` | CSV エクスポート |
| `features/info` | 情報・設定 |
| `features/vehicles`・`features/plans` | 管理機能（W3・W4）。`requiresAdmin: true` |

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

[admin-boundary.md](admin-boundary.md) と [共有契約](../../docs/interfaces/web_w1_w4_shared_contracts.md) を参照。Web から DB へは書き込みません。管理操作は Web backend の `/api/admin/*` から内部の管理 API（`product_v1/admin_api`、専用 DB ロール `romlogger_admin`）へ転送し、認証（Access JWT＋オーナー許可リスト）・業務ルール・監査は Server 側で行います。管理 API が無効・停止中でも閲覧機能はそのまま動きます。
