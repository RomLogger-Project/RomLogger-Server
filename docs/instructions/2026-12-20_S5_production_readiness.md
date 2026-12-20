# Server Sprint 5 — 本番配備準備・実認証・Android結合

作成: 2026-12-20 (JST)
対象: RomRaiderServer / RomLogger_AndroidApp（契約の照合のみ。Android変更は別PR）
目的: S2〜S4のコード完成候補を必要十分な品質で本番に持ち込めるようにし、ユーザーの承認を経て合成データで実Entra/ChatGPT接続を完了する。個人開発として過剰構成を避ける。

## 0. 統合ゲートと安全境界
- Server PR #88（sprint/server-s2-s4、確認時HEAD 84ae5807ab2e6cdbf66a71cca5e518047f0a1750、main acbdbf6508192b2be9ebb7d6b51e5c602c3a49f2、CI全11 job成功）はChatGPT最終レビュー待ち。P0/P1があれば同PRで修正しCI/再レビューを依頼。製品変更は#88のmainマージ後の固定SHAを基準にする。マージはオーナー/ChatGPTに任せ、重複実装・PR作成はしない。
- レビュー待ちでも S5-A の隔離検証、S5-B の運用準備・資料、S5-C の登録手順整理は先行可。#88固定SHAで実施した検証は暫定と記録し、最終mainで要点を再確認。
- 実VPS/本番機の選定、DNS変更、公開ポート/Firewall変更、Entra管理操作、本番データ移行、実車の登録、release/tag はユーザーが別途明示承認するまで実行しない。既存VPS・PoC・Traefik/Authentik・ほかのサービスに変更を加えない。
- 既存Ubuntu Lab (ubuntuserver-adb、4 vCPU/15GiB) を事前検証に使用する。専用Compose project・使い捨てDB/volume・合成データ・loopbackのみ。既存ADBやAndroid検証と共有するためリソースとポート競合に注意。実機操作はAndroid側担当、同じ端末を同時操作しない。
- 実ECU/車両制御・ROM更新・実車への計測変更/配送は範囲外。ROMLOGGER_ENABLE_COMMAND_CLAIM / ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY は本番で無効。合成試験でのみ既存条件を満たして使用可。
- 秘密（DB/token/Entra client secret/OAuth鍵）・生位置履歴・VIN・内部アドレスはリポジトリ/Issue/チャット/CIへ出さない。合成データでの外部認証試験と実データ配備を分離。端末本番トークンとMCP認証は別系統。

## 1. 推奨本番構成（選定はユーザー）
- 専用Ubuntu 24.04 LTS VM/VPS 1台、初期目安 4 vCPU / 8 GiB RAM / SSD 100 GiB程度（余裕に応じて50〜100GiB追加・拡張可能）。実測して不足時に増強する。AIモデルは本VMで動かさない。HA、Kubernetes、Redis、別DBサーバー、Traefik、Authentik は新規導入しない。
- Docker Composeで PostgreSQL 16 / api-v1 / product-mcp (単一プロセス、FastMCP) / TLS入口を稼働。dbは外部公開せず、API/MCPは既存loopbackポート 18083/18090。インターネットには必要な HTTPSのみ。管理SSHは既存管理ネットワーク/VPNまたは送信元制限。Docker socket/TCP、ADB、DB、開発用ポート、匿名PoCを公開しない。
- TLS入口は独立した Caddy または nginx 等。特定製品への依存を持たせない。専用MCPホストに全OAuth/MCPパスを転送。端末APIは別ホストまたは厳密なパス＋認証で分離。公開前に /register のrate limitを必須確認（利用する入口で実効性のある方法を採用）。匿名登録経路の制限は試験環境で再現してから公開。
- データは専用PG volume、バックアップは暗号化しVM外の管理下ストレージへ。初期の運用目安は日次バックアップ・7世代、ディスク残量監視と復元確認。実際のログ生成量から容量見積もり、当面は自動削除を実装しない。長期保管の方針は利用者判断。
- 既存VPSを選ぶ場合は他サービスのRAM/CPU/容量・公開ルート・DB分離を確認し、無断で既存構成を変更しない。Labと本番の共用は避ける。

## 2. 並列タスク（既存Claudeスレッド/サブエージェント活用）
Claudeクラウド統括は担当/基準SHA/PR/試験/ブロッカーを docs/progress/server-s5.md に集約し、S5-A/B/C/D を独立タスクとして展開する。Cloud: B/C/D、Lab Remote Control: A。Context7で公式API確認、Serenaで実装調査、pr-review-toolkitで独立レビュー。共有compose/env/READMEはBが所有し統括が変更を調整。main直接push/merge禁止。新規コードを含む作業は task/server-s5-* → sprint/server-s5-readiness 向けDraft PR。指示書/進捗の単独文書は統括が管理。P2/P3を理由に延期しないが安全性・データ保全・認証の公開ゲートは省略しない。

