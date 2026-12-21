# Web Console W1〜W4 台帳（2026-12-21〜、正本）

> **W6（#140）で認証方針を置き換え**：本台帳の「Cloudflare Access 必須・アプリログインなし」は履歴です。現行はアプリ自身のログイン（local 既定、OIDC 任意）と Web 署名の管理 API assertion。[WEB_W6.md](WEB_W6.md) を参照。

W1/W2 夜間作業の履歴は [W1-overnight.md](W1-overnight.md)（PR #127 レビュー対応表を含む）。以降はこの台帳に記録する。

## 基準

| 項目 | 値 |
| --- | --- |
| 指示書 | `instructions/web-console-w3-w4` の `docs/instructions/2026-12-21_WEB_W1-W4_parallel.md`（統合ブランチにも取り込み済み） |
| 基準 Server main | `d20e08572d8e20893ba53e2a975e875c1d07b07f`（alembic `0008_device_enrollment`） |
| 移送元 | PR #127 `experiment/web-console-transfer`（レビュー基準 `b8566de`、レビュー修正 `98cc2f0`） |
| 統合ブランチ | `sprint/web-console-w1-w4`（`98cc2f0` を `--no-ff` merge、`webconsole-standalone/` → `webconsole/` に rename） |
| 共有契約 | [docs/interfaces/web_w1_w4_shared_contracts.md](../../../docs/interfaces/web_w1_w4_shared_contracts.md) |

## タスクと担当

子 PR は base=`sprint/web-console-w1-w4` の Draft。統括がローカルで `merge --no-ff` して push（GitHub 上は merged 表示）。

| タスク | branch / PR | 状態 |
| --- | --- | --- |
| W0/W1 統合・骨格・CI・P1/P2（98cc2f0 継承） | 統括 | 完了（`44c3dae`〜`81bd149`、モジュール化・管理 API 骨格・overlay `3a8d205`） |
| W2-A 解析（比較・分布/散布図・品質・プリセット） | `task/web-w2a-analysis` / #135 | 統合済み |
| W2-B CSV 整合・性能（SQL 整形・gzip・見積もり） | `task/web-w2b-export` / #136 | 統合済み（[W2-B-export.md](W2-B-export.md)） |
| W3-A 管理 API（車両・端末・ペアリング）・監査 0009 | `task/web-w3a-admin-api` / #132 | 統合済み |
| W3-B 車両・端末 UI | `task/web-w3b-vehicles-ui` / #133 | 統合済み |
| W4-A 計測計画 管理 API | `task/web-w4a-plans-api` / #130 | 統合済み |
| W4-B 計測計画 UI | `task/web-w4b-plans-ui` / #134 | 統合済み |
| W5 結合・Lab・独立レビュー | 統括 | 完了（クラウド Docker・Ubuntu Lab 実機とも PASS） |

main 向け統合 Draft PR：#131（merge しない）。

## 仮定

| # | 判断 | 理由 |
| --- | --- | --- |
| B1 | 監査は Server 側の追記専用表（W3-A の migration 0009）に記録 | 指示書 §3 の最小監査。Web 側に書き込み DB を持たせない |
| B2 | Web→管理 API は Web backend が `/api/admin/*` を許可リスト転送（汎用プロキシ）。JWT を転送し、内部トークンを付与 | 機能追加時に Web backend を変更せずに済む。認可は Server 側で一元化 |
| B3 | 監査失敗時：W3 は変更と監査を同一トランザクション（失敗は 500 `audit_failed`）、W4 は計画サービスが自前でコミットするため事後記録＋`audit_recorded:false` | W4 の承認者・決定者は計測表に原子的に残る。統一には計画サービスのトランザクション分割変更が要るため今回は文書化に留める（`audit.py` docstring、`admin_api_v1_plans.md`） |
| B4 | 解析の上限はコード定数のまま `/api/status.limits.analysis` で公開 | 安全上限であり運用で緩める想定がない。表示・確認だけ可能にする |
| B5 | overlay の管理系変数は `:-`（任意）。管理 API 自身が起動時に fail closed | `:?` では閲覧のみの `up web` まで補間エラーになっていた（W5 で発見） |
| B6 | product-mcp は Lab 一式に含めない | IdP（Entra）が要る。MCP の回帰は CI（Product MCP、S4 受入）で確認 |
| B7 | CSV の `COPY` 化・出力用 statement_timeout は見送り（P2） | config 変更と 5 秒上限の例外が要る。カーソル方式で 15→7 秒に短縮済み |

## 結果（PASS / FAIL / NOT RUN）

対象 HEAD は #131 本文に最新を記載。クラウドセッション（PostgreSQL 16、Docker 29）で実行。

