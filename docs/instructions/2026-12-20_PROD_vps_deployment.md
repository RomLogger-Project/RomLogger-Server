# RomLogger Server — 専用本番VPSの構築・受入（公開前）

作成: 2026-12-20 JST  
対象: RomRaiderServer #70 / #72 / #101（後続） / #91（実位置利用前）  
実行先: オーナーが選定した専用VPSの Claude Remote Control セッション（クラウド実行や従来Labではない）  
目的: S5完成コードを新規の専用VPS上で、公開・実データの投入をせず安全に動かせる状態にする。次にオーナー操作で実Entra/ChatGPT接続を行う。新規機能開発スプリントではない。

## 0. 開始条件・承認境界

- PR #106 は main に統合済み（コード基準 `3442dc2de877d9599b2351b41711c8a1fc9ec574`）。最終レビューP1修正、CI 10 job成功。まず最新mainを取得し、実行したSHAを記録する。本指示書と AGENTS.md、[本番運用の最小準備](../ops/production_readiness.md)、[実認証受入シート](../ops/entra_chatgpt_acceptance_s5.md) を読む。
- VPSは Ubuntu 24.04 LTS / 4 vCPU / RAM約8GiB / 145GiBのディスク（初期空き約143GiB）、Docker Engine/Compose導入済み。Remote Controlのsystemdユーザーサービスは Auto、worktree、最大6セッション。再起動後にSSHユーザーとClaudeプロセスのdockerグループ所属・sudoなしhello-world成功をオーナー確認済み。初期化直後の専用VMで既存アプリはない想定。自身の実行環境で再確認する。
- オーナー承認済み: 専用VPSでの非公開構築、Docker操作、既存ローカル作業領域への設定・試験ファイル作成。Dockerグループがroot相当であることは承知済み。ClaudeのAutoを変更せず、追加の恒久NOPASSWD sudo、rootログイン、認証・sandboxの無効化はしない。OSのroot操作が必要なら、理由と最小コマンドを最後に一括提示。Dockerグループをsudoの代替手段としてホストroot操作に使わない。
- **未承認**: DNS/Cloudflare Tunnelの実公開、Firewall/SSH変更、実Entra登録/secret、実ChatGPT接続、実車・実Android・実データ付与、本番データ移行、課金、共有ストレージ接続、release。公開用の実ホスト名はオーナー指定までダミー。公開に向けた設定案・ローカル試験は可。承認なしに外部公開しない。
- #103（簡易ペアリング）はこの時点で未統合。レビュー済みmainへ入り、production compose/env/db_roles POLICYが更新されるまで有効化しない。#103の差分追従・製品コード改修を本セッションで重複実装しない。Android実機も別担当。
- #91は実位置をMCPに渡す前のゲート。生座標をMCPの既定応答から除外、明示要求のみ許可する方針を推奨（正式決定・実装別）。実GNSS送信はAndroid位置設定と#91受入後。合成しか扱わない。
- 本番DB/バックアップ/認証鍵はリポジトリ・Claudeチャット・PR・CIに出さない。全成果物の実環境情報（ホスト名、IP、公開域名、ユーザー名、秘密、ID、ファイルの絶対パス、座標等）を除去。秘密はオーナーが端末で直接入力、ファイル0600、ログへの値出力・`docker compose config` の表示禁止。不要なSecrets/SSH鍵へのアクセスを避ける。

## 1. 実行方式と構成

