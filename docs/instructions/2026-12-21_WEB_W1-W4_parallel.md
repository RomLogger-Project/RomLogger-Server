# Web Console — W1レビュー対応・W2残件・W3/W4並列開発（2026-12-21）

## 0. 開始条件とゴール

オーナー承認済み。日中は利用者が応答・実機操作できないため、クラウドセッションと共通Ubuntu Labで自律的に進める。今回のゴールは、**既存Web閲覧機能を製品リポジトリへ統合する完成候補、車両/端末登録管理、計測計画管理を実装し、合成データによる統合受入まで進めること**。本番公開や実車配備を完了条件としない。実装品質と工数のバランスを取り、P0/P1は必須、P2/P3は必要なら後続Issueへ。

- 親要件 [#126](https://github.com/zawa356/RomRaiderServer/issues/126)、既存成果・レビュー [#127](https://github.com/zawa356/RomRaiderServer/pull/127)、W3 [#129](https://github.com/zawa356/RomRaiderServer/issues/129)、W4 [#128](https://github.com/zawa356/RomRaiderServer/issues/128)。既存登録 [#101](https://github.com/zawa356/RomRaiderServer/issues/101)/[#103](https://github.com/zawa356/RomRaiderServer/pull/103)、計測計画 [#71](https://github.com/zawa356/RomRaiderServer/issues/71)。
- 最初に最新main、対象PRの最新HEAD、AGENTS.md、docs/instructions/README.md、docs/server_mvp_status.md、docs/interfaces/、現行migration・DB role・管理CLI・measurement実装を確認し、基準SHAを記録。旧指示 [W1/W2夜間開発](https://github.com/zawa356/RomRaiderServer/blob/instructions/web-console-overnight/docs/instructions/2026-12-20_W1-W2_web_console_overnight.md) はW1/W2機能要件として参照するが、リポジトリ方針と管理機能の非対象は本書で更新する。旧W1/W2を最初からやり直さない。
- 判断が必要でも利用者を待たず、安全で可逆な実装上の仮定を台帳に記載して進める。権限不足・本番アクセス・実機操作などはBLOCKED/NOT RUNとし、別の作業へ進む。権限制限を迂回しない。
- 完成候補をDraft PRで提示し、mainへの直接push・無断merge・本番操作をしない。成果物や根拠はGitHubに残す。時間が余っても無関係な機能や過剰設計を追加しない。

## 1. リポジトリと実装構成（変更承認済み）

Web専用リポジトリは作らない。RomRaiderServerのモノレポ内に、独立Webアプリとして **webconsole/** を設ける。
PR #127は元々移送用のDO NOT MERGE Draft。基準として確認するHEADは b8566decb37db033d632d602377a1ebf4bccf35e（その後の更新があれば差分・既存修正を確認して最新を利用）。最新main由来の新規統合ブランチ（例 sprint/web-console-w1-w4）に既存成果 webconsole-standalone/ を履歴・レビュー証跡を追える形で取り込み、webconsole/ に配置する。既存PRをそのままmainへマージしない。移送専用ワークフロー、旧独立repo前提文書を整理し、必要なCIを維持。元PRには後継先・指摘対応表を追記し、最終判断までは残す。不要なブランチ削除は禁止。

- Web閲覧は独立Dockerイメージ、独立起動・停止・更新・rollback。FastAPI/psycopg、Vue 3/TypeScript/Vite、既採用Vuetify、ECharts、Leafletを基本継続。新規基盤・別UIフレームワークへの置換不要。既存Server API/MCPが停止してもPGが利用可能なら閲覧は継続できる。
- PGの既存schemaを正本とする。WebのDB接続は既存read contractと専用 romlogger_web の最小SELECTだけ。Server本体のPythonパッケージをWeb閲覧コンテナにimportしない。データの二重保存や包括grantなし。既存本番Composeの既定起動、API/MCPの通信契約、認証・権限・公開ポートを維持する。
- 管理処理はWebから内部の正式なServer管理APIを呼ぶ。既存Server業務ルールの再利用を基本とし、管理APIは独立router/任意有効化の小さなサービスを第一候補とする。必要最小限の専用DB role（既存app/mcp/ownerと分離）、秘密も分離。Webコンテナへの書込DB資格情報・Dockerソケット・CLIの任意シェル実行権限は持たせない。
- 既存DBと通信するためにPGを外部公開しない。現行Composeおよび実際のnetworkを確認して、明示された内部networkを利用する任意overlay/別Composeを用意。Webの入口はloopback限定または同等の内部専用経路。管理APIは内部到達だけで、直接公開しない。prodの既定設定・起動順序を変更せず、Web/管理を停止しても取り込み・MCPを継続。新規migrationが必要ならappend-only、既存migrationを編集しない。
- 本番配備用の設定例とロール導入/rollback手順は用意するが、実際にVPSへ適用しない。公開repoに本番実値を含めない。

## 2. モジュール設計（オーナーの追加要件）

後から機能を追加しやすいことを重視する。ただしプラグイン実行基盤・マイクロサービス乱立・過剰な抽象化は不要。**モジュラーモノリス＋必要な境界だけ独立**とする。

- フロントの機能境界: dashboard、logs/calendar、analysis/charts、trips/map、export、vehicles/devices/enrollment（W3）、measurement/plans（W4）。既存ファイル構成を活かし、各機能の画面・Composable・型・関連APIクライアントを機能内にまとめ、共通shell/nav・認証状態・日付/単位/データ種別・チャート/テーブル部品だけ共有。メニューとrouterは単純な定義で機能追加可能にする。巨大な単一画面/状態Storeを作らない。
- Web backendはread系route、用途別query/service、共通DB契約、export、admin clientを分離。HTTP routeとSQL、UI整形を混在させない。管理APIの業務ロジックはServer側の enrollment / device / measurement / approval に集約し、既存CLI/MCPで使うルールを共通化する。HTTP層に検証・認証・状態遷移を重複実装しない。
- W3/W4の実装者が共通型/API・migration・routing・Composeを同時編集しないよう統括が所有者を決める。管理機能未設定/無効/停止時はUIの操作を無効または非表示とし、読み取り機能は利用可能。管理API clientのtimeoutとエラー表示を独立させる。
- 各モジュールは小さな契約テストや単体テストを持つ。新画面を追加するときに変更が必要な箇所・管理機能の追加方法・依存方向を architecture と開発者READMEに記録。型・設定・共有部品は既存の機構で管理し、動的plugin loader、独自DI/イベントバス、追加Redis/キューは導入しない。

## 3. 共通認証・権限・情報保護

- Cloudflare AccessでWeb専用ホストの全パスを保護し、本人限定Allow policy、Tunnel Protect with Accessを前提。閲覧・管理は同一Webホストでよい。既存API/MCPホストにAccessを付けない。Basic/OIDCログイン画面・ユーザーDB・新認証基盤は作らない。
- 管理APIではAccess JWTの署名（信頼した鍵/アルゴリズム）、issuer、audience、expiry等とオーナーallowlistを検証してfail closed。Webから管理APIへの転送は認証済みリクエストのJWTを利用し、単なるemailヘッダーやWebが渡す任意actorを信頼しない。認証/認可境界をWebとServer両方で確認し、直接到達経路を外部公開しない。Labでは一時的に生成した鍵によるJWT/Accessエミュレーションと隔離モックを利用。本番で有効な偽認証モードを作らない。
- 管理系の変更操作はPOST等適切なmethod、JSON本文、カスタムヘッダー、Origin/same-origin検証でCSRFを防止。不要なCORSを許可せず、GETで状態変更しない。管理画面・応答のCache-Control: no-store、認証ヘッダー・ペアリングコード・端末トークン・実位置をログ/URL/PR/スクリーンショットへ残さない。コード/トークンの返却経路とエラーのサニタイズ確認。
- 実測/合成/由来不明、欠測を明示し、ゼロ埋め・不明値の推定断定なし。位置の外部送信/タイル設定は従来の明示選択を維持。ログイン済みだからといって広いDB権限を付けない。必要な管理操作のみ認可し、操作・対象・結果・時刻・必要なactor識別を最小監査。秘密値は監査にも記録しない。
- 本番Cloudflare設定、DNS、Accessの実設定、実認証確認、VPSデプロイ、本番DB操作はオーナーの別承認まで禁止。正式な本番受入の未実施を明記する。

## 4. W0 / W1 — PR #127レビュー修正と統合（最優先）

レビューを全件取得して最新HEADを確認し、指摘ごとの対応表/回帰試験を作る。既知の指摘（具体的なファイル/行は移動前の目安）:
1. P1: queries.py（marker分類）、app.py（イベントCSV）。Androidの WireMapper.event は合成runでも source_kind=agent を送るため、合成runのagentイベントがreal扱いされる。元のsource/provenanceを壊さずrun文脈で分類し、混在run・由来不明は誤って実測と断定しない。実測/合成/すべてのフィルター、画面・CSVで整合。実Android wire形状を使う合成fixture回帰試験を追加。
2. P2: GNSS軌跡。明示的にnull/無効なfixが入る場合、点を単に除いて前後を直線結合しない。内結合で座標未取得・高度のみ観測等を失わないよう契約・queryを確認し、無効点、run境界、時間ギャップで軌跡を切断。距離推定も一致させる。
3. P2: CSV preflightとstreamが別DB snapshot。送信中に後着データが来ると制限件数/ヘッダー/単位/分類と一致しなくなる。整合するsnapshotまたは確実な上限/完了判定を用いる。部分ファイルを完成と表示しない。巨大長時間トランザクションによる取り込み性能悪化も考慮する。
4. P2: 1時間全項目CSVが旧Labで105秒/261MB。W2で性能要改善。W1の正常機能を壊さず、正確性を優先。指摘の修正が既に入っている場合は重複実装せず回帰確認のみ。

移送・rename・CI整理は統括が担当。最小の統合baselineを早期に作り、各タスクはそこから分岐。既存W1の実用機能（カレンダー/時系列/走行履歴/CSV/概要/プリセット）を保持し、DBとschemaの契約・公開経路の独立性を検証する。

## 5. W2 — 解析・性能向上（利用価値順、W3/W4と並列）

既存グラフと地図のカーソル連動・zoom resample・レイアウト切替を確認し、未完部分のみ追加する。
- W2-A 解析: 別日/run比較、散布図・ヒストグラム、統計比較、データ品質（周期/欠測/遅延/カバレッジ）、プリセット保存。非同期の項目は時間合わせ/許容差を明示し、取得されていないペア値を捏造しない。機械故障・安全性の自動断定はしない。
- W2-B CSV: 既存長形式/rawデータ・単位・欠測を維持し、query/driver fetch/stream batching・圧縮等の低コスト策を比較。件数/期間/サイズ/timeoutを実用的に制限し、項目選択や分割エクスポートを案内。現行のCloudflare経路に長時間無応答を依存させない。Labで同規模データを用い、変更前後の時間・サイズ・メモリ・取り込み影響を記録。巨大ジョブ基盤を追加せず、完全な改善が困難ならP2残件とする。
- 余力: 区間ブックマーク、走行メモ/タグ/お気に入り、分析プリセット、日/走行サマリー。永続化は必要ならWeb専用SQLite/volume（またはブラウザーlocal storageで十分なものはそれを採用）に限定し、製品DBへ直接書かない。GPX/GeoJSON/印刷/PNG等は既存機構で簡単に実現できる範囲だけ。他のAIに自動でデータ送信しない。

## 6. W3 — 車両・端末・ペアリング管理（#129）

既存 product_v1.enrollment の issue/status/revoke、product_v1.admin、端末credentialsの生成/回転/失効ロジックなど最新mainの実在するCLI/関数を確認。正式な管理APIの契約を先に固定し、UI担当がモックで並行実装できるよう小さなOpenAPI/型・例を用意。

- 車両一覧・登録（表示名等既存モデルに必要な最小値）、端末一覧・紐付く車両・最終受信・失効状態の表示。既存の車両UUIDをユーザーに手入力させない。端末はペアリング交換によって正式登録する。既存業務ルールが許す範囲で名称等変更可。原本削除、端末移動による既存履歴の付け替え、MCP権限付与は対象外。
- 車両選択→一時ペアリングコード発行→期限/状態表示→必要な場合取消。コード平文は発行時レスポンスに1回だけ出し、保存・履歴表示・ログ出力しない。使用済み/期限切れ/取消済みを明示。既存の有効期限、単回利用、アトミック交換、レート制限、Android登録v1.0契約を維持。
- 端末の失効（確認ダイアログ、対象名/ID、失効後に送信拒否）。データのハードデリートなし。再登録は既存の正式ルートを案内。手動端末トークン生成や平文トークン一覧は作らない。
- API例: GET /admin/v1/vehicles、POST /admin/v1/vehicles、GET /admin/v1/devices、POST /admin/v1/enrollment-codes、状態/取消、POST /admin/v1/devices/{id}/revoke。実コードに合わせ名称/レスポンス/状態を確定し、同じ業務ルールを二重に書かない。
- 受入: 隔離Server＋PG16＋合成/mock Android clientでWeb登録→コード交換→既存APIにbatch送信→ACK/DB反映→失効→401/403等契約通りの拒否、コードの再利用/期限・取消拒否、認証なし/不正JWT/別owner/CSRF拒否、既存のreadロールDML禁止/秘密列拒否。管理API無効時はW1閲覧が動く。実Androidの変更・配備は不要。

## 7. W4 — 計測プロファイル/計画管理（#128）

既存の product_v1/measurement、CLI/approval.py、実際のplan state machine/API契約、MCP submit_plan_draft、Server/Android delivery flagsを確認。計測計画の正式な操作APIをW3共通管理境界上に追加する。新規通信方式・任意端末コマンド機能は作らない。

- 実際に定義される計測パラメータID・名称・単位・利用可否・計測周期/範囲等を表示。既存計測プロファイル/plan schemaの範囲で選択・編集・下書き保存。未確認パラメータや車両非対応を「対応」と表示しない。保存が既存契約でdraftに当たるならdraftとして扱い、不必要な別プロファイルDBを作らない。
- MCPやWebから作られた下書き一覧/詳細、対象車両/端末・計測項目・変更前後/候補・理由・期限、適切な状態表示と履歴。MCPで作られた計画をWebで確認/承認/却下・取消できるようにする。既存の内容ハッシュ先頭12桁の復唱、期限・対象・状態遷移・監査をServer側で必ず実施。確認対象と内容ハッシュを画面表示し、利用者の明示操作（復唱を自動入力/自動承認することで省略しない）。編集後は旧承認が無効になるよう正本のルールを保つ。
- Web UIとバックエンド契約は同時並列で実装。API例: GET /admin/v1/plans?state=pending、GET /admin/v1/plans/{id}、下書き作成/更新（許される範囲）、POST /admin/v1/plans/{id}/decision、取消。実在する状態遷移・型と承認可能範囲に合わせる。未実装なら押せる成功ボタンを置かず明示。
- 既存MCP権限・端末認証・計測計画の承認ゲートを変更しない。計画案/承認/配送待ち/端末ACK・適用結果は区別。現行製品設定のcommand claimおよびsimulated delivery無効を維持し、本番で実端末/ECUへの配送を有効化しない。シミュレータを用いる隔離環境だけで、既存の許可された模擬配送設定を有効にして検証。実端末では未検証と明記。
- 受入: Web/MCP draft→Webで明示承認→既存mock agent配送/取得/ACK→状態確認。却下・取消・期限切れ・誤ハッシュ・重複承認は拒否または契約上の正しい結果。一覧/状態に誤った成功表示なし。現在のServer/MCP計画・認可・ingestの回帰試験を通す。

## 8. 並列実行計画・責任分界

統括スレッド1本から専任タスクを展開し、可能ならClaudeのプロジェクトスレッド/サブエージェント/独立worktreeを活用する。5〜6並列を目安に、利用可能枠/競合を見て調整。契約・共通ファイルを早期確定し、複数スレッドに同じ実装を重複発注しない。

| タスク | 主担当・変更境界 | 依存 |
|---|---|---|
| W0/W1 | 統括・移送/モジュール骨格/レビュー対応、CI、共通契約 | 最初にbaselineを作る |
| W2-A | 解析・比較・品質・UIプリセット等 | baseline |
| W2-B | CSV整合・性能、export UI/API/DB query | baseline、W1のCSV指摘と担当を統一 |
| W3-A | Server管理認証/権限境界、車両/端末/ペアリングAPI・試験 | main/契約、共通管理API所有 |
| W3-B | W3 Web機能・UI/E2E | 共通契約をmockで先行 |
| W4-A | 計測計画のServer管理ルール/API・試験 | W3-A共通認証/role契約を先に固定 |
| W4-B | 計測計画Web機能・UI/E2E | W4契約をmockで先行 |
| W5 | 統合・実PG/Compose・独立レビュー・台帳 | W0〜W4の成果物 |

タスク数と同時実行数は別。W0の基礎取り込み直後にW2、W3-A/BとW4-A/Bを並列で走らせ、W5は順次レビューを始める。統括がAPI route、共通認証/role、migration番号、フロントrouter/nav、Compose/CIの変更を調整する。プラグインはContext7（現行公式API）、GitHub MCP（先行例/Issue/PR）、Serena（既存コード参照）、Superpowers（設計と試験計画）、Code Simplifier（過剰設計の抑制）、PR Review Toolkit（独立レビュー）、必要なdeep-researchを適材適所で利用。無いツールは通常の公式docs/ローカル検索で代替。調査のみを続けない。

各タスクの独立branch→統合branch向けDraft PR→レビュー/CI→統括による統合。main向け最終Draft PRは原則1本とし、既存 #127は移送元としてリンク（勝手にマージ/閉鎖しない）。指示書ファイルと索引の必要分を統合ブランチにも取り込む（最新mainの索引を壊さず追記）。P0/P1なしでW1/W3/W4の受入を優先し、W2の任意機能・P2改善が未完であっても完了候補を出す。

## 9. Ubuntu Lab・CI・受入境界

利用者提供のUbuntu共通Labを積極利用してよい。実Docker Compose・PG16・headless Playwright等で確認。LabのCPU/RAM/空きストレージ、並行セッション、既存Docker project/portを調べ、専用project・使い捨てvolume・network・loopback port・一時秘密を割り当てる。重いbuild/PG負荷試験は時間をずらす。J2534/Android他タスクに割り込まず、Beam Pro/ADB/OpenPort/X10/ECUには触れない。sudo、ホスト設定変更、他プロジェクト停止/削除、global prune不可。
- 実際のmain由来のmigrationから隔離PGを構築し、role/read contractを検証する（schema dumpだけで完了判定しない）。既存Server/MCP/ingest＋新Webを同時起動、管理機能のON/OFFを確認。実データ、実位置、実認証情報は使わない。
- W1/W2 UI/CSV/地図と合成/欠測/非同期データの回帰、W3ペアリングE2E、W4承認〜模擬配送、認証/CSRF/権限・監査/secret漏洩防止の主要試験。DB停止/管理API停止時に閲覧/管理の状態表示が適切。実測ではないものを実測扱いしない。
- 既存Serverの回帰CIとWeb lint/typecheck/build/backend/frontend/E2Eを通す。既存のrequired checksをpath filterで誤って永続pendingにしない。CI/Labログとスクリーンショットは合成のみ。実ホスト/実IP/実ユーザー/secretを出さない。
- 旧Lab値は目安（calendar 0.5s、run一覧0.4s、graph 2–3s、web 57 MiB、DB 200 MiB、CSV 105s/261MB）。同等規模で大きく劣化していないか、CSV改善効果を必要十分に計測。過度な負荷試験は不要。試験専用リソースのみ後片付け。
- **禁止:** 本番Contabo、Cloudflareの実設定/トンネル、実Entra/ChatGPT/Claudeコネクタ、実Android/実車/ECU操作、本番データ・実DNS・本番secret。CIに自宅/実機接続なし。実環境の設定・公開は別指示。

## 10. 完了条件・引継ぎ

必須:
- [ ] W1移送とP1修正、W1主要機能の合成試験、確認可能なP2修正と対応表。
- [ ] W3実装・隔離PGで主要登録/失効E2E、セキュリティ境界。
- [ ] W4実装・既存ルールを守る明示承認・模擬配送E2E、実配送フラグ無効。
- [ ] 管理無効時の閲覧と既存Server/MCPが独立動作、Web read roleだけでのDML/秘密列拒否。
- [ ] 統合版Docker/CI成功、独立レビューでP0/P1なし。W2実装/残件を個別判定。
- [ ] README/architecture/DB read契約/管理API/追加モジュール手順/設定例/起動停止/rollback/運用導入手順を更新。既存ServerのREADMEにもWebの任意機能として最小案内。実ドメイン等はダミー。
- [ ] 台帳 docs/progress/WEB_W1-W4.md（または既存のwebconsole進捗台帳を正本として1箇所に統合）に基準SHA、指示書SHA、タスク担当/PR、試験HEAD・CI URL、PASS/FAIL/NOT RUN、未完/Px、仮定を記録。成果のURL/合成画像、PR #127レビュー対応表、#126/#129/#128への進捗コメントを残す。
- [ ] 最新main向け最終Draft PRを準備。mainへのmerge/公開はせず、オーナーが次に判断する事項（本番DB role/任意overlay、Access専用ホスト、実経路受入、実配送別判断）を明確に報告。

P2/P3やW2余力の未完を理由に完成候補の提出を遅らせない。P0/P1が残る場合は修正を優先し、他の実装まで止めない。終了時は、成立した機能と未検証事項を区別する。