| 項目 | 結果 | 証跡 |
| --- | --- | --- |
| Server 試験 `tests/test_product_v1*.py`（0009 まで migrate 済み DB） | PASS 235 | ローカル、`a9338d8` |
| Web backend `webconsole/backend/tests` | PASS 138 | ローカル、W2-B 統合後 |
| vitest / vue-tsc / vite build | PASS 62 / 0 error / OK | ローカル |
| Playwright（pc/mobile、flow・analysis・vehicles・plans） | PASS 34 | ローカル uvicorn＋合成 DB |
| W5 結合（Web→管理 API→api-v1 実プロセス） | PASS 36/36 | `scripts/acceptance/web_w5_flow.py` |
| W5 Lab 一式（`compose.webconsole.lab.yaml`、実 migration＋db_roles＋web ロール＋seed、loopback 検査、管理 API 停止時の閲覧継続、ログの秘密検査、down -v） | PASS（フロー 36/36＋追加 11） | `scripts/acceptance/web_w5_lab.sh`、クラウド Docker |
| CSV 再計測（1 h・78.9 万行、Docker） | 非圧縮 8.6 s / 261 MB、gzip 8.9〜9.2 s / 19.3 MB、web 最大 80 MiB | `LAB_BULK_HOURS=1` |
| overlay 補間（閲覧のみ／admin profile） | PASS | `docker compose ... config --services` |
| CI（#131、`530fa2c`） | PASS（Server 9 ジョブ＋webconsole-ci backend/frontend/e2e） | GitHub Actions |
| Ubuntu Lab 実機での一式受入（`LAB_BULK_HOURS=1 sh scripts/acceptance/web_w5_lab.sh`、HEAD `530fa2c`） | PASS 13/13、フロー 36/36、exit 0、web 最大 82 MiB | Lab スレッド（4 コア/15 GB）、down -v 済み |
| CSV 再計測（Lab 実機、1 h・78.9 万行） | 非圧縮 33〜46 s / 261 MB、gzip 36〜47 s / 19.3 MB、最初のバイト 1.1〜2.4 s | 旧 Lab 値 105 s（Tunnel 経由）から短縮。クラウドの約 4〜5 倍。許容時間の判断は P2 |
| 独立レビュー（サブエージェント） | P1 なし、P2 2 件・P3 3 件を `a9338d8` で修正、P3 2 件は残課題 | 下表 |
| 実 Cloudflare Access / 実 Entra / 実端末 / 本番 | NOT RUN（禁止範囲） | — |

### 独立レビュー指摘

| # | 指摘 | 対応 |
| --- | --- | --- |
| P2-1 | plans の audit import フォールバックが監査を黙って無効化しうる | 削除（通常 import） |
| P2-2 | 不正形式の対象 ID で拒否された試行が監査に残らない | `target_id=NULL` で記録、試験追加 |
| P3-1 | audit docstring と W4 の動作の不一致 | docstring 更新 |
| P3-2 | admin-api が api-v1/MCP と同じ既定ネットワーク | 残課題（本番適用時に専用ネットワーク化を検討、オーナー判断） |
| P3-3 | ペアリングコード発行後に監査失敗すると平文が表示されないまま有効 | 残課題（再発行で置換される。UI 案内の改善は別 Issue 候補） |
| P3-4 | JWKS URL と issuer のホスト一致を未検査 | 検査を追加、試験追加 |
| P3-5 | web ロール SQL の対象 schema 注記が 0008 のまま | 注記追加 |

### オーナー判断が必要な事項

1. 本番 DB への `romlogger_web` / `romlogger_admin` 作成と overlay 適用（[../ops/operations.md](../ops/operations.md) §6）。
2. Cloudflare Access のアプリ設定（Web 専用ホスト、AUD、owner の許可リスト）と実経路での受入。
3. 実端末への計画配送（現在は `simulated` 端末のみ。実配送は独立安全条件の成立後）。
4. W2-B の P2（`COPY` 化と出力用 statement_timeout。Lab 実機で全項目 1 時間は 33〜47 秒）、W2-A の P2（24 h 高密度データで quality が 5 秒に近づく）。

## オーナー最終統合レビュー対応（2026-12-21、review 6434059378、対象 `9e6c686`）

| # | 指摘 | 対応 |
| --- | --- | --- |
| P1-1 | 0008→0009 の本番更新手順に既存 api-v1／product-mcp の再配備がない。既存ボリュームでの移行を Lab で確認 | `docs/ops/operations.md` §6 を書き直し（バックアップ＋MCP ストア退避、新イメージ事前 build、更新窓で db-setup exit 0→api-v1/product-mcp 再作成→Server 確認→Web/管理、Web だけのロールバックと Server 全体復旧の区別、0009 downgrade 不可と復元時のデータ喪失）。予行スクリプト `scripts/acceptance/web_upgrade_0008_0009.sh` を追加 |
| P1-2 | Cloudflare 入口手順が単独開発（8090）のままで本番 overlay（18091）と不一致、裸の localhost `/api/status` は JWT 有効時 403 | `docs/ops/cloudflare-access.md` を A 単独開発／B 統合本番に分離。B は Access アプリ→`.env.production`→既存 tunnel に `<console-host>`→`127.0.0.1:18091` を追加（Protect with Access）→ホスト限定の Cache bypass・Redirect→認証済みブラウザで `/api/status` 確認。既存 API／MCP の route は不変 |
| P2 | CSV の事前件数と出力は別トランザクションで近似 | 文書に「近似」と明記（architecture.md、api.md）、後続 #137 |

### 0008→0009 移行予行の結果

| 環境 | 結果 | 内容 |
| --- | --- | --- |
| クラウド Docker（旧 `bf0254d` → 新 `sprint` 作業ツリー） | PASS 34/34 | 旧スタックで端末・取り込み・MCP 付与→pg_dump→新イメージ事前 build（旧は稼働継続）→stop→新 db-setup exit 0・0009・`romlogger_admin`・db_roles check→api-v1/product-mcp 再作成→データ同一（vehicles/records/values/mcp_subjects/active_devices）・旧トークン有効・取り込み ACK・MCP 401・付与維持→旧イメージは 0009 を拒否→web-role-setup・Web contract ok・admin ok・旧データ閲覧→Web だけ削除して Server 継続・ボリューム維持・ログに秘密なし |
| Ubuntu Lab（ubuntuserver-adb、HEAD `975e7f8`、旧 `bf0254d`） | PASS 34/34（exit 0） | 同じ全段階。dump 83,412 B、データ 1/24/99/1/1 を維持。終了後にプロジェクト・ボリューム・worktree の削除を確認 |
