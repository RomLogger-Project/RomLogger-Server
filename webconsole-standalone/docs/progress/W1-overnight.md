# W1/W2 夜間作業 台帳（2026-12-20 JST 夜〜）

## 基準

| 項目 | 値 |
| --- | --- |
| 指示書 | RomRaiderServer `instructions/web-console-overnight` ブランチ `docs/instructions/2026-12-20_W1-W2_web_console_overnight.md`（コミット 6f3ba30） |
| 親 Issue | RomRaiderServer #126 |
| 基準 Server main | d20e08572d8e20893ba53e2a975e875c1d07b07f（alembic `0008_device_enrollment`） |
| 作業ブランチ | RomRaiderServer `experiment/web-console-transfer`（`webconsole-standalone/`、main へマージしない） |
| 試験 HEAD | PR 本文に記載（最終コミット） |

## 仮定と判断（夜間にオーナーへ確認できなかったもの）

| # | 判断 | 理由 |
| --- | --- | --- |
| A1 | 独立リポジトリを作らず、指示書 §0 の代替（Server の一時ブランチ + `webconsole-standalone/`）を採用 | `POST /user/repos` が 403（Resource not accessible by integration）。権限の回避はしない。移行手順は [../transfer.md](../transfer.md) |
| A2 | UI キットは **Vuetify 4**（PrimeVue 不採用） | PrimeVue 5.x が非 OSS ライセンス（年次キー・再配布禁止）に移行、4.x は更新停止気味。Issue の候補に Vuetify が含まれる。[../research/library_comparison.md](../research/library_comparison.md) |
| A3 | DB 契約は view を作らず **列単位 GRANT** | Server に DDL を追加せずに済み、`has_column_privilege` で実行時に検証できる。将来 schema 変更が頻繁になれば版付き view を検討 |
| A4 | 観測の実測 = `source_kind <> 'synthetic'`（ecu / device_sensor）。gap/event の `agent` は run の観測の区分を引き継ぎ、混在・観測なしは `unknown`（2026-12-21 オーナーレビュー P1 で変更、下記） | Android は gap/event を常に agent で送るため |
| A5 | 概況の件数は「直近 5 run」、最新観測のもう一方の区分は 7 日以内だけ探索 | 全履歴の集計は 5 秒上限と取り込みへの影響から避ける。画面に範囲を明記 |
| A6 | GNSS 区間化：10 秒超の途切れ／精度 50 m 超除外／90 m/s 超の跳び／静止時（<0.5 m/s）の揺らぎは距離に入れない | 設定で変更可（`WEB_GNSS_*`）。距離は「推定」と表示 |
| A7 | 地図タイルは OSM 公式（既定 OFF、確認ダイアログで ON） | 外部送信を最小化。商用・大量利用はしない前提。Referer は origin のみ |
| A8 | W2 の保存系（ブックマーク・メモ・タグ）は未実装 | 永続化には Web 専用ボリュームが必要で、W1 の完成度を優先 |
| A9 | Lab 検証はオーナーの Remote Control 許可後に実施 | 夜間はクラウドの PG16 + Docker で代替検証、翌朝 Lab で実施（下記） |

## 結果（PASS / FAIL / NOT RUN）

### W1

| 要件 | 結果 | 根拠 |
| --- | --- | --- |
| 1 概況（車両/端末、最新受信、件数、パラメーター、オンライン断定なし、合成/実測明示） | PASS | `test_overview`、E2E（「オンライン」表示なし） |
| 2 ログカレンダー/一覧（Asia/Tokyo、日跨ぎ、重複、無データ、合成のみ） | PASS | `test_calendar_*`、`test_runs_flags_and_filters`、E2E |
| 3 解析（検索・複数系列・単位別軸・カーソル・ズーム/パン・範囲・統計・欠測除外・captured/received） | PASS | `test_series_*`、E2E、スクリーンショット |
| 4 プリセット（エンジン/ノック燃調/走行/挙動/品質/カスタム、未取得表示、IMU を横G扱いしない） | PASS | `presets.test.ts`、E2E（`preset-note` に「横G」注記） |
| 5 走行履歴（日別/run別、推定距離、速度、軌跡・開始終了、区間を直線で結ばない、地図なしでも可、タイル既定 OFF） | PASS | `test_trips`、`test_track_*`、E2E（タイル 0 枚・外部通信 0） |
| 6 エクスポート（long 形式、単位・source・欠測・ID、補間なし、座標は明示選択、CSV injection、上限・ストリーム） | PASS | `test_export_*`、`test_csv_safe_*`、E2E |
| 7 ナビゲーション・空/エラー/読込状態・ヘルプ・Docker 手順 | PASS | 全画面 StateBlock、情報ページ、README |
| DB 権限（SELECT のみ、秘密列・対象外表不可、DML/DDL 不可） | PASS | `test_web_role_cannot`（12 種）、`test_web_role_defaults_read_only` |
| fail closed（書込権限・秘密列・対象外表・ロール所属・列不足・未検証版・owner 接続） | PASS | `test_contract_violation_fails_closed`（5 種）、`test_unverified_schema_version_fails_closed`、`test_owner_role_is_rejected` |
| DB 停止・未設定・不正入力・過量 | PASS | `test_db_down_is_safe_503`、`test_not_configured_*`、`test_invalid_inputs`（17 種）、`test_export_row_limit` |
| Access JWT 再検証（任意） | PASS | `test_access_jwt_required_when_enabled`（ローカル鍵、ネットワークなし） |
| Docker build / 起動（read-only、cap drop、loopback） | PASS | ローカル dockerd で build・起動・E2E、CI でも build |
| CI | PASS | GitHub Actions `webconsole-transfer`（URL は PR 本文） |
| Ubuntu Lab での隔離検証（compose.lab.yaml、公式 postgres:16、loopback のみ） | PASS | 下記「Lab 検証結果」（HEAD 4ee07e5） |
| 本番 VPS・Cloudflare・本番ロール | NOT RUN（対象外） | 別承認事項 |

