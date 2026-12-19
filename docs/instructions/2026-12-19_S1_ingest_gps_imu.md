# S1 — Server 受信基盤棚卸し・GPS/IMU対応

発行: 2026-12-19 / 対象: [#6](https://github.com/zawa356/RomRaiderServer/issues/6)・[#68](https://github.com/zawa356/RomRaiderServer/issues/68)
前提: PR #75（M0）統合済み。作業開始時に最新 main を取得し、実際の基準SHAを記録する。
実施環境: Claude Code クラウドセッション。ローカルPC、実車、VPS CloudPCコネクタは不要。

## 目的
既存製品版受信基盤を再利用し、ECUに加えてAndroid GPS/IMU観測を受信・保存・診断参照できる状態にする。既存Windows Agent契約と安全ゲートを維持する。並行する #70 認証検証には着手しない。

## 開始時に読むもの
- AGENTS.md、docs/server_mvp_roadmap.md、Issue #74 / #6 / #68 の現在の状態
- product_v1/README.md、CHANGELOG.md、api.py、store.py、migrations/versions、既存テスト
- docs/interfaces/server_agent_wire_v1.md、agent_api_v1.openapi.json、関連設計・実装進捗
- .github/workflows/product-v1-ci.yml、product-v1-java-agent-e2e.yml

## 作業順序
1. #6の各受入条件を既存実装・試験証跡・未完了に分類する。Alembic、端末トークン発行/更新/失効、能力登録、claim/report/reconcile、原子的ACK、並行再送、commit失敗、ACK喪失は既に基盤がある。再実装しない。製品CIを現行基準で実行し、必要なMVP阻害項目だけ修正する。#69に属する柔軟検索、将来の操作発行は別工程と明記する。#6の残りを勝手に完了扱いしない。
2. #68: 現行 Observation の source_kind、DB制約、profile/run/segment/sequence、項目定義・単位の契約を調査する。実GPS/IMUと合成GPS/IMU、既存ECU/合成/agentを誤分類しない最小の後方互換拡張を選ぶ。センサー種別と実測/合成属性の分離も候補とし、既存値の意味を変えない。変更理由を文書化する。
3. GPS: 緯度・経度・速度・高度・進行方位・測位精度。IMU: 3軸加速度・3軸角速度。姿勢は必要な場合のみ。生値・時刻・単位・座標系・欠測と取得順を保持し、異周期の観測を無理に整列・補間しない。既存の能力・profile登録、runとの関連を流用する。
4. 不変 record_id、原子的ACK、重複排除、認証・端末/車両分離、容量・件数上限、profile/sequence/segment不変条件を維持する。緯度経度範囲、有限値、定義/単位不整合、権限外を検証する。GPS/IMU非対応端末は従来通り動作すること。必要なら新Alembic revisionを追加し既存migrationは編集しない。既存PoCのDBとAPIを変更しない。
5. OpenAPI・wire仕様・必要な回帰テストを同期する。実PG16で混在・異周期・後着・欠測・再送/重複・不正値・他端末の合成試験を行う。既存Agentの回帰・原子的ACK試験、Dockerスモークを確認する。新規テストをCIの実行対象に含める。
6. クラウド内でPostgreSQLやDockerが動かなければGitHub Actionsの使い捨て環境を使用する。実PGが動いていない試験をPASSにしない。CIのHEAD、実行URL、結果を記録する。既存の診断参照で保存値を確認する。M2の柔軟検索は #69 に残す。

## 境界と完了条件
- 対象: #6のMVP残件棚卸しと必要最小修正、#68の契約・実装・回帰試験。
- 非対象: #69製品検索、#70 MCP/認証、#71計測設定/配送、Windows Agent・Androidアプリの改修、実車操作、地図UI、横G補正、専用時系列DB、リファクタリングのためのリファクタリング。
- 完了条件: 旧Agentの互換性を保ち、合成ECU/GPS/IMUを正しく登録・受信・保存・診断参照し、失敗時に原本保全・権限分離を維持する。未実施の実車試験は明記。Issue #6/#68の未充足条件があれば残す。
- #6の棚卸し結果をIssueコメントに記録する。コード修正が必要なら #6 用PRを分離し、#68の前提に影響する場合は依存関係と基準SHAを記載する。残存しない条件を無理に実装しない。
- #68の作業は独立ブランチ（例 feat/s1-gps-imu）で実施しDraft PRを作成する。main直接push・無断merge禁止。P0/P1以外を追加する必要がある場合は別Issueに残す。

## 最終報告
対象指示書、基準SHA、PR URL・HEAD、#6受入条件の判定、#68実装内容、API/DB互換性、実PG/CIのURLとPASS/FAIL/NOT RUN、既知制約、P0/P1残件。必要十分な結果で停止し、次スプリントに自動移行しない。
