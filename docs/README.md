# RomLogger ドキュメント一覧

このフォルダは RomLogger 製品全体の文書の正本です。車載側の [RomLogger-Windows](https://github.com/RomLogger-Project/RomLogger-Windows) と [RomLogger-Android](https://github.com/RomLogger-Project/RomLogger-Android) からはリンクで参照し、別の製品設計正本は作りません。

- **はじめての方**：[ルート README](../README.md) → [Server MVP 現況と引継ぎ](server_mvp_status.md)
- **現在の状態**：[Server MVP 現況と引継ぎ](server_mvp_status.md)（PASS／FAIL／NOT RUN／BLOCKED、残課題、Issue の Close 候補）。進行管理の正本は [#74](https://github.com/RomLogger-Project/RomLogger-Server/issues/74)
- 文書中の値（ホスト名、UUID、コード、トークン）はすべて例示用です

## 1. 利用・運用

| 文書 | 用途 |
| --- | --- |
| [1台で動かす手順](ops/standalone.md) | **はじめて動かすときの正本**。`compose.yaml` の起動、画面での初期設定、HTTPS と1ドメイン、更新、バックアップと復元 |
| [本番運用の最小準備](ops/production_readiness.md) | **従来の構成の正本**。`compose.production.yaml` の起動、環境変数の許可リスト、DB ロール分離、公開前チェックリスト、暗号化バックアップと復元、ログ、監視 |
| [入口（nginx と Cloudflare Tunnel）](../deploy/ingress/README.md) | ホスト・パス限定の入口、`/register` のレート制限、path-only ログ、実経路ゲートの判定 |
| [計測計画の常設配送](ops/plan_delivery.md) | 本番の日常運用：有効化、端末許可、承認・発行、停止、取消しの境界（#151） |
| [Server runbook](ops/server_runbook.md) | ローカル・使い捨て環境での起動・停止、migration、障害の切り分け、計測計画の承認と模擬配送 |
| [製品MCP運用ガイド](ops/product_mcp.md) | product-mcp の構成、認証と認可の分離、環境変数、利用者の付与、ツール一覧 |
| [Entra／ChatGPT／Claude 接続手順](ops/product_mcp_entra_chatgpt_setup.md) | Entra アプリ登録、client secret の扱い、コネクタ追加、付与、D1〜D6、よくある失敗 |
| [実Entra・ChatGPT 受入シート](ops/entra_chatgpt_acceptance_s5.md) | 上記を実施単位（U0〜U4、D1〜D6）に並べた記録用シート |
| [ペアリング登録 runbook](ops/device_enrollment.md) | 端末の初回登録コードの発行・失効・再登録 |
| [総合受入の手順と受入表](ops/acceptance_s4.md) | 合成データでの総合受入（#72）の実行方法と結果 |

## 2. 開発

| 文書 | 用途 |
| --- | --- |
| [AGENTS.md](../AGENTS.md) | 開発エージェント向けの作業ルール |
| [開発指示書の一覧](instructions/README.md) | スプリントごとの指示書（明示されたものだけを実行） |
| [製品 v1 パッケージ](../product_v1/README.md) | 受信 API・CLI の実装メモ（Phase 1 からの記録を含む） |
| [製品 MCP パッケージ](../product_mcp/README.md) | 製品 MCP の実装メモ |
| [Server MVP ロードマップと運用ルール](server_mvp_roadmap.md) | M0〜M4 の定義、スコープ制御、優先度 |

## 3. インターフェース（IF）

| 文書 | 内容 | 状態 |
| --- | --- | --- |
| [Server–Agent 通信契約 v1](interfaces/server_agent_wire_v1.md) | HTTPS／JSON、UUID、バッチ原子的 ACK、端末認証、再送、操作 | 実装済み（GNSS／IMU は §4.5、gzip は §4.6） |
| [Agent API v1 OpenAPI 3.1](interfaces/agent_api_v1.openapi.json) | 上記の機械可読定義（CI で実装と照合） | 実装済み |
| [端末ペアリング登録 契約 v1](interfaces/device_enrollment_v1.md) | 8桁コードの交換 API | 実装済み（#103） |
| [走行の点検 v1](interfaces/drive_checks_v1.md) | 目安の範囲から外れた値の検出 | Draft PR |
| [製品参照層 v1](interfaces/read_model_v1.md) | 検索・統計の境界 | 実装済み（#88） |
| [計測計画 v1](interfaces/measurement_plan_v1.md) | 下書き・明示承認・模擬配送 | 実装済み（#88・#147。常設配送は #151） |
| [計測変更の結果報告と復旧 v1](interfaces/measurement_plan_recovery_v1.md) | 失敗・応答喪失・圏外・手動終結の報告と応答 | S13-F（追加の API なし） |
| [能力情報 v1](interfaces/capability_snapshot_v1.md) | 計測できる項目の送信内容、更新・失効、端末ごとの選択、合成例 | 実装済み（S11-B） |
| [表示設定の配送 v1](interfaces/display_delivery_v1.md) | 車載表示の変更要求・配送・結果報告、[合成JSON例](interfaces/examples/display_v1/) | 実装済み（S12-C） |
| [記録開始の指示・計画の待機・停止状態 v1](interfaces/recording_start_v1.md) | AI からの記録開始、記録していない間の計画の待機、停止の理由 | Server 実装済み（PR #177、2026-12-24 に本番反映）。端末側は未実装 |
| [車両ごとの権限 v1](interfaces/vehicle_access_v1.md) | 利用者と車両の役割、位置情報・期限・AI、1台のスマホで複数車両を使う場合 | 実装済み（#192） |
| [ロガー定義XMLの登録と配送 v1](interfaces/logger_definition_delivery_v1.md) | 所有者による登録、端末の確認・取得、応答の区別 | 実装済み（#164） |
| [S2〜S4 共有契約](interfaces/server_s2_s4_shared_contracts.md) | 参照層・MCP・計画の関数境界（状態欄 v0.4） | 実装済み |
| [MCP インターフェース（設計）](interfaces/mcp.md) | AI からのツールと生データアクセスの設計目標 | 一部のみ実装。現行ツールは[運用ガイド §6](ops/product_mcp.md) |
| [MCP Query v1 JSON Schema](interfaces/telemetry_query_v1.schema.json) | 行・列・条件検索の定義 | 設計目標。where／anchor は未実装 |
| [Server–Agent IF 概要](interfaces/server_agent.md) | IF-001〜007 の責務 | 設計 |
| [RLC2 統合契約 v2（候補）](interfaces/rlc2_integration_v2.md) | Windows Agent ローカル保存の候補契約 | 候補・既定無効 |

## 4. 要件・設計

設計ベースライン v1.0（2026-10-12）の文書群です。承認済みの原意を保持しており、MVP の実装範囲より広い長期目標を含みます。実装済みかどうかは [現況](server_mvp_status.md) で確認してください。

| 順序 | 文書 | 役割 |
| --- | --- | --- |
| 1 | [RLG-SRS 要件定義](system_requirements.md) | 何を／なぜ／どこまで実現するか（2026-10-12 承認） |
| 2 | [RLG-BD システム基本設計](basic_design.md) | 構成・責務・処理フロー・開発順 |
| 3 | [RLG-ADR 設計判断台帳](design_decisions.md) | 合意済み／委任判断／技術検証待ち |
| 4 | [RLG-LDM 論理データ設計](logical_data_model.md) | 車両・走行・Run・Segment・Task・原本の関連 |
| — | [DD-SRV Server詳細設計](server_detailed_design.md) | レイヤー、原子的受信、タスク／操作、監視・検索 |
| — | [DD-DB PostgreSQL物理設計](database_detailed_design.md) | JSONB 原本と検索用値、キー・制約 |
| — | [DD-MCP MCP・AI解析詳細設計](mcp_detailed_design.md) | OAuth、ツール検索意味論、Plan・監視 DSL |
| — | [DD-OPS 配備・運用詳細設計](operations_detailed_design.md) | 配備・診断・更新の設計目標（現行手順は §1 の運用文書） |
| — | [DD-AGENT Windows車載詳細設計](agent_detailed_design.md) | RRBridge 再利用、spool、Supervisor |
| — | [DD-TEST 契約・実機・受入テスト計画](test_acceptance_plan.md) | 段階受入、合成／実ECU／Live の区分 |
| — | [RLG-SAFETY-VAL 車載安全・検証方針](safety_validation.md) | 段階的な実車安全ゲート |
| — | [RLG-TRACE 要件ID対応](requirements_traceability.md) | FR／NFR／VAL の設計対応 |

## 5. 進捗・ロードマップ

| 文書 | 位置付け |
| --- | --- |
| [Server MVP 現況と引継ぎ](server_mvp_status.md) | **現況の正本**（2026-12-20） |
| [Server MVP ロードマップ](server_mvp_roadmap.md) | M0〜M4 の定義と運用ルール |
| [S2〜S4 台帳](progress/server-s2-s4.md)、[S5 台帳](progress/server-s5.md) | 各スプリントの当時の記録（歴史） |
| [実装進捗・変更履歴](implementation_progress.md) | 2026-10 の Phase 表と変更履歴（歴史。現況は上の現況文書） |

## 6. 証跡・研究・履歴

| 文書 | 内容 |
| --- | --- |
| [専用本番VPS 非公開構築の証跡](handoff/prod_vps_deployment_evidence.md) | 非公開 smoke、バックアップ／復元、入口ローカル試験、オーナー操作リスト（実経路の結果は PR #118） |
| [S5-A Lab 隔離 smoke の証跡](handoff/s5a_lab_smoke_evidence.md) | 合成負荷と容量の目安 |
| [MCP 認証の先行検証](research/2026-12-19_mcp_auth_spike.md) | S3-A の技術検証 |
| [Entra／ChatGPT 公式資料との差異](research/2026-12-20_s5c_entra_chatgpt_official_diff.md) | S5-C の調査（G1〜G14） |
| [データ活用設計メモ](research/2026-12-20_S5D_data_utilization_design.md)、[Issue 案](research/2026-12-20_S5D_issue_drafts.md) | S5-D（#91〜#95 の元） |
| [旧PoC README](legacy/poc_readme.md) | 2026-10 の旧PoC（Caddy、静的 Bearer `/mcp`、匿名 voice-demo、X270）。製品の手順ではない |
| [旧PoC 要件](requirements.md)、[旧PoC 制御規約](control_protocol_poc.md) | 旧PoC の検証資料 |
| [2026-10-14 Codex 日中引継ぎ](handoff/2026-10-14_codex_day_autonomy.md)、[2026-10-13 Codex 夜間引継ぎ](handoff/2026-10-13_codex_overnight.md)、[2026-10-13 チャット移行引継ぎ](handoff/2026-10-13_chat_handoff.md) | 2026-10 の引継ぎ（歴史）。Agent 側の報告：[日中](https://github.com/RomLogger-Project/RomLogger-Windows/blob/main/docs/handoff/codex_daytime_report.md)、[夜間](https://github.com/RomLogger-Project/RomLogger-Windows/blob/main/docs/handoff/codex_overnight_report.md) |

## 7. 設計ベースライン v1.0 の運用規則（2026-10 から継承）

以下は設計ベースライン作成時の規則で、現在も有効です。§7.4 の開発順序は当時の計画で、2026-12 以降は [Server MVP ロードマップ](server_mvp_roadmap.md) が Server 先行の順序を定めています。

### 7.1 仕様間の優先順位と齟齬時の対処

1. 要件定義：RLG-SRSを最優先。**要件自体を設計の都合で変更しない**。
2. 構成・責務：RLG-BD、論理データ：RLG-LDM。
3. 通信形式と保存保証：**RLG-IF-SA-WIRE と対応OpenAPI**。IF-SA概要はその意図の説明。
4. AI／MCP契約：RLG-IF-MCPと詳細設計、Query JSON Schema。
5. 車載の最終安全：RLG-SAFETY-VALとAgent詳細設計。**車載実機で未証明の許可条件は適用しない**。
6. 実装言語、クラス／テーブル物理名、設定閾値などは詳細設計の基準。実装試験により改訂可能だが外部契約・要件の意味を損なわない。

**矛盾発見時は、暗黙に都合のよい仕様を選ばず、どの文書が正本かを判定し、関連文書とテストをまとめて改訂**する。AIが文書の更新を代行する場合も、設計と検証実績を混同しない。

### 7.2 PoCと製品版の関係

- [RomLogger-Windows/docs/10_interfaces.md](https://github.com/RomLogger-Project/RomLogger-Windows/blob/main/docs/10_interfaces.md)は**動作中のPoCの接続規約**。製品向けServer–Agent v1とは別世代で自動互換はない。
- [Server側PoC制御規約](control_protocol_poc.md)と[旧PoC要件](requirements.md)も現行PoCの検証資料。製品SRSには優先しない。
- 既存RRBridge Java Agentは**再利用第一候補**。コード・API・PoCの暫定閾値を盲目的に製品へ取り込まない。
- 製品版コードの実装開始時には**設計契約v1で動く新Server**と、旧PoCが混在しないよう版・接続先・配布物を区別する。
- PoCに存在する車載の停車ガード・無害なコマンド許可リストを、製品設計文書が完成した理由だけで解除しない。

### 7.3 設計完成と未検証の区別

**設計ベースライン v1.0 完成**は、主要な設計判断・IF契約・DB原本・車載保全・MCP検索・運用・試験の仕様がドキュメントで揃ったことを意味する。以下は設計作業の外部にある検証条件として引き続き管理する。

- Java Agentが実ECUサンプルをRomRaider内部から継続取得できるか。
- 独立した走行安全入力と、走行中のプロファイル切替の負荷・安全性。
- ChatGPT通常／Liveで利用できる**実際の**認証・ツール発見・書込み機能。
- Windows spoolの電源断耐性、実測取得周波数／転送遅延・検索性能。
- RomRaider等のライセンス、公開・再配布条件。

これらは[設計判断台帳](design_decisions.md)のTV-01〜10として記録。実装工程での検証まで「未確認」と表記する。

### 7.4 開発順序（設計ベースライン時点）

**設計文書整備 → Server受信・PostgreSQL → RRBridge／車載spool → 実ECU全経路 → MCP参照 → Supervisor・安全なAI計画 → 継続監視・解析履歴 → 条件付き走行中切替の実機検証**。

各段階の受入条件は[DD-TEST](test_acceptance_plan.md)を正本とする。ServerとAgentを独立更新する場合は両者の通信v1契約に従う。

### 7.5 更新履歴

| 日付 | 内容 |
| --- | --- |
| 2026-10-12 | 基本設計・IF・データ・安全・要件追跡の初稿を作成 |
| 2026-10-12 | 委任された技術判断によりServer・DB・Agent・MCP・運用・テスト詳細設計を追加し、設計ベースラインv1.0に整理 |
| 2026-10-13 | MCPで既知サンプルから前後の観測をまとめて取得するanchor検索を追加。is_presentによる未計測行の除外も定義 |
| 2026-12-20 | S6：用途別インデックスに再構成。製品v1の利用・運用・開発の入口を追加し、2026-10の引継ぎ案内を「履歴」へ移動（#119） |