### W2

| 項目 | 結果 | 備考 |
| --- | --- | --- |
| グラフと地図の時刻カーソル連動（走行履歴の速度グラフ→地図マーカー、線クリックで時刻・速度） | PASS（手動確認＋スクリーンショット） | 解析画面のグラフと地図の連動は未実装 |
| ズームした範囲の再取得（高解像度） | PASS | ボタン式 |
| パネル配置プリセット切替（重ね/縦並び） | PASS | 保存はブラウザ localStorage（UI 選択のみ） |
| 別日/別 run 比較、散布図、ヒストグラム、閾値イベント | NOT RUN | 後続候補 |
| ブックマーク・メモ・タグ・お気に入り | NOT RUN | 後続候補（Web 専用 SQLite が必要） |
| 品質レポート、日別サマリー、GPX/GeoJSON/PNG、MCP 用プロンプト生成 | NOT RUN | 後続候補 |
| W3/W4 管理機能の設計・API 提案 | PASS（設計のみ） | [../admin-boundary.md](../admin-boundary.md) |

## 試験の再現

```bash
# PostgreSQL 16（CREATEDB/CREATEROLE できる管理ロール）を用意
cd webconsole-standalone/backend && pip install -r requirements-dev.txt
WEB_TEST_PG_ADMIN_URL=postgresql://<admin>:<pw>@127.0.0.1:5432/postgres python -m pytest -q tests   # 69 passed
cd ../frontend && npm ci && npm run typecheck && npm test                                             # 13 passed
# E2E: 合成 DB を作って起動 → Playwright
python ../tools/synthdb.py create --admin-url <admin URL> --db rlweb_dev --web-password-env WEB_PW
docker build -t romlogger-web:local .. && docker run -d --network host -e WEB_DATABASE_URL=postgresql://romlogger_web:$WEB_PW@127.0.0.1:5432/rlweb_dev romlogger-web:local \
  uvicorn --factory romlogger_web.app:create_app --host 127.0.0.1 --port 8091
E2E_BASE_URL=http://127.0.0.1:8091 npx playwright test --trace off                                   # 6 passed（PC/スマホ）
```

注意：`romlogger_web` はクラスター全体のロールです。試験・`synthdb create` はそのパスワードを変更するため、隔離したクラスターで実行してください（非試験 DB に付与がある場合 `synthdb` は停止します）。

## 性能測定（クラウドセッション、PostgreSQL 16 ローカル、4 vCPU、合成データ）

条件：車両 A に 1 日 1 時間 × 20 日の履歴 run（ECU 8 Hz × 12 項目、GNSS 1 Hz、IMU 10 Hz）＋シナリオ。`v1_records` 1,410,566 行、`v1_values` 11,985,660 行、DB 3,086 MB。2 回目（キャッシュ後）の所要時間。

| API | 所要 | 応答 |
| --- | --- | --- |
| overview | 0.43 s | 10 KB |
| calendar（1 か月） | 0.63 s | 4 KB |
| runs（30 日） | 1.61 s | 13 KB |
| runs（92 日） | 1.68 s | 13 KB |
| run 詳細 | 0.65 s | 8 KB |
| series（1 h run、ECU 4 項目、各 28,800 点 → 間引き） | 1.77 s | 475 KB |
| series（1 h run、IMU 3 項目、各 36,000 点 → 間引き） | 2.11 s | 425 KB |
| series（24 h 範囲、P8） | 0.41 s | 139 KB |
| trips（1 日） | 0.26 s | 78 KB |
| CSV（1 run、2 項目、57,600 行） | 2.03 s | 18 MB |
| CSV（7 日、1 項目、約 20 万行） | 7.93 s | 62 MB（ストリーム） |

1 時間 run 1 本の全項目 CSV（約 78 万行・261 MB）は約 16 秒でストリーム完了（1 h bulk 条件）。すべて 5 秒の問い合わせ上限内（CSV はカーソルで分割取得）。期間指定の run 一覧と月カレンダーは期間内の記録数に比例するため、長期運用では日別集計 view を後続で検討（P2）。

