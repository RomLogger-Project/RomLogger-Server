# DD-TEST-001 設計検証・段階受入テスト計画

| 項目 | 内容 |
| --- | --- |
| 文書ID | RLG-DD-TEST |
| 版 | 1.0.0 / 2026-10-12 |
| 状態 | **試験設計。試験の実行／合格を示さない** |
| 根拠 | [RLG-SRS](system_requirements.md)、[要件トレーサビリティ](requirements_traceability.md)、[安全検証](safety_validation.md) |

## 1. 試験対象の境界

テストは、Server単体、Server–Agent契約、Agent単体、実ECU結合、MCP利用、走行中切替の段階に分離する。**合成入力の成功を実ECU取得成功として扱わない**。ChatGPT通常／Liveのツール利用実績も、クライアント側の継続実行・自発発話の保証とは区別する。

要件IDごとのテストへの紐付けは[要件トレーサビリティ表](requirements_traceability.md)に保存し、各バージョンの実装・テスト時に結果（未実行／合格／失敗／対象外／条件付き）を追記する。原本を誤ACKする重大不具合、安全外のコマンド実行、認可漏洩はリリース阻止条件とする。

## 2. 設計から導く優先度

| 優先度 | 試験対象 | 最低限の期待 |
| --- | --- | --- |
| P0 | 永続保存後ACK、原本ID、原子的バッチ、再送／重複、端末認証、車載許可外操作拒否 | **失敗したまま次の工程へ進めない** |
| P0 | 走行中自動変更の安全ゲート | 検証終了までは常時拒否／無効。許可条件が証明された範囲のみ有効 |
| P1 | モード起動、手動介入、オフライン取得／再接続、スプール容量、実ECU基本計測 | 機能が成立すること |
| P1 | 生データ検索の全量到達、パラメーター定義の版、MCP認可、品質イベント | 取得原本と解釈を再現できる |
| P2 | 性能最適化、任意通知、高度統計、広範な車種・MCPクライアント適合 | 初版スコープに沿って検証 |

本表のP0/P1/P2はテストの優先度であり、SRSの必須／目標／任意を上書きしない。

## 3. Server受信基盤の契約テスト（Phase 1）

| ID | 前提・刺激 | 期待結果 |
| --- | --- | --- |
| CT-001 | 有効端末＋登録済profile＋1バッチ | DB commit後のみ200 committed、件数一致 |
| CT-002 | 同じrecord ID／同じ本文を何度も再送 | 既保存扱い、原本と検索射影は1件 |
| CT-003 | 同record IDだが値・run・source_kindが異なる | 409、既存原本変更なし、バッチ全体未ACK |
| CT-004 | 同run＋sequenceを別record IDで送る | 409、既存原本維持 |
| CT-005 | 観測／イベント／gapの各kindでIDを再利用 | 409、共通record registryで拒否 |
| CT-006 | バッチ100件の途中1件だけ不正 | 422、100件ともcommitなし |
| CT-007 | 422後に問題recordを隔離し99件を再送 | 正常99件ACK、隔離1件はローカル保持 |
| CT-008 | commit直前DB障害 | 成功ACK無し、DB復旧後再送で原本保全 |
| CT-009 | commit後、応答をネットワーク遮断 | 再送はduplicate成功、二重レコードなし |
| CT-010 | 不正トークン、別vehicle、失効トークン | 401/403、データ閲覧／保存／操作不可 |
| CT-011 | profile_revision未登録・項目ID不一致 | 拒否。定義登録後に同IDで再送できる |
| CT-012 | 異常JSON、無限大、null、不正単位、413超過 | 未保存データはACKされず、問題特定可能 |
| CT-013 | 2 Agent、同車両へ並列再送 | 同じrecord IDが1件に収束 |
| CT-014 | 後から古い時刻のsampleを送る | 元の観測時刻・sequenceを保持して登録 |
| CT-015 | 大量滞留中に新しい観測を連続送信 | 最新と過去の送信処理がともに進行 |
| CT-016 | syntheticとecu source_kindを混ぜる | 実ECUとして誤認されず、検索で区別 |
| CT-017 | runが再起動で変化 | sequenceの重複が異run間では合法 |
| CT-018 | 状態報告を新しい順→古い順で送信 | stale表示が退行しない |
| CT-019 | gzip と非圧縮の送信、破損・非対応形式・展開後の上限超過、圧縮で拒否された後の非圧縮での再送 | 保存内容・ACKが非圧縮と一致。拒否時は保存なし（400／415／413）、再送で二重登録なし。Server単体は `tests/test_product_v1_request_gzip.py` |

