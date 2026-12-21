# Web Console W6 — ローカル認証標準化と汎用 OIDC SSO（2026-12-21）

## 0. 開始条件・目的

オーナー承認済みの開発スプリント。対象 [Issue #140](https://github.com/zawa356/RomRaiderServer/issues/140)、既存成果 [PR #131](https://github.com/zawa356/RomRaiderServer/pull/131)、本番準備 [#139](https://github.com/zawa356/RomRaiderServer/issues/139)。旧指示 [W1〜W4](2026-12-21_WEB_W1-W4_parallel.md) の Cloudflare Access 必須・アプリログインなしという認証方針だけを本書で置き換える。W1〜W4 の解析・管理機能や Server 本体を再実装しない。

目標は、**外部 IdP・Cloudflare Access なしで安全に使える Web Console が既定となり、必要な利用者だけが汎用 OIDC SSO を追加して、ローカルとの併用または SSO 専用に切り替えられる完成候補**。ここでいうローカル認証（オーナーが便宜上 Basic と呼んでいたもの）は、ブラウザの HTTP Basic challenge ではなく、Web の通常のユーザー名・パスワード入力フォームとセッションである。

作業開始時に最新 main（指示書作成時の参考 SHA b2c46fc7f0fce3cb2a286a531617123c95b991cb）、AGENTS.md、docs/instructions/README.md、#140/#139 の現況、webconsole/docs/architecture.md、admin-boundary.md、db-read-contract.md、ops/operations.md、ops/cloudflare-access.md、管理 API・認証・権限実装を確認し、実際の基準 SHA を記録する。指示書ブランチから本書と索引の変更を統合ブランチへ取り込む。

現状 #139 の報告では、本番 DB は 0009、既存 API/MCP は正常、Web 閲覧のみ loopback 18091、管理 API と外部公開は未設定。**本番はそのまま稼働させ、今回の開発・Lab からアクセスしない。** 新認証方式の本番展開は別承認・別作業。方針上の不明点は安全で可逆な選択をし、台帳に記録して進める。ユーザー不在時も可能な作業を継続。資格情報や外部 IdP の実設定が必要なことだけ BLOCKED/NOT RUN とする。

## 1. 設計原則・共通契約（W6-0、最初に短時間で確定）

- アプリ本体と公開経路を分離。Cloudflare Tunnel、既存 nginx、Caddy 等は選択可能な HTTPS 入口であり、アプリは特定 CDN や IdP 専用のヘッダーを必須としない。追加 IdP サーバー、Redis、メッセージキュー、外部認証用 Docker コンテナを既定構成に追加しない。
- 既存 FastAPI/Python、Vue 3/Vuetify、機能別モジュール/ルート構成を継続。高品質なログイン UI は既存部品で簡素に実装する。認証/セッション/認可を既存 feature から分離し、ローカルと OIDC の両方式で共通の principal と権限を使う。新しい汎用 IAM/RBAC 製品を作らない。
- データ閲覧の romlogger_web は引き続き列単位 SELECT のみ。管理処理は既存 admin-api（専用 DB role、内部ネットワーク、監査）経由。認証アカウント・セッション・OIDC 設定の永続化は Web 専用の小さな永続ストア（例 SQLite・専用 volume）を第一候補にする。製品 DB への読み書き権限拡大、不要な schema 0010/API/MCP 再配備を避ける。代案を採る場合は理由・安全な更新方法を記録。必要な migration は新規追加のみ、既存 migration 編集禁止。
- 権限は最小限（owner と閲覧者等、要件に必要な範囲）。既存 MCP reader/planner/grants の認可とは分離する。認証成功を owner へ自動昇格させない。owner 初期生成経路を Web の一般アクセスに公開しない。
- 統括は初期に短い共通契約（例 docs/interfaces/web_auth_v1.md）を作る。principal（内部の安定した ID、役割、認証方式、必要な監査用識別子）、auth/session API、Cookie/CSRF、state 遷移、OIDC 設定/保存、Web→admin-api の認証境界、エラー応答、auth store の所有者、設定値及び秘密の保存先を宣言する。テスト用モックはテストでのみ利用。共通ファイルの編集担当を明示し、重複実装を防ぐ。

## 2. W6-A — ローカル認証・セッション（標準・必須）

- 通常のログインフォーム（UI は W6-D が担当）。バックエンドに login/logout/current-user 等の最小 API、サーバー側セッション、ユーザー名・パスワード認証を実装。既存ライブラリの Argon2id 等（適切なソルト・作業係数）を用い、平文・可逆暗号でパスワードを保持しない。パスワード／設定の変更やログアウト時には該当セッションを失効させる。セッション ID は予測困難、認証時に再生成、明示期限と失効、セッション保存・再起動時の挙動を文書化。Cookie は本番 Secure/HttpOnly/SameSite、TLS 前提。HTTP 例外は隔離 loopback のテストのみ。
- 初回起動後は安全な owner 作成 CLI/one-shot（入力は非表示、または権限制御済みファイル）を用意する。空のユーザーDBでは通常データにアクセスできない。固定初期パスワード、平文のデフォルト資格情報、公開 setup endpoint、認証バイパスは作らない。既存認証ストアを再初期化しない。
- ログイン試行制限（ユーザー/クライアントに対して現実的な範囲、再起動や多数試行の考慮、ロックアウトからの安全な復旧）、一律の失敗メッセージ。認証情報・セッションIDを URL、アクセスログ、監査ログ、ブラウザ localStorage へ入れない。
- パスワード変更と管理者復旧、利用者がログイン状態/権限を確認できる最小の機構。ユーザー登録の公開機能・セルフサービスメールリセット・大量ユーザー管理は非対象。
- 未認証の全データ API（CSV/地図/ステータスの詳細を含む）・管理 API を拒否。ログインページとその静的資産、必要な auth callback、必要であれば機密を含まない liveness だけを厳密に allowlist。フロントの route guard だけで認可しない。GET で状態変更しない、同一 origin と CSRF token/custom header 等を適切に使う。既存 CSP/cache no-store/CORS と監査の安全方針を維持。

## 3. W6-B — 汎用 OIDC SSO と認証モード

- 実績ある OSS クライアントライブラリを選び、Context7/公式仕様で利用条件と現行 API を確認。認可コードフロー＋PKCE、state/nonce（短寿命、1回限り、開始セッションへ紐付け）、Discovery/JWKS/issuer/audience/署名/時刻検査をライブラリで実施。redirect URI は明示設定、open redirect や user supplied discovery URL の濫用を防止。TLS を検証し、失敗時拒否。ユーザーのメールアドレス一致だけを理由にローカルアカウントへ自動リンクしない。許可対象は明示的設定、OIDC では (issuer, sub) を識別子とする。初回 SSO owner を安全に登録する CLI/管理者の明示承認経路を設計（自己申告・自動昇格禁止）。
- 既定 local（ローカル ID/password のみ）、hybrid（両方式）、sso_only（OIDC SSO のみ）の 3 モード。名称は統括が確定してよい。local では SSO 設定不要、hybrid ではログイン方法を選択、sso_only ではログイン画面にもローカル入力を出さずサーバー側で local 認証も拒否。モード切替時に旧方式のセッションを失効させること。設定不足/IdP障害で無断で local に戻さない。
- owner 用の最小の Web Access 設定（認証モード、OIDC issuer/client ID/redirect URI/許可主体等、検証・保存）。secrets はサーバー側権限管理下で保存（環境ファイルや専用 secret ファイル等、既存方式を優先）、UI は設定済みかのみ表示し再表示しない。設定保存や listener の変更を伴う操作は認可・CSRF・監査対象。設定方法が env/CLI の方が安全・簡潔な秘密値はその方式を案内し、Web での複雑な秘密管理を自作しない。SSO の成功を確認したうえで強制できるようにする。
- IdP 障害・client secret 期限切れ等でも、サーバー管理者がローカルの CLI でモードを復旧できる。明示的な復旧操作のみ。裏口 URL、強制中の Basic fallback、認証エラー時の自動開放は不可。
- Entra で利用できる設計としつつ、製品コードを Entra 固定にしない。OIDC mock fixture/隔離 IdP で主要パスを検証。実 Entra は今回 NOT RUN（後続オーナー立会い）。外部 IdP の追加登録例では Web 用アプリと MCP 用アプリを区別する。同一 tenant は可、既存 MCP secret/role の再利用は不要。MCP の OAuth/DCR、audience/redirect、token、grant schema、既存 connector は変更しない。

## 4. W6-C — Web→管理 API 認可の移行・境界維持

- 既存 admin-api の Cloudflare Access JWT 直接依存と web の転送経路を確認。ローカル/SSO の共通 principal から、管理 API が信頼可能な証明と既存内部クライアント認証で owner を検査する方式へ変更する。単なる owner/email/role ヘッダー・ブラウザの任意 JWT・内部トークンだけで管理操作を許可しない。
- 実装例：Web が検証済みの principal について専用鍵で署名した短寿命・audience/issuer・時刻/用途を限定した内部 assertion と既存内部トークンを発行、admin-api は固定鍵/アルゴリズム/claim/役割を検証し fail closed。既存ライブラリを利用し、鍵は MCP/Entra/session 用と分離。外部から渡された内部認証ヘッダーは破棄し、Web が生成した値だけを内部へ送る。署名/権限を持つ Web 自体を信頼境界とするなら理由と脅威モデルを明記。別案も可だが直接到達・偽装・役割昇格の拒否が成立すること。停止または未設定時は管理機能だけ unavailable/disabled とし閲覧の認証を弱めない。
- 管理 API の既存車両、端末、ペアリング、計測計画の契約・owner 権限・承認ゲート・監査を維持。実配送禁止、既存CLI/MCPの認可を変更しない。既存 DB read role は秘密列/DML を読めず、admin role の範囲も必要最小限。Web に製品 DB write credentials、Docker socket、owner DB URL を与えない。監査の actor は正規化済み ID 由来の匿名識別子、秘密値・メール・個人情報は出さない。
- Cloudflare Access は必要なら利用者が外側に追加できるがアプリ本体の必須認証としない。現行の未公開 Access 専用構成を互換モードとして残す合理性があるかを判断し、残す場合でも明示 opt-in の正規認証として検証、無設定時の認証なし経路は残さない。不要なら古い設定例を更新し、#139 との移行手順を示す。

## 5. W6-D — フロント・設定 UX（A/B/C と並列）

- 既存 Vue/Vuetify・色/テーマ/モジュールを使い、ログイン画面（ユーザー名・パスワード、エラー、SSOボタン、ログアウト）、初期設定案内、認証状態/role に応じた既存 nav、失効時の再ログインを整備。ブラウザにパスワード・OIDC token・秘密を永続保存しない。
- local: 通常ログイン、hybrid: local＋SSO、sso_only: SSOだけ。本人が設定変更でどの認証方式になるか明確に分かる。SSO未設定時に成功を装うボタンを出さない。画面の非表示に加えてサーバー側で権限を強制。owner のみ Web Access 設定/モード変更を行える。
- 認証設定は Web Access と MCP の役割・設定対象を混同しない構成（現在の情報/設定featureを活用）。MCP既存の設定・grantを変更する機能を新設せず、必要なら説明/既存手順へのリンク。共通の IdP 用語を使用するが Web と MCP の app registration を別物として扱う。UI のログイン体験は PC・スマホで確認。ダッシュボード/解析/走行/CSV/車両/端末/計測計画の既存操作を維持。

## 6. 並列実行と統合

Claude project のスレッド展開・subagent・git worktreeを積極活用。最大4〜6並列を目安に、自動レビュー用枠と他のLab作業を考慮。W6-0 の短い契約確定後、以下を分担する。契約変更は統括へ連絡し、共有ファイル/Compose/CI/migration 競合を防ぐ。各タスクを1回だけ割り当て、同じIssue実装の重複PRを作らない。

| タスク | 主な責任・ファイル境界 | 依存 |
| --- | --- | --- |
| W6-0 統括 | 基準SHA、設定/Principal/HTTP契約、auth middleware統合、CI/Compose、台帳 | 最初 |
| W6-A | local credential、session、owner CLI・永続化・試験 | 共通契約 |
| W6-B | 汎用 OIDC、mode・設定/復旧・mock IdP | Aのprincipal/session契約、実装は並列可能 |
| W6-C | admin-api内部認証・認可、監査/権限、Web側admin_client | 共通principal契約 |
| W6-D | Vue画面/設定・client/route・フロントテスト | A/B/CのAPI契約をmockで先行 |
| W6-E | 独立セキュリティレビュー、Docker/CI/Lab統合、文書・受入 | A〜Dの統合、試験設計は先行 |

各作業branchは最新統合baselineから、子PR/commitを統合branch（例 sprint/web-console-w6-auth）に集約。共有契約と共通routing/settingsの変更責任者を固定し、子PRはmainへ向けない。順次CI・reviewし、P0/P1を修正して最終main向けDraft PR原則1本。Context7（現行公式API）、GitHub MCP（既存OSS・契約/Issue）、Serena（既存コード探索）、Superpowers（設計・試験）、code-simplifier（過剰開発を防止）、pr-review-toolkit（独立レビュー）、Engineering 等の既存プラグインを有効利用。利用できない場合は通常の公式文書・git・テストで代替し、調査だけで終わらない。外部ソースのライセンスを確認し、不明な第三者実装のコピーは禁止。既存ライブラリの組み合わせを優先。

## 7. CI・Ubuntu Lab・受入（W6-E）

クラウドでの単体/結合試験と共通Ubuntu Labでの隔離Docker・PG16・Playwrightを活用する。リソース/同時セッションを確認し、専用project/container/volume/network/loopback port/ダミー秘密で検証。他タスクの環境を停止・削除しない。Labへの取得・ビルド・起動・試験・専用リソースのみ片付けは許可。sudo/ホスト設定変更、global prune、公開CIの自宅接続、ADB/実機接続は不要・禁止。

| 受入ID | 必須確認 |
| --- | --- |
| A1 | 初期 owner 作成→localログイン→既存Web閲覧→logout/期限/失効。認証なしのデータ取得・CSV・管理拒否 |
| A2 | 誤パスワード、試行制限、CSRF/Origin、セッション固定/改ざん、ロール不足、管理APIの直接アクセス・内部assertionの欠落/偽造/期限切れを拒否。秘密漏洩なし |
| B1 | 模擬IdPでOIDC正常→hybridで両方→sso_onlyでlocal新規・旧localセッション拒否→管理CLI復旧。issuer/aud/nonce/state/未割当・失効等の主要異常拒否 |
| B2 | 設定不備やIdP障害時のfail closed、設定保存・モード変更のowner/CSRF検査。固定初期資格情報やバイパスなし |
| C1 | local/OIDC双方で owner の車両/端末・ペアリング、計画下書き/承認を既存契約で検証。閲覧者による変更拒否、admin停止中も認証済み閲覧可能 |
| C2 | 既存 Server/MCP/ingest、ペアリング/ACK/失効、MCP mock OAuth と grant/計画回帰。実端末・配送/書込なし。既存ロールの秘密列/DML禁止 |
| D1 | PC/mobileのログイン/SSO/設定と元のWeb主要画面を実ブラウザE2E。ログイン状態・401/403・管理メニュー・エクスポートの動作 |
| D2 | 外部IdP/Cloudflareなしでデフォルトlocal起動。HTTPS入口の隔離スタブ＋任意OIDC。loopback bind、管理API外部非公開、host-specific設定不要 |
| E1 | 既存0009の合成データ入りDBを新構成に引継ぎ、古い端末トークン・MCP grantsの維持、Web auth store永続化/バックアップ復元、Webだけ停止/rollbackしてServer継続。無用なDBmigrationがないこと |

既存Server CI（PoC含む全必要ワークフロー）＋Web backend/frontend lint/typecheck/build/E2E を成功させ、CI のテスト用認証バイパスは製品に入れない。数やカバレッジを目的とせず主要経路・安全性・回帰を優先。実Entra/外部DNS/Tunnel/本番VPS/実車/実ユーザーはNOT RUN。試験証跡の実行HEAD・環境・件数・結果・残件を明記。

## 8. 文書と完了条件

- README、webconsole/docs/architecture.md、admin-boundary.md、ops/operations.md、設定例、auth storeのバックアップ/復旧、管理API契約、専用auth設定手順を更新。古い「Access 必須／ログインなし」「裸の health は必ず200」等の記述は実際の挙動に合わせる。Cloudflareは任意の入口設定例へ変更し、標準local起動、汎用OIDC、Entraの例（別Web app登録・正確なredirect・期限管理）、復旧CLIを掲載。実ホスト・テナント・ユーザー・秘密を記載しない。
- 台帳を webconsole/docs/progress/WEB_W6.md に集約（基準SHA、指示書SHA、タスク/PR、判断、CI/Lab、受入表、P0/P1/P2/P3、残るオーナー作業、旧構成からの移行/rollback）。#140 に進捗・最終報告、#139 に新方針の後続デプロイ条件を共有。
- 必須：local標準安全起動、hybrid/sso_only/復旧、管理API認可維持、既存機能/データ回帰、CI/Labの主要受入、独立レビューでP0/P1なし。P2/P3は必要なら後続Issue。完成したら追加機能・MCP/Androidの汎用化などへ勝手に拡大せず作業を完了する。
- 最終Draft PRに変更境界、認証設計・脅威モデルの要点、試験結果（PASS/FAIL/BLOCKED/NOT RUN）、残余、実Entraに必要な確認項目、実VPSへの適用順とrollbackを記載し、ChatGPTへ再レビュー依頼。mainへの直接push/merge・本番配備・公開はしない。

本スプリントのゴールは製品の認証方式の整理であり、既存Serverを作り直すことではない。将来の利用者のための最小限の汎用性と、オーナーが直近で本番利用できることの両立を優先する。