- 1つのRemote Controlスレッドを実機作業の責任者とする。6並列は待受枠。独立した文書/公式手順調査、セキュリティレビューのみ並行可。Compose起動/DB/入口/ホスト変更の担当は1つ、ビルド・重量級テストは原則1つ。同じproject/volume/portsを他スレッドから変更しない。Context7、Serena、pr-review-toolkit等が利用可能なら既存の仕様確認/独立レビューに活用。追加製品やプラグインを無断導入しない。
- PostgreSQL16、api-v1、product-mcpの**既存 `compose.production.yaml`**を使用。DB非公開、API/MCPはloopback 18083/18090、owner/app/mcp分離、claimと模擬配送のフラグはfalse固定。
- 入口はnginx + Cloudflare Tunnel（named tunnel、固定の別々のAPI/MCPホスト名。Traefik/Authentik/Caddy/Redis/Kubernetesは追加しない）。製品Composeとは独立。まずローカルで設計/検証。今回Docker運用を優先するためnginx/cloudflaredを各公式コンテナで用意する案を優先する。Linuxホストネットワーク使用時はnginxをloopbackの専用ポートだけでlisten、cloudflaredも同じloopbackに接続。ホストインストールがより簡潔なら一括sudo手順を提示してオーナーに確認する。ルート設定は公開前に固定。DB/Docker socket/TCP/ADB/PoCを公開しない。コンテナ起動のために秘密をイメージへ焼かない。
- 開発用clone/worktreeと固定SHAの配備用clone・運用設定/バックアップフォルダを分ける。配備先には.gitignore済みの.env.productionを0600で作る。実本番のパスは公開文書に記載しない。
- 全Phase共通で既存S5受入・runbookを流用する。製品変更は別Issue/別PRで提案のみ。重大問題は止め、軽微なP2/P3は記録のみ。

## 2. Phase P0: VPS環境の現状確認（読取りのみ）

- OS/CPU/RAM/Swap/空き/ファイルシステム/Docker・Compose版、ユーザーとdockerグループ、Docker daemonの状態、Claudeサービスのactiveと実プロセスグループ、linger、作業リポジトリ、現在のポート/コンテナ/volume、既存環境と競合の有無を確認。環境名・秘密値・実IPは報告しない。
- Swapが未設定なら4GiBを候補にするが、十分なRAMがあるため構築の必須条件にしない。追加sudo手順はPhase P3でまとめる。
- mainの固定SHA、#106統合、#103の状況を確認。行ロック用created_at UPDATE（両実行ロール）と専用DB初期化ownerのSUPERUSERは既存runbook残余リスクとして明示し、公開前にオーナー確認。別の複雑なロール設計を追加しない。

## 3. Phase P1: VPS上の隔離smoke（今回の主成果）

- この作業専用のCompose project（例 rr-vps-smoke）、使い捨てDB/volume/鍵/トークン、合成データのみ、loopbackの競合しないポート。実Entra接続をしない（CIのダミー値または既存の模擬OIDC試験）。秘密・.envはGit管理外。固定SHAの製品専用Composeで起動、migrate check と db_roles check、実サービスのUID/DBロール/envの変数名・loopbackのみ、未認証401/別車両403、command flags off、PoCなしを確認。
- S4/S5 CIの既存synthetic_clientでECU/GNSS/IMU取り込みとACK、ACK喪失時に重複なし、件数/データ一致、既存トークン回転/失効を最低限確認。全テストの再実装や大規模負荷試験は不要。既存CIでカバー済みの項目は区別する。JWT4秒依存の #108 は試験側課題として扱う。
- 暗号化backup→別空DBへの復元→件数/内容/migrate check、再起動後の保持を、使い捨てデータ/使い捨てage鍵で実行。実用バックアップはage暗号化必須・VM外複製が必要。ホストにageが無くsudoが必要ならその工程をBLOCKEDとし、オーナーへ最小インストール手順を提示。他の項目は進める。平文本番backupsや本番down -v は禁止。
- CPU、RAM、ディスクの小規模測定（既存S5-A 16rec/s・約135MB/記録1hとの比較）。実ECU項目増加で容量が変わる。不要な長時間試験、外部アクセスは禁止。
- 自分で作成した使い捨てリソースのみ削除。実本番名/volumeへの削除操作禁止。残した作業ファイルと理由を記録。

## 4. Phase P2: 入口と配備手順の非公開準備