## Lab 検証結果（2026-12-21 朝、Ubuntu Lab、Docker 29.10.2 / Compose v5.8.1、HEAD 4ee07e5）

| 手順 | 結果 |
| --- | --- |
| `up -d --build` / `run --rm seed`（LAB_BULK_HOURS=1） | PASS（112 秒 / 66 秒、records 146,947、values 1,175,580） |
| `/api/status` | contract.ok=true、schema 0008、access_jwt_verification=false。`/calendar` は 200 で HTML |
| web ロールで `token_sha256` の SELECT、`v1_vehicles` への INSERT | どちらも permission denied（読み取りは可） |
| calendar / runs / trips | 0.50〜0.62 s / 0.36〜0.46 s / 0.70〜0.83 s |
| series（1 h run、4 項目） | 2.1〜3.1 s（同時負荷下 5.7 s）、475 KB、間引き後 4000/4000/4000/2313 点 |
| export.csv（1 h run、P8） | 5.4〜6.6 s、28,802 行、8.8 MB |
| export.csv（1 h run、全項目） | 105 s、261 MB（P2：後続候補へ） |
| メモリ | web 56.8 MiB（全量 export 中も最大 61 MiB）、db 195〜200 MiB |
| 片付け | `down -v` でこのプロジェクトの資源のみ削除（イメージ `romlogger-web:local` は残置） |

注：`exec` を使う場合も `--env-file lab.env` が必要（compose の変数補間のため。docs/ops/lab.md の記載どおり）。

## 独立レビュー（サブエージェント、読み取りのみ）

P0/P1 なし。P2 5 件はすべて修正済み（間引き系列の run 境界、ロール所属の検査、gap/event の区分分離、静止時の距離加算、試験によるロールのパスワード変更）。P3 のうち JWT 検証のスレッド化、TZ の 422 化、解析 API の緯度経度拒否、ツールチップの許容差、received_at 軸の切断、OSM の Referer は修正済み。残り（日付なし run 一覧の件数上限、観測なし run の集計範囲、系列 API の文数）は後続候補。

## オーナーレビュー対応（2026-12-21、review 6433570057、対象 HEAD b8566de）

| 指摘 | 対応 | 試験 |
| --- | --- | --- |
| P1 Android の合成 run の event/gap（`source_kind=agent`）が実測扱い | agent マーカーは run の観測の区分を引き継ぐ（合成のみ→合成、実測のみ→実測、混在・観測なし→`unknown`）。`unknown` は両方の表示に「区分不明」と明示して含める。API `markers[].data`（`source_kind` 原値も返す）、UI チップ・グラフの注記、CSV `data_class`、カレンダーの gap 件数で同じ規則。合成 fixture の A-1212 合成 run を Android の wire と同じ agent の event/gap に変更し、混在 run（A-1216）を追加 | `test_agent_markers_android_wire`、`test_export_agent_marker_class`、`test_calendar_classes_tokyo` |
| P2 緯度経度が欠測した GNSS 点の前後が結ばれる／高度のみの行が消える | 緯度経度の組がない GNSS 観測で区間を閉じる（点は除外として数える）。`gnss_points` を LEFT JOIN にして値のない GNSS 観測も残す | `test_track_breaks_at_point_without_coordinates`、`test_trips_break_at_coordless_gnss` |
| P2 CSV の事前件数と出力が別 snapshot | 事前件数のトランザクション開始時刻を `received_at` の上限にして出力も同じ記録を対象にする。名称・単位定義は出力と同じトランザクションで読む。出力中も行上限を強制し、超えたら `#EXPORT_INCOMPLETE` で打ち切る。上限時刻より前に始まり後で確定した取り込みだけは差が出うる（行上限は保証） | 既存 `test_export_*`（`X-Export-Rows` と行数の一致） |

試験：backend 73 passed（PG16、`WEB_TEST_PG_ADMIN_URL`）、vitest 13 passed、vue-tsc・vite build OK、Playwright E2E 6 passed（uvicorn + 新 fixture）。Lab の再試験は未実施（変更はクエリと fixture のみ）。本番配備ゲート・リポジトリ方針（モノレポ `webconsole/` 案）はオーナー判断待ちのため未着手。

## 後続候補（P2/P3）

- 解析グラフと地図のカーソル連動、比較・散布図・ヒストグラム（W2 残り）
- ブックマーク・メモ（Web 専用 SQLite ボリューム）
- 日別集計 materialized view（Server 側の別変更）
- 日付なし run 一覧（最新 200 run まで）のページング
- スマホ幅で「合成」ボタンの文字が切れる（アイコンは表示）
- 項目を絞らない全量 CSV が Lab で遅い（1 時間 run・約 78 万行・261 MB で 105 秒）。CSV 生成（Python の行ごとの整形）の高速化、または全量出力時の確認表示を検討（P2）