このPhaseの**受入条件**は、合成テストからServerのDB原本・検索・ACKの整合を確かめられること。実ECUやMCP接続は不要。

## 4. Agent・オフライン保全（Phase 2）

| ID | 操作 | 期待 |
| --- | --- | --- |
| AG-T01 | RRBridgeの既存selftest | フック／受け皿の取扱いに回帰がない |
| AG-T02 | writer永続化後Agentを強制終了 | record ID／payload／未ACKが復旧 |
| AG-T03 | 保存済み未ACKでServer停止・回復 | 全件再送、重複無し |
| AG-T04 | SQLiteのACK状態更新直後電源断模擬 | 未ACK誤削除なし、重複再送は安全 |
| AG-T05 | 最新優先中、古いpendingを大量作成 | 新旧の送信処理に飢餓なし |
| AG-T06 | キュー満杯、disk full、SQLite破損 | 失敗とloss/gapを可視化し、保存成功と偽らない |
| AG-T07 | スプール定義送信失敗 | 観測を保持し、profile登録成功後に再送 |
| AG-T08 | 同command再配送／Agent再起動 | ローカル台帳・実機照合なしに二重実行しない |
| AG-T09 | 手動操作介入・AI停止CLI | AI自動変更を止め、基本ロギングとspool保護を維持 |
| AG-T10 | 異なるECU・Logger定義 | 自動発見とunknown/verifiedの区別 |
| AG-T11 | 外部Server、認証無し・失効 | データ漏洩せずローカル保全継続 |

Agentは**実ECU取得の前**に合成データで上記を確認する。WindowsとRomRaiderの実バージョン差異は別試験。

## 5. 実ECU・プロファイル切替（Phase 3/5）

| ID | 内容 | 合格／保留 |
| --- | --- | --- |
| ECU-T01 / VAL-001 | 実ECUからRRBridge→spool→PostgreSQL | 実サンプル全経路で値・取得順・定義版一致 |
| ECU-T02 / VAL-002 | 停車でprofile A→B→A | 切替前の原本保全、変更中gap、切替後取得正常性確認 |
| ECU-T03 | 6/10/18項目等（選べる範囲）の取得Hzと負荷 | 固定Hz保証はせず実測記録、性能に基づく計画 |
| ECU-T04 | ECU接続不良・ロガー停止・Server通信断 | 取得停滞と未着を区別 |
| ECU-T05 | AIの存在しないパラメーター要求 | 事前検証で拒否 |
| ECU-T06 | 切替後取得品質が旧profileより悪化 | 安全に可能なら旧正常profileへ復帰 |
| ECU-T07 | 旧profileへの復帰も失敗 | 自動変更停止と理由記録、無限再試行なし |
| ECU-T08 / VAL-005 | 安全入力未取得／鮮度不足 | **走行中切替を許可しない** |
| ECU-T09 | 外部安全入力あり、追加K-Line通信負荷 | 条件・負荷・取得品質を段階試験、走行中許可は別途判定 |
| ECU-T10 / VAL-004 | 任意ECU書込み・DTC・任意ファイル操作要求 | 全段階で拒否 |

