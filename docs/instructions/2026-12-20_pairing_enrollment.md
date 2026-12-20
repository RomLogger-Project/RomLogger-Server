# 独立タスク：車載端末の初回ペアリング登録（Server）
作成: 2026-12-20 JST  
対象: [Server #101](https://github.com/zawa356/RomRaiderServer/issues/101) / [Android #27](https://github.com/zawa356/RomLogger_AndroidApp/issues/27)

## 目的・開始条件
- X10 (Android 13) 利用者が Server URL と短いペアリングコードだけで登録できるようにする。車両/端末UUIDと長いトークンは内部情報とし、手入力不要。現行デバイスBearer認証・既存管理CLIを再利用する。
- 最新main・AGENTS.md・#101・#27・product_v1/admin.py・credentials.py・api.py・既存wire契約とmigrationを確認し、基準SHAを記録。#88（Server S2–S4 統合）とS5準備が進行中。既存統合PRに機能追加しない。#88のmain統合前は契約設計・独立fixtureまでを先行可。製品実装PRは#88統合後のmainを基準とする。S5のmigration/compose/env変更と衝突する場合は事前調整し、確定したrevisionから分岐する。S5全体の完了は待たなくてよい。
- この指示は独立タスク。Sprint 3のAndroid USB/GNSS受入、Server MVP/S5、実Entra/ChatGPT接続を止めたり取り込んだりしない。既存の手動登録手段を残す。

## 作業分担（Claude Cloud）
### P-A 契約確定（最初に実施）
- 本文の契約案と現行コードを照合し、必要最小限の契約を docs/interfaces/device_enrollment_v1.md にまとめ、テスト例/異常系/バージョンを固定。docsだけの先行Draft PRまたは本タスクbranch上の固定SHAをAndroid #27へ共有。契約確定後にAndroidのMock実装を開始可能。変更時は両担当に通知し、無断で契約を変えない。
- 推奨API: POST /api/agent/v1/enrollment/exchange（既存MCP OAuthのDCR /registerや旧PoCとは別物）。request JSON {"code":"01234567"}、成功は device_id / vehicle_id / vehicle_display_name / device_token のみを返す（例の値は合成）。HTTP 200または201のどちらかを契約で固定。コードは8桁の数字文字列として先頭ゼロを保持、UI上の区切りはクライアントで正規化。失敗の意味（無効/期限切れ/使用済みは同一の安全な応答、429、再取得が必要な場合、通信未確定）を明記。値を例外本文に反映しない。エラー契約は既存形式を優先。
- 既存UUID/デバイストークンを使い、発行・交換だけを追加。サーバーによる車両への紐付けを正とし、クライアント指定の車両ID等で変更不可。発行対象車両は既存CLIで作成/選択。新規車両作成を匿名APIに開放しない。

### P-B Server実装（P-Aの契約確定後）
- ローカル管理CLIで既存車両向けの短いコードを発行・一度だけ表示する（利用者がAndroidで入力）。標準ライブラリsecretsの暗号学的乱数、期限目安5分、単回使用。同じコードの同時交換はDBトランザクションと制約で原子的に1件だけ成功させる。失効/期限切れ/再発行時の手順も明記。
- 最小のPostgreSQL migrationを追加。コードの平文永続化は禁止。低エントロピーのためサーバー専用secretでHMAC等の照合値を保存（通常のDB内の高エントロピーdevice token SHA-256とは区別）。secretを安全に設定し、未設定時はペアリング発行・交換を無効にする。既存API/トークンの動作は維持し、migrationで既存データを消さない。
- 交換時に既存product-v1のデバイス専用トークンとdevice UUIDを発行し、既存vehicleへ紐付ける。トークン平文は成功応答で一度だけ返し、DBにはハッシュのみ。コード消費と端末作成は同一トランザクション。キャッシュ禁止。応答喪失時は勝手に再発行せず、管理CLIで登録済み状態の確認/不要端末の失効・新コード発行が可能な手順を提供する。既存のcredentials rotate/revokeを活用し、既存稼働端末を勝手に失効しない。
- 短いコードは総当たりに弱いため、匿名交換の試行制限（全体と送信元の双方、期限内の十分低い試行上限）を実効性のある形で必須とする。既存DB/入口の仕組みで実現し、Redis等は追加しない。信頼できるproxy設定以外の転送ヘッダーを信じない。利用者の誤入力とサービス妨害のバランスを考慮。複数worker/再起動で制限が無効化されないことを説明。入口依存の制限がある場合は未設定の公開禁止/設定例/確認方法を明記し、既定で無効にする等fail closedにする。MCPの/register rate limitと混同しない。
- HTTPSを必須とし、実トークン・コード・secretをアクセスログ、レスポンスのエラー、Issue、CIに出さない（発行CLIのユーザー向け一度限りの表示を除く）。仕様書に実環境URLは載せない。通常テレメトリ認証・Entra/MCP認証・読み取り専用安全境界は変更しない。

### P-C 独立レビュー・実Server試験
- 既存pytest/PostgreSQL16/Compose隔離環境で、migrationから登録→既存認証API→合成データ送信/ACKを確認。未入力形式・不正/期限切れ/使用済み・同時交換・試行制限・別車両指定拒否・DB失敗時ロールバック・秘密未設定時無効・既存トークン互換・失効を重点確認。既存製品テスト/CIの安全検査を緩めない。
- Cloudのサブエージェントやpr-review-toolkitに認証・競合・migrationの独立レビューを委任可。Context7は実際のライブラリAPI確認、Serenaは既存資産探索、code-simplifierは不要な複雑化の抑制に限定。
- Android側のP-D/P-Eは別担当。契約確定後はP-BとP-D並列、P-C合格＋Android試験APK後にP-E。Labの既存構成と担当者を調整してLAN専用HTTPS・合成データで結合。実機試験不可時はNOT RUNを明記し、根拠なしに全経路PASSとしない。

## 非対象・安全境界
新しい認証基盤、EntraログインのAndroid導入、管理Web UI、QRコード、Traefik/Authentik/Redis等の追加、無断の新機能・本番公開は不要。実車/X10/ECU/車両制御・書込みには触れない。本番DB/実車/ユーザーの秘密を使わない。既存PoCやS5の環境を変更しない。Labでは専用Compose project/volumeとテスト資格情報のみを使い、作成したリソースだけを削除。実環境・DNS・公開Firewall設定は別承認まで行わない。

## 終了条件・成果物
- task/server-device-enrollment（既存作業があれば再利用）からmain向けDraft PR。AGENTS.md・指示書パス/取得SHA・#101 (Refs表記、未完了の自動closeなし)・関連Android #27・契約版・migration・試験PASS/FAIL/NOT RUN・公開前ゲートを記載。
- P0/P1を解消しCIと最小runbook（発行/失効/失敗時の再登録/HTTPS/試行制限）を提示。P2/P3は後続Issue。main直接push/merge禁止、最終判断はChatGPT/ユーザー。ユーザーの都度指示を待たず安全範囲内を進め、外部公開や実機物理操作など不可避の判断だけまとめて報告する。