### S5-A / Lab：本番相当隔離 smoke
- docs/ops/server_runbook.md、acceptance_s4.md、product_mcp.md の手順を固定SHAで再現。既存テストを流用。0007 migration→health→schema check、製品API/MCP image、模擬OAuth/PG16、合成ECU/GNSS/IMU→ACK→最新/期間検索/集計。失効/権限外/未認証拒否。既存fixture使用。
- コピーした使い捨てDBでbackup→別DB restore→件数/内容確認。再起動後にDB/認可/セッションが保持されることを確認。元データへの上書き・down -v の本番適用禁止。自分で作成したリソースだけ削除。
- 実際のCPU/RAM/ディスク使用量、短い合成ログのDBサイズ増分・インデックスを計測。ログ速度や測定項目数を明記して1日/1か月の概算を出す（外挿に過信しない）。公開負荷試験や長時間無目的試験は不要。
- Android S2/S3の最新統合SHA・wire契約照合。Android担当と調整の上、LAN専用HTTPSで実機から送信、ACK/再送/位置送信設定を検証。実測位置は隔離DBから試験終了後削除。実機が未準備なら合成試験のみPASS・実機NOT RUN。

### S5-B / Cloud：本番運用の最小準備
- PR #88の実compose/runbookをベースに、PoC（api/mcp/proxy）を起動しない製品専用の起動手順を確定。新規大規模オーケストレーション不要。必要なら小さな専用例/overlay。
- 本番向け環境変数一覧と秘密の分離を確認。既存 api-v1 / migrate の env_file が MCP署名鍵・Entra secret・旧PoCトークンを不必要に注入しないよう最小限の変数許可リストを検討し、必要なら最小修正。秘密を含む compose config/ログ出力禁止。
- 公開前チェック: HTTPS、未認証401、別車両拒否、OAuth redirect/scope制限、DCR rate limit、実際のバインド、PoC非公開、バックアップ/復元、再起動。既存Caddy等への依存を増やさない。NGなら公開BLOCKED。
- MCP応答サイズは現行1 MiB予算と実HTTP約2.2MBの差を記録。初回は小さいquery、ページング・統計を優先し、ChatGPTで失敗した場合のみ予算連動など最小修正。認証を緩めない。
- PostgreSQLロールは既存管理者用 migration と通常アクセスの分離、MCP専用 read/draft権限を検討。現行スキーマで安全に最小権限を満たす設定・検証を最小限で用意し、必要ない複雑なDB権限体系は増やさない。公開前に残余リスクを記録しオーナー確認。
- バックアップ・ログローテーション・ディスク/稼働監視の簡潔な手順を用意（既存のcron/systemdなどで十分）。DBの保存期限・自動削除はユーザー判断。復旧時の操作で原本を失わないこと。

### S5-C / Cloud：実Entra・ChatGPTの受入準備
- docs/ops/product_mcp_entra_chatgpt_setup.md A〜Dを正本とし、ユーザー操作の必要な情報を整理。単一テナント・アプリ割当・telemetry.read/plan.draft、専用HTTPSホスト、コネクタOAuth。現行コードと公式手順の差異は整理する。
- 本番VPS選択と公開承認後、指定された合成データのみの staging で A→B→C→D を実施。ユーザー本人の管理センター/ChatGPT操作が必要な段階でまとめて依頼。トークン/secretを取得・共有させない。未認可拒否、付与、権限取消、期限更新、再起動継続を確認。D1〜D6 PASSまで #70/#72 OPEN。
- 通常チャットで合成データの現在値・鮮度・過去検索・統計・draft提案を実際に試す。音声/Liveで同等の利用可否を確認するが、クライアント非対応なら制約を記録し、通常チャットMVPを妨げない。新規音声基盤は今回範囲外。
- 実データ付与/Android本番切替は別承認。OAuth失敗時は原因と安全な代替案を提示し、Basic/認証なしで公開しない。

### S5-D / Cloud：データ活用の次期課題（設計・Issueのみ）
- 運転中は最新値＋短期統計＋鮮度、帰宅後は過去run・時系列/統計を主経路に整理。実測と合成・欠測の区別を維持。生座標/個人情報の公開・チャットへの無断送信を避ける。
- Android IMUの生データは端末座標・重力込み。X10取付姿勢（座標軸/補正）を確定できるまで車両横Gとして表示しない。車両基準G算出、GPSとECUの時系列整合、表示プリセット配信は後続Issue/設計のみ。本Sprintで新規分析エンジンやモデル実装は行わない。

## 3. 完了判定と引継ぎ
- PR #88レビュー・統合、S5の固定SHA/CIs、隔離環境のPASS/未実施を分けて記録。
- 公開前 readiness: S5-A/Bの重大リスク解消、運用手順、容量目安、DB復元・認証・入口の制限確認、準備ができたらユーザーに本番候補VMの選定と公開許可を求める。未選定ならここで止めてよい（A〜Dの完了扱いは不可）。
- 実Entra/ChatGPT A〜D合格後に認証MVPを完了判定。実Android/実車/Voice/Live/公開配備を未実施なら明示する。公開・実データ登録・正式releaseはオーナーの個別承認待ち。
- 統括は進捗台帳、最終Draft PR、CI、必要なユーザー設定手順を簡潔にまとめる。P2/P3はIssue化、P0/P1は未解決でリリースしない。