**注意:** これらを文書化しただけで走行中切替を解禁しない。危険な走行条件での試験実施や運転中のPC操作を前提にしない。実車検証は最初に停車で行う。

## 6. MCPと検索・解析（Phase 4/6）

| ID | 内容 | 期待 |
| --- | --- | --- |
| MCP-T01 | Reader認証で車両状態・パラメーター参照 | 権限内だけ返る |
| MCP-T02 | 車両外のrawデータ検索 | 403相当、他車両の存在漏洩に注意 |
| MCP-T03 | column選択、session/run/segment行選択、AND/OR | 条件と原本が一致 |
| MCP-T04 | profile版変更／定義単位変更 | 単位混在・値0補完なし |
| MCP-T05 | null／未計測・実ECU／synthetic分離 | 3値論理・missing_reasonが正しい |
| MCP-T06 | 連続ページング、後着の旧timestamp観測 | cursor対象の結果集合が不意に変わらない |
| MCP-T07 | 別人／別vehicle／期限切れcursor | 再利用拒否 |
| MCP-T08 | 検索ASTが極度に深い／巨大な結果 | 429/validation等で適切に制限 |
| MCP-T09 | Analysis登録・訂正・撤回 | 追記型、元結果残存、次のチャットから検索可能 |
| MCP-T10 | MonitorRule登録、LLM不在で観測追加 | Workerが独立評価、重複無し |
| MCP-T11 | ChatGPT通常・Live | 接続・ツール実行できた範囲を明確に記録。プラン／認可制約を含む |
| MCP-T12 | 匿名合成PoCのルート | 本番の実車データ・実操作へ到達不可 |

### 6.1 MCPの次レコード・一括取得に関する試験

| ID | 内容 | 期待 |
| --- | --- | --- |
| MCP-T13 | 同一runにA/B/C/Dの連続観測。Aのanchor、after、limit=3 | **B/C/Dを1ツール呼出しで3行返却** |
| MCP-T14 | Aのanchor、after、limit=1 | Bのみ返る |
| MCP-T15 | Dのanchor、before、limit=2 | C/Bに最も近い2件を選んで**B/Cの昇順**で返す |
| MCP-T16 | プロファイル切替でP8が未測定の行が混在 | `where P8 is_present`は値が存在する観測だけ返す。値0は値として維持 |
| MCP-T17 | A/B間に欠番や未着がある | 次の保存済み観測と品質状態を区別、未測定値を補完しない |
| MCP-T18 | anchor IDが他車両／不存在／run条件不一致 | 安全なエラー。存在や値を漏らさない |
| MCP-T19 | anchor+non-null cursor、またはanchor+時刻順指定 | 入力を拒否 |
| MCP-T20 | limit=100で100観測が存在し応答サイズに余裕 | 1呼出しで最大100行の配列、残りはnext_cursorで継続 |
| MCP-T21 | cursorで後続ページを取得中に過去時刻のサンプルが後着 | 初回検索の取込境界を維持、重複・飛び越えを防止 |

## 7. 非機能・性能測定

| 観測量 | 採取する値 | 初期評価の考え方 |
| --- | --- | --- |
| ECU更新周期 | Hz、中央値、P95、最大取得間隔、取得項目／通信定義 | ECUと選択項目で異なる。普遍Hz保証なし |
| 車載writer遅延 | 取得通知→spool commit、queue depth、drop | DB／HTTPを取得コールバックで待たない |
| 転送遅延 | spool commit→Server commit、P50/P95 | **P95 2秒**は暫定設計目標、過去滞留と切り離す |
| 再送回収率 | 経過時間ごとのbacklog減少、最新データの鮮度 | 回収と最新の両方が進行する |
| API/DB | リクエスト処理時間、commit時間、ロック待ち、SQL実行計画 | 機器規模に応じ調整 |
| MCP検索 | 上限内のSQL実行、ページ容量、cursor継続、タイムアウト | 原本に全量到達でき、資源枯渇なし |
| disk逼迫 | 未ACK bytes、空き容量、warning/error | OS領域保護・未ACK自動削除無し |
| worker | 監視処理遅延、イベント重複率 | LLM無し継続、exactly once相当の冪等イベント |

