# Server MVP 現況と引継ぎ（S6 区切り）

| 項目 | 内容 |
| --- | --- |
| 作成 | 2026-12-20、Sprint 6（[指示書](instructions/2026-12-20_S6_documentation_refresh.md)、#119） |
| 基準 | main `eeae034`（#114・#115・#117 統合後）。本書の作成ブランチは `sprint/server-s6-documentation`（#120） |
| 位置付け | Server MVP の**現況の正本**。進行管理の正本は引き続き [#74](https://github.com/RomLogger-Project/RomLogger-Server/issues/74) と各 Issue／PR。過去の台帳（[実装進捗](implementation_progress.md)、[S2〜S4 台帳](progress/server-s2-s4.md)、[S5 台帳](progress/server-s5.md)）は当時の記録として残し、書き換えない |
| 状態の語 | **PASS**：対象 SHA で実行して成功。**FAIL**：実行して失敗。**NOT RUN**：未実行。**BLOCKED**：外部要因（人の操作・承認待ち）で実行できない。**PASS（オーナー確認）**：オーナーが実環境で確認して PASS と判定。リポジトリ内の証跡文書への転記は未了。**確認待ち**：未確認で、確認予定 |

## 1. 一行まとめ

Server MVP のコードは完成候補で、合成データによる自動受入は PASS しています。専用本番VPSでは合成データ限定で HTTPS 入口の公開試験まで PASS しました。ChatGPT／Claude の実接続は D1・D4・D5・D6 と Claude での合成データ取得をオーナーが PASS と確認しました（§4。D2 は省略、D3 は自動試験で代替し、どちらも PASS に数えない）。オーナー判断によりサーバー側の構築・受入は完了扱いで、残るのは証跡の転記（PR #118）と Issue の棚卸しです。#70／#72／#74 の Close はその後に判断します。実車・Android 実機・実データは対象外で、未実施です。

## 2. 区別の早見表

| 区別 | 現況 |
| --- | --- |
| 製品 v1 と旧PoC | 製品は `product_v1/`、`product_mcp/`、`compose.production.yaml`、`deploy/ingress/`。旧PoC は `app/`、`compose.poc.yaml`、`compose.voice-demo.yaml`、`Caddyfile` で、[旧PoC README](legacy/poc_readme.md) に分離済み。旧PoC は削除も有効化もしていない |
| 本番、Lab、CI | 本番：オーナー選定の専用VPS（[非公開構築の証跡](handoff/prod_vps_deployment_evidence.md)、実経路は #118）。Lab：S5-A の隔離 smoke（[証跡](handoff/s5a_lab_smoke_evidence.md)）。CI：GitHub Actions の使い捨て PostgreSQL と Compose |
| 合成と実測 | 受入はすべて合成データ。実車 ECU・Android 実機センサー・実 GNSS の受入はない。本番DBにも合成データだけを入れている（#118 で非合成観測 0 件を確認） |
| 実装と設計目標 | 承認済みの要件（[RLG-SRS](system_requirements.md)）と設計ベースライン v1.0 は長期目標。MVP の実装範囲は §3 のとおり。where／anchor 検索、監視 DSL、安全 Supervisor、走行中切替は未実装 |

## 3. 機能ごとの現況

| 機能 | 実装 | 証跡（PR） | 自動受入（合成） | 本番VPS | 実車・実機 |
| --- | --- | --- | --- | --- | --- |
| 受信 API（端末 Bearer、原子的 ACK、重複排除、再送、run／segment／sequence） | 済 | #5〜#17、#24 | PASS | PASS（合成24件、再送は全件 duplicate） | NOT RUN |
| GNSS／IMU 任意観測（`sensor_kind` と `source_kind` の分離） | 済 | #78（`0461fa9`） | PASS | PASS（合成） | NOT RUN。IMU は端末座標系・未校正（#92） |
| 参照層（一覧、最新、時系列、短期統計、ページング、上限） | 済 | #88（`40058fd`） | PASS | ChatGPT 経由の取得は §4（D1、オーナー確認） | NOT RUN |
| 計測計画（MCP で下書き、CLI で承認、模擬端末へ配送） | 済 | #88 | PASS（模擬端末のみ） | 配送は有効（2026-12-22、#151）。許可端末は0台 | 実端末・実車での適用は未確認 |
| 計測変更の直接配送（MCP・Web から都度承認なし、技術検証あり） | 済（#154） | #155（`035fa7a`） | PASS（模擬端末のみ） | 反映済み（2026-12-22、`035fa7a`）。Claude の依頼から合成端末の適用・観測まで PASS。許可端末は0台 | 実端末・実車・音声アプリは未確認 |
| 車載表示の変更（MCP・Web、計測成功への連動） | 済（S12-C、#94） | #157（`1f9fb5e`）、契約 1.1 は #166（`c0a7a4d`）、1.2（内蔵の `monitor`）は #175 | PASS（模擬端末、Android 受信実装との合成結合） | #157 は反映済み（2026-12-23、`1211945`）。契約 1.1（#166）は反映済み（2026-12-23、`37c44d1`） | 実端末・実車・音声アプリは未確認 |
| ロガー定義XMLの登録と端末への配布（Web・管理CLI、端末API） | 済（migration 0012） | #164（`1211945`） | PASS（合成XML。Web→管理API→DB→端末APIの全バイト一致） | 反映済み（2026-12-23、`1211945`、DB 0012） | Android 実機・実物のXMLは NOT RUN |
| 計測データの gzip 受信（任意。非圧縮も継続） | 済（wire v1 §4.6、migration なし） | #170（`0b11551`）、通知の停止は #172（`38b9dcc`） | PASS（合成。リポジトリの nginx 設定経由も確認） | 反映済み（2026-12-23、`38b9dcc`）。Cloudflare 経由で圧縮本文と応答ヘッダーの通過を確認。圧縮バッチの保存も Android rc.4 で確認（[結果](../deploy/ingress/README.md)） | 端末側（Android #62、RomRaider_agent #122）は使い捨て Server との結合で PASS（各担当の報告、合成）。Android rc.4 は本番・実車でも PASS（2026-12-23、件数一致）。Windows の本番での結合は NOT RUN |
| 認証付き MCP（Entra OAuth プロキシ、reader／planner、車両スコープ） | 済 | #80、#88、#115、#117 | PASS（模擬 OIDC） | §4 参照 | — |
| 端末ペアリング登録（8桁・単回・短期コード） | 済 | #103（`a1733b2`） | PASS | VPS 上の使い捨て環境で入口経由の交換 PASS（`a1733b2`）。本番スタックは秘密未設定＝無効 | Android 実機結合は NOT RUN（#101） |
| 本番 Compose、DB ロール分離、暗号化バックアップ、監視スクリプト | 済 | #106（`3442dc2`） | CI PASS | 起動・`db_roles check`・`migrate check` PASS。日次バックアップ・監視タイマーの稼働は未確認 | — |
| 入口（nginx、Cloudflare named tunnel、/register 429、path-only ログ） | 済 | #114（`eeae034`） | ローカル試験 PASS | 実経路ゲート1〜4、偽装ヘッダー、HTTP→HTTPS 308 が PASS（#118、未マージ） | — |

## 4. 本番の実経路と AI 接続（#118 との照合）

S6 最終化時点（2026-12-20）の #118 の HEAD は `b5f1255` で、未マージです。2026-12-20 のオーナー判断（個人利用のため本番受入を簡素化：D1・D6 は ChatGPT で PASS、D2 は省略、D3 は自動試験で代替）と、その後の確認結果（D5・Claude での合成データ取得が PASS）を反映しています。

| 項目 | 状態 | 根拠 |
| --- | --- | --- |
| 本番スタック起動、DB ロール・migration 検査 | PASS | #118 |
| HTTPS 入口の公開ゲート（実経路ゲート1〜4、`check_ingress_log.sh` exit 0、偽装 `CF-Connecting-IP` は 403、/register は 429、HTTP→HTTPS は 308） | PASS | #118 |
| 外部確認 P1〜P5、合成車両A・B の準備（非合成 0 件） | PASS | #118 |
| D1：ChatGPT で Entra 認証、reader の付与、付与した合成車両の ECU／GNSS／IMU 取得、他車両は `not_found` | PASS（オーナー確認） | 2026-12-20 オーナーが ChatGPT で PASS と判定。#118 の文書は NOT RUN のままで、証跡の転記待ち |
| D6：reader（planner なし）による `submit_plan_draft` の拒否 | PASS（オーナー確認） | 同上 |
| D5：product-mcp 再起動後に再サインインなしで取得 | PASS（オーナー確認） | 2026-12-20 18:05 JST に product-mcp のみ再起動後、ChatGPT の同じチャットで `list_vehicles` が再サインインなしで成功 |
| D4：トークン更新（1時間以上後に再認可なしで継続） | PASS（オーナー確認） | 2026-12-20 19:03 JST 以降、ChatGPT の同じチャットで再サインインなしに `list_vehicles` が正常応答。サーバーログでのトークン更新の確認と証跡は PR #118 側で更新中 |
| Claude での合成データ取得 | PASS（オーナー確認） | Claude コネクタで付与車両1台のみが見え、`include_synthetic=true` で ECU／GNSS／IMU の値（単位・取得時刻・stale・synthetic=true 付き）が返り、合成除外では空 |
| D2：割り当てのない別アカウント | 省略（PASS 扱いにしない） | オーナー判断（個人利用のため） |
| D3：`disable` 後の即時拒否 | 本番 NOT RUN（PASS 扱いにしない） | オーナー判断により、自動試験（PostgreSQL、`tests/product_mcp/test_authz_pg.py`、`tests/acceptance/test_acceptance_s4_mcp.py`）で無効化を確認済みとして代替 |
| ChatGPT Live（音声） | NOT RUN | MVP の阻害要因ではない（D7） |

**結論**：予定した本番確認（D1・D4・D5・D6、Claude での合成データ取得）はすべてオーナー確認で PASS。オーナー判断によりサーバー側の構築・受入は完了とし、Android との本番結合の準備に移ります。省略した D2 と本番で実施していない D3 は PASS として数えません。残作業は、#118（または後続の証跡 PR）への結果の転記と、#70／#72 の更新です。

## 5. マイルストーンと PR の対応

| 段階 | Issue | 主な PR | 現況 |
| --- | --- | --- | --- |
| M0 | #74 | #75（`46fbad5`） | 完了 |
| M1 | #6、#68 | #78（`0461fa9`）。#6 は棚卸しのみ | #68 は完了（Close 済み）。#6 は P2 残件があり OPEN |
| M2 | #69、#70 | #80（`26e3bf2`）、#88（`40058fd`）、#115（`3d501d1`）、#117（`2c195c4`） | #69 は合成受入 PASS。#70 は実接続の証跡待ち |
| M3 | #71 | #88 | 合成受入 PASS（模擬端末のみ） |
| M4 | #72 | #88、#106（`3442dc2`）、#114（`eeae034`）、#118（未マージ） | 合成受入 PASS。本番の実接続受入は §4 の保留あり |
| 関連 | #101 | #103（`a1733b2`） | Server 側は実装済み。Android 実機結合まで OPEN |

## 6. 残課題

### 6.1 Server MVP の残り（#70／#72 を閉じる前）

- D1・D4・D5・D6・Claude 取得の結果を証跡として記録する（#118 またはその後続）。
- 本番での日次暗号化バックアップと監視タイマーの稼働確認、VM 外への複製（[production_readiness §7・§9](ops/production_readiness.md)、[VPS 証跡 §5 の O-3〜O-5](handoff/prod_vps_deployment_evidence.md)）。証跡がないため未確認。
- 残余リスクのオーナー確認（[production_readiness §4.1](ops/production_readiness.md) の DB ロール2点、応答サイズ）。

### 6.2 実データ・実機を投入する前の条件

| 条件 | Issue | 内容 |
| --- | --- | --- |
| 実 GNSS を MCP で扱う方針 | #91 | 自動選択で生座標が返る。実位置データを付与する前に決定・実装 |
| 未来時刻の観測の扱い | #109（P2） | 短期統計の window に未来時刻が残る。運転中の音声利用より前に対処 |
| ペアリングの本番有効化と入口対策 | #111（P2）、#101 | runbook 追従、発行の直列化、公開前の入口対策。Android 実機結合（LAN／HTTPS） |
| Android の wire 差分 | [Android #36](https://github.com/RomLogger-Project/RomLogger-Android/issues/36)（P2） | 恒久 409 の無限再試行、claim 停止スイッチ |
| 実データ移行の判断 | — | 認証・保全の受入後にオーナーが別途承認（VPS 証跡 O-16） |
| Live／音声での利用 | — | 未検証。運転中の画面操作を要求しない設計方針は維持 |

### 6.3 任意の後続改善

| Issue | 内容 | 適用条件 |
| --- | --- | --- |
| #92 | IMU 取付キャリブレーションと車両基準 G | 横 G などを解析に使う前 |
| #93 | センサー間の時刻整合（as-of 結合、ずれ推定） | 複数センサーの同時刻解析を行う前 |
| #94 | 表示プリセットの配信契約 | Android ダッシュボード（#76）着手時 |
| #95 | 帰宅後解析の補助（区間、時間ビン集計、分位点） | 実データ蓄積後 |
| #108（P3） | `test_oauth_flow` がトークン寿命4秒に依存 | 遅い環境で CI を回すとき |
| #6 の P2 残件 | `/health` が DB 到達を見ない、アプリ内 429・メトリクス未実装など（[受入表 §4](ops/acceptance_s4.md)） | 運用監視を強化するとき |
| 文書と設定例の差（P2、非ブロッカー） | `.env.production.example` に `MCP_ALLOWED_REDIRECTS` の行がない（Claude を使う場合は設定が必要。[接続手順 F](ops/product_mcp_entra_chatgpt_setup.md)） | [#122](https://github.com/RomLogger-Project/RomLogger-Server/issues/122) に切り出し済み。S6 では機械可読な設定を変更しない |

## 7. Issue の更新・Close 候補（オーナー判断用）

正式な MVP 受入完了（§4 の保留解消）を確認してから判断してください。一括で Close しないでください。

| Issue | 提案 | 条件 |
| --- | --- | --- |
| #69 | Close 候補 | #118・#120 の最終受入と統合後の棚卸しで判断。合成受入 PASS 済み、本番の reader 取得はオーナー確認済み。where／anchor は #9 の範囲 |
| #71 | Close 候補 | #118・#120 の最終受入と統合後の棚卸しで判断。合成受入 PASS（模擬端末）。実車への配送は MVP 外（#10） |
| #70 | #118 の証跡更新後に Close 候補 | D1・D4・D5・D6・Claude 取得はオーナー確認済み、D2 省略と D3 の自動試験代替はオーナー判断済み |
| #72 | #70 の後に Close 候補 | 本番の実接続受入の記録、バックアップ・監視の稼働確認の扱いを決めること |
| #74 | M1〜M4 のチェック更新後に Close 候補 | #6 を M1 の残件として切り出すか判断すること |
| #6 | OPEN 維持、または P2 残件を新 Issue に移して Close | 残件（受入表 §4 の P2）を失わないこと |
| #101 | OPEN 維持 | Android 実機結合と本番有効化が未了 |
| #148 | Close（2026-12-23 オーナー判断、PR #176 の統合後） | 受信・検証機・本番・実車（Android rc.4）の確認が完了。端末側の Issue（Android #62、RomRaider_agent #122）は各リポジトリで管理 |
| #119 | 本 PR（#120）のマージで Close | — |
| #7、#8、#9、#10、#73、#76 | OPEN 維持 | MVP 外の後続 |
| #91、#92〜#95、#108、#109、#111 | OPEN 維持 | §6.2、§6.3 の適用条件を参照 |

## 8. 再開するときの入口

1. 最新 main と [AGENTS.md](../AGENTS.md)、[指示書一覧](instructions/README.md) を確認し、指定された指示書だけを実行する。
2. 本書 §4 の保留状況を #118 と照合する。
3. 運用作業は [ドキュメント一覧](README.md) の「利用・運用」の表から入る。
4. 新しい作業は最新 main から branch を切る。過去の sprint branch を起点にしない。

## 9. GitHub Wiki の入口案（未反映）

リポジトリでは Wiki が有効になっていますが、本スプリントでは Wiki を直接編集していません。Wiki を使う場合も、正本はリポジトリ内の Markdown とし、全文の複製はしない方針です。Home ページに置く案は次のとおりです（リンク先は main の該当ファイル）。

```markdown
# RomLogger Server

このWikiは入口だけです。正本はリポジトリ内の文書です。

- はじめに: README.md
- ドキュメント一覧（利用・運用／開発／IF／設計／履歴）: docs/README.md
- 現況と残課題: docs/server_mvp_status.md
- 本番運用: docs/ops/production_readiness.md と deploy/ingress/README.md
- AI 接続（Entra／ChatGPT／Claude）: docs/ops/product_mcp_entra_chatgpt_setup.md
- 端末登録: docs/ops/device_enrollment.md
- 関連: RomLogger_AndroidApp、RomRaider_agent
```