- nginxはloopbackのみ。APIホストは /api/agent/v1/ と /health だけ、MCPホストはOAuthメタデータ/認可/token/register/callback/mcp/healthz等必要なパスを、既存手順に従い転送。nginx log_formatはhttp context、アクセスログpath-only（query/header/bodyを出さない）、エラーログも対象。テスト用のダミーホスト名でnginx -t、Host別routing、未認証401、/register超過429、SSEバッファリング無効/タイムアウトを検証。
- Cloudflare Tunnelは外向き接続のみ。**トンネル作成・実connector起動・DNS変更は今は行わない**。named tunnel、API/MCPの2つのルート、固定HTTPS URL、キャッシュバイパス、対話型Cloudflare Access/ChallengeをAPI/MCPに重ねない案を提示。/registerやペアリングの送信元IP制限は、Cloudflare由来のクライアントIPを信頼できるローカル入口からのみ取得し、外部任意ヘッダーで回避できないことを後で検証。CLI/Composeでtokenをチャット・ログに出さずに渡す手順を用意する。公開時は外部Cloudflare TLSと、ローカルloopbackのHTTPを分離する。
- #106修正版 check_ingress_log.sh は HTTPS・health・全ログ取得・検索成功時のみPASS。ローカルで検査した結果と実入口の検査を区別。実入口は公開承認後に実際のHTTPS経路で、nginxアクセス/エラー・product-mcp・cloudflared等関連ログを確認、マーカー検出/未検証ならBLOCKED。実秘密・実認可コードを試験に使わない。Cloudflare側のログ設定も確認。
- 本番.env.production雛型（値はダミーまたは空欄のみ）と配備手順を準備。既存ops profileと運用スクリプトを使用。実Entra秘密はオーナー入力後に起動する。実公開用Composeを永続起動しない。
- 本番データは合成試験DBから分離する方針。後続の実認証受入は合成のみ。固定ホスト名/Entra redirect URI/実際のOAuth鍵/DBとMCPストアを将来移設時に整合させる。重複稼働によるDB分岐は避ける。

## 5. Phase P3: 運用開始のための最小引継ぎ（ここで停止）

- daily暗号化バックアップ7世代、監視（既存healthcheck/ディスク80%）、再起動後保持、VM外複製の計画を提示。オーナー管理の別ストレージ（自宅TrueNAS候補）への暗号化済み転送は接続/認証/保存先の指定後に設定。DBの保存期限・自動削除は追加しない。オフサイトの復元用age秘密鍵はVM外に置く。
- ルート作業の必要リスト（例 age、監視/バックアップのsystemd登録が必要なら最小手順、SSH鍵・送信元制限、必要ならSwap）をまとめる。DNS/Tunnel token/Entra管理/ChatGPT操作はオーナーの担当。CLIの設定値やsecretをAIへ直接提示させない。
- [実Entra・ChatGPT受入シート](../ops/entra_chatgpt_acceptance_s5.md) U0〜U4、D1〜D6への引継ぎ: 公開ドメイン2つ、Entraの単一テナントapp、ユーザー割当・スコープ、入口公開許可、VM外バックアップ、残余リスク、#103統合状況を一括確認する。正式に許可されるまで実公開しない。実車・実データを投入しない。
- ClaudeのRemote Controlは構築期間中維持。運用開始前にオーナーと停止/必要時起動・権限の見直しを行う（今回設定は無断変更しない）。SSH経路を閉じる操作は別途承認と疎通確認を必須とする。

## 6. 完成条件、報告

- P0 / P1 / P2 / P3 の各作業項目を PASS / FAIL / NOT RUN / BLOCKED で区別。テストの実行SHA、状態、再現コマンド（秘密/私有環境情報を伏せる）、測定値、残リスクを簡潔に記録。ローカル報告はオーナーの管理領域へ、GitHubには匿名化した結果だけを関連Issueまたは文書Draft PRへ（権限があれば、main直push禁止）。認証が無ければ報告のみ。
- **完成 = 非公開で製品Composeが正常起動/受入、入口案とローカル試験、運用開始の手順、必要なオーナー操作が揃った状態**。実入口/実Entra/実ChatGPT/実データは未了のままでよい。不可欠な試験がBLOCKEDなら理由を明記。P0/P1は安全性優先で止める。P2/P3に際限なく作業を追加しない。
- #70/#72は実Entra/ChatGPT等の受入が完了するまで閉じない。#101は#103統合と実機結合が別管理。#91は実GNSS利用前に必須。製品スコープの追加・実車接続・計測配送・ECU書込みは対象外。