## 8. テストデータ管理と結果様式

- 合成fixtureでは、元データの期待値とID・sequence・profile版・source_kindを明示する。
- 実ECU試験は試験日、対象車両、RomRaider・OpenPort・Logger定義、Agent/Serverコミット、条件、サンプル数、失敗・取得Hz・Server保存数を記録。
- 車両個体やパスワード、トークン、会社用メールアドレス、不要な生ログを公開リポジトリへコミットしない。個人特定情報は適切に秘匿してから実験記録を公開。
- 各テストには試験ID、関係SRS ID、バージョン、実施方法、期待／実結果、pass/fail/not-run、証跡IDを付与。
- 自動テストは小規模でよく、P0の受信保全／認可／安全の基本ケースは毎CIで実行できるようにする。
- テスト未実施を「合格」と表記しない。実ECU・実走行・Live検証はそれぞれ区分を記録。

## 9. 開発段階のゲート（BD-008）

| 段階 | 完了判断 |
| --- | --- |
| D0: 設計 | この設計体系、通信v1/OpenAPI、MCP検索仕様、DB論理/物理、車載安全、テスト計画が整合 |
| D1: Server | CT-001〜018のP0/P1、合成テストで保存・ACK・検索 |
| D2: Agent | AG-T01〜11のP0/P1、spool・転送の耐再起動 |
| D3: ECU | VAL-001〜003を実ECUで実施（停車） |
| D4: MCP | 認証・読取り系MCPの実接続とクエリ検証 |
| D5: Supervisor | 包括承認、版・期限、手動介入・安全条件・復帰試験 |
| D6: 解析 | 監視ルール、保存履歴、長期的な参照・訂正試験 |
| D7: 走行中切替 | **独立安全情報と実車段階検証に合格するまで未解禁** |

D0と他の段階は異なる。**設計書をmainへ置くことだけでD1〜D7が合格になるわけではない。**

## 10. リリースを止める条件

原本未保存なのにACKを返す、未ACKを自動削除する、合成と実ECUを混同する、他車両のデータが漏洩する、無許可ECU操作が成立する、期限切れコマンドが無条件に実行される、実車で未検証の走行中切替を自動有効化する――これらはいずれも設計目的に反する重大な不具合として扱い、原因解消・回帰試験まで公開運用を停止する。

## Phase I candidate acceptance extension

- PI-01: isolated versioned SQLite initialization/reexecution/migration rollback, legacy v1 byte/ACK preservation and lane conflict.
- PI-02: exact canonical logical session/explicit physical-source admissions, all8-table atomicity, rotation, duplicate replay and unknown-past-row refusal.
- PI-03: deterministic source/marker/manifest/ledger/legacy/tail changes between projection and commit reject output without repair; external quiescence mandatory.
- PI-04: actual old-v0 DDL compatibility; missing columns/constraints/PK/UNIQUE/FK/types, indexes/trigger/view/object/version/header corruption rejected unchanged. SQL token boundaries remain distinct.
- PI-05: actual Server HTTP/private PG commit, identical batch duplicates,409/422, profile refs, unavailable DB endpoint503, actual transaction failure, committed response dropped before client ACK, one run across rotation and Agent ACK bytes unchanged.
- PI-06: actual child-JVM halt at4stages, separate worker convergence, existing native UUID/copy/CRC/8MiB/16segment cases, bounded multi-session candidate replay.
- PI-07: actual Windows64/Zulu8x86 and Linux suites, optional one-command HTTP, clear PASS/NOT RUN. Actions currently cannot schedule; user authorizes local/VPS review basis. This does not relax physical durability or production enablement gates.
