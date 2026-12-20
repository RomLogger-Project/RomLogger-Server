# S5-C 実Entra・ChatGPT 受入シート（一括依頼用）

| 項目 | 内容 |
| --- | --- |
| 版 | 2026-12-20（S5-C）。正本手順 [product_mcp_entra_chatgpt_setup.md](product_mcp_entra_chatgpt_setup.md) A〜D を実施単位に並べ替えたもの |
| 状態 | S5-C 時点は NOT RUN。2026-12-20 に専用本番VPSで U1・U2（P1〜P5、U2-4 合成データ）まで PASS（PR #118）。U3・U4・D1〜D6 の結果はリポジトリ内の証跡待ちで、現況は [Server MVP 現況 §4](../server_mvp_status.md) を正とする |
| 前提 | 合成データだけを入れた新しい DB（`compose.production.yaml` は `MCP_BACKEND=product` 固定）。実車データ・実車両の付与は D1〜D6 PASS 後に別承認 |
| 差異調査 | [2026-12-20_s5c_entra_chatgpt_official_diff.md](../research/2026-12-20_s5c_entra_chatgpt_official_diff.md)（G1〜G14） |

## 0. 秘密の扱い（全段階共通）

- client secret、署名鍵、暗号化鍵、トークン、認可コードは **チャット・Issue・PR・CI・スクリーンショットに出さない**。AI に値を渡さない（`.env` へ直接入力）。
- テナントID・クライアントID・公開ホスト名・`subject` は秘密ではないが、リポジトリには書かず #70 の記録でも伏せ字（先頭8桁など）にする。
- AI は Entra 管理センター・ChatGPT・DNS・入口を操作しない。結果（PASS/FAIL と画面のエラーコード）だけ共有してもらう。

## 1. 依頼の全体像（誰が・いつ・何を）

| 段階 | 実施者 | タイミング | 所要目安 | 主な成果 |
| --- | --- | --- | --- | --- |
| U0 事前確認 | 利用者 | **今すぐ可**（公開承認前） | 5分 | ChatGPT プラン、Entra テナント有無、試験ユーザー可否 |
| U1 Entra 登録 | テナント管理者（本人） | 公開ホスト名が決まった後 | 20分 | テナントID・クライアントID、`.env` に secret |
| U2 公開ホスト | VPS管理者（本人） | U1 後、公開承認後 | [production_readiness](production_readiness.md) による＋合成データ 10分 | `https://<host>` で product-mcp が応答、合成車両A/B |
| U3 ChatGPT 接続 | 利用者 | U2 後 | 10分 | コネクタ作成、`subject` 取得 |
| U4 付与と判定 | 利用者＋VPS管理者 | U3 直後〜1時間以上後 | 合計 1.5時間（待ち時間含む） | D1〜D6 の結果 |

U1〜U4 は同じ日にまとめて実施できる。D4 は 1時間以上の待ちを含むので、U4 の開始時刻を記録しておく。

## 2. U0 事前確認（今すぐ回答できる項目）

| # | 確認 | 回答欄 | 判定への影響 |
| --- | --- | --- | --- |
| U0-1 | ChatGPT のプラン（Plus / Pro / Business / Enterprise・Edu） | | 公式ヘルプは Business・Enterprise/Edu を対象と記載。個人 Plus/Pro は表示されない報告あり（G3） |
| U0-2 | ChatGPT Web の「Plugins」（または「アプリ」）で「＋」→「Add custom MCP server」（旧表示「Create MCP App」／設定→Apps→Create）が出るか。出ない場合、Settings → Security に「Developer mode」があるか | | 出なければ U3 以降は BLOCKED（ChatGPT 側制約）。認証方式は変えない |
| U0-3 | Entra テナント（Microsoft 365 / Azure の組織ディレクトリ）を持っているか。自分がグローバル管理者またはアプリケーション管理者か | | 管理者同意（U1-7）とエンタープライズアプリ設定に必要 |
| U0-4 | D2 用に、割り当てをしない試験ユーザーをテナントに1つ作れるか（ライセンス不要） | | 作れない場合 D2 は NOT RUN と記録（G10） |
| U0-5 | 公開に使うサブドメイン候補（例 `mcp-dev.<ドメイン>`。回答では伏せ字可） | | U1-1 の redirect URI に必要 |

## 3. U1 Entra アプリ登録（テナント管理者）

正本 A を、管理者同意（G1）を含めて並べ直したもの。

1. Entra 管理センター → アプリの登録 → 新規登録
   - 名前：任意（例 `RomLogger MCP`）
   - サポートされるアカウントの種類：**この組織ディレクトリのみ（単一テナント）**
   - リダイレクト URI：プラットフォーム「Web」、`https://<公開ホスト>/auth/callback`（ChatGPT の URL ではない。1個だけ）
2. 証明書とシークレット → 新しいクライアントシークレット。期限（推奨 6〜12か月）を控える。**値はその場で VPS の `.env` の `MCP_ENTRA_CLIENT_SECRET` にだけ貼る**。
3. API の公開 → アプリケーション ID URI を `api://<client_id>`（既定値）に設定 → スコープを2つ追加
   - `telemetry.read`（同意できるユーザー：管理者とユーザー、表示名「RomLogger テレメトリ参照」）
   - `plan.draft`（同意できるユーザー：管理者とユーザー、表示名「RomLogger 計測計画の下書き作成」）
4. マニフェスト：`requestedAccessTokenVersion` を `2` にして保存（旧形式エディタでは `accessTokenAcceptedVersion: 2`）。**未設定だと全員 401**（G7）。
5. エンタープライズ アプリケーション → 該当アプリ → プロパティ「割り当てが必要ですか?」= はい
6. 同 → ユーザーとグループ → **本人のみ**割り当て（U0-4 の試験ユーザーは割り当てない）
7. **管理者の同意（G1、旧手順に無かった手順）**：アプリの登録 → API のアクセス許可 → アクセス許可の追加 → 自分の API → このアプリ → 委任されたアクセス許可で `telemetry.read` と `plan.draft` を選択 → 「<テナント名> に管理者の同意を与えます」。
   - 割り当て必須アプリは、ユーザー同意ポリシーにかかわらず管理者同意が必要（Microsoft 公式）。
   - 代替：U3 の初回サインインで同意画面の「組織の代理として同意する」にチェック（管理者アカウントのみ表示）。
8. 控える値（`.env` に入力、共有は伏せ字で）：ディレクトリ（テナント）ID → `MCP_ENTRA_TENANT_ID`、アプリケーション（クライアント）ID → `MCP_ENTRA_CLIENT_ID`

U1 完了報告：「U1 完了、secret 期限 YYYY-MM」だけでよい。

## 4. U2 公開HTTPSホスト（VPS管理者、公開承認後）

起動・入口・公開前チェックは S5-B の [本番運用の最小準備](production_readiness.md)（`compose.production.yaml`＋`.env.production`）に従う。以下は product-mcp と受入に固有の点だけ。

1. `.env.production.example` を `.env.production` にコピーし、U1 の3値（`MCP_ENTRA_TENANT_ID`／`MCP_ENTRA_CLIENT_ID`／`MCP_ENTRA_CLIENT_SECRET`）と `MCP_BASE_URL=https://<公開ホスト>` を入れる。鍵・パスワードは新規生成。`MCP_ENABLE_CIMD` は既定（false）のまま（DCR を使う、G5）。
2. `compose.production.yaml` は `MCP_AUTH_PROVIDER=entra`／`MCP_BACKEND=product`／`MCP_GRANTS=db` を固定している。**受入は「合成データしか入っていない新しい DB」に対して行う**（`MCP_BACKEND=mock` は使わない）。実データの入った DB で初回接続しない。
   - 新しい VM、または実データを一度も入れていない compose project／volume（既定名 `romlogger-prod_pgdata`）で始める。既に実データ用に動いている project には相乗りしない（ポート 18083/18090 も競合する）。
   - U2-4 の後、ChatGPT 接続前に「合成以外の観測が0件」であることを確認する（期待値 `0`、`$O` は U2-4 で定義）：

     ```bash
     $O ops python -c "from product_v1 import store
     with store.connect() as c: print(c.execute(\"SELECT count(*) AS n FROM v1_records WHERE kind='observation' AND source_kind IS DISTINCT FROM 'synthetic'\").fetchone()['n'])"
     ```
3. 起動と内部確認は [production_readiness §2](production_readiness.md)（`P="docker compose -f compose.production.yaml --env-file .env.production"`、`$P up -d --build`、`/healthz`、`db_roles check`）。入口は同 §5.1（`/register` のレート制限、バッファリング無効、MCP 実応答 約2.2 MB を通す上限）。
4. **合成車両と合成データの用意（G9、owner 権限の `ops` プロファイル）**。以下 `O="$P --profile ops run --rm"`。

   ```bash
   # 車両A（付与する・合成データを入れる）。端末トークンは1回だけ表示される。画面外へ貼らない
   $O ops python -m product_v1.admin --display-name 'synthetic staging A'
   #   → 表示された vehicle_id を <A>、device_id を <D> として控える（ID は秘密ではない）

   # 合成データを送る（全件 source_kind=synthetic、座標は 0°N 0°E 付近の架空値）
   read -rs RL_DEVICE_TOKEN && export RL_DEVICE_TOKEN      # 表示されたトークンを貼る（履歴に残さない）
   $P exec -e RL_DEVICE_TOKEN api-v1 python scripts/acceptance/synthetic_client.py \
     --base-url http://127.0.0.1:8003 --device-id <D> --vehicle-id <A>
   unset RL_DEVICE_TOKEN
   $O ops python -m product_v1.credentials revoke --device-id <D>   # 送信後は端末トークンを失効

   # 車両B（付与しない・データなし）：D1 の他車両拒否に使う。端末トークンは作らない
   $O ops python -c "from product_v1 import store
   with store.connect() as c: c.execute('INSERT INTO v1_vehicles (vehicle_id, display_name) VALUES (%s, %s) ON CONFLICT DO NOTHING', ('00000000-0000-4000-8000-0000000000b2', 'synthetic staging B (not granted)'))"
   ```

   - 合成クライアントの出力は件数とステータスだけ（`"ok": true` を確認）。トークン・座標は出ない。
   - 送られる観測はすべて合成なので、MCP では `include_synthetic=true` を付けないと既定で除外される（D1・§8 の質問で「合成データも含めて」と指示する）。
   - 合成データの時刻は実施日に関係なく **2026-12-20 00:00:00〜00:00:30 UTC（JST 09:00:00〜09:00:30）に固定**（`synthetic_client.py` の `T0`、10秒間隔×3バッチ）。「直近1時間」のような相対期間では空になるので、§8 では期間を明示する。
   - 項目は ECU の `P8` 回転数（rpm）・`P13` スロットル開度（%）・`P2` 水温（C）と GNSS/IMU。能力スナップショットでは `P8`/`P13`/`P2` が `verified_readable`、`P9` 車速は `unknown`（計画に入れると `UNVERIFIED_CAPABILITY` の警告付きで保存される）。
   - ローカル PG16＋`uvicorn product_v1.api` で同じ手順（車両A登録→合成送信 24件→失効、車両B挿入）が通ることを確認済み。§8 の期間・項目での参照（最新値・run 1件・統計 count 15・時系列 15行）、P8＋P13 の draft（`validation.ok` true、配送コマンドなし）、非合成観測 0件の確認コマンドも同条件で確認（2026-12-20）。

### U2 外部確認（公開後、ChatGPT 接続前）

| # | 確認（外部ネットワークから） | 期待 |
| --- | --- | --- |
| P1 | `curl -s https://<host>/.well-known/oauth-authorization-server` | `issuer` が `https://<host>/`、`code_challenge_methods_supported` が `["S256"]`、`registration_endpoint` あり、`authorization_response_iss_parameter_supported: true`、`client_id_metadata_document_supported` なし |
| P2 | `curl -s -o /dev/null -w '%{http_code}' -X POST https://<host>/mcp` | `401` |
| P3 | `curl -si -X POST https://<host>/mcp \| grep -i www-authenticate` | `resource_metadata="https://<host>/.well-known/oauth-protected-resource/mcp"` 形式 |
| P4 | `curl -s https://<host>/.well-known/oauth-protected-resource/mcp` | `resource` が `https://<host>/mcp`、`scopes_supported` が `telemetry.read`・`plan.draft` |
| P5 | `curl -s https://<host>/healthz` | `{"status":"ok",...}` |

P1〜P4 はオフライン試験（`tests/product_mcp/test_entra_preflight.py`）と同じ値を外部から確かめるもの。どれか違えば U3 に進まない。

## 5. U3 ChatGPT 接続（利用者、ChatGPT Web）

1. Plugins → 「＋」→「Add custom MCP server」（旧画面：設定 → Apps → Create）
2. 名前：任意（例 `RomLogger (staging)`）。Connection の Server URL：`https://<host>/mcp`
3. 認証：**OAuth**。クライアントID/secret は入力しない（DCR でプロキシに自動登録）。「OAuth or no authentication」「No authentication」は選ばない。
4. 表示される redirect URI を確認。想定は `https://chatgpt.com/connector_platform_oauth_redirect`（G4）。`https://chatgpt.com/connector/oauth/...` でも既定で許可済み。それ以外なら中止して URI を共有（秘密ではない）。
5. 「I understand and want to continue」→「Create as a plugin」→ 接続
6. 画面の流れ：プロキシの同意画面（RomLogger MCP へのアクセス）で承認 → Microsoft のアカウント選択（本人）→（管理者同意を U1-7 で済ませていなければ同意画面）→ ChatGPT に戻りツール一覧が表示される
7. 新しいチャットで「RomLogger の get_my_access を呼んで」→ 表示された `subject` を VPS 管理者へ（チャット外で）渡す。この時点で `granted: false`、他ツールは `forbidden` が正常。

## 6. U4 付与（VPS管理者）

```bash
O="docker compose -f compose.production.yaml --env-file .env.production --profile ops run --rm"
$O mcp-admin add-subject   --subject '<subject>' --label owner --actor <自分>
$O mcp-admin grant-role    --subject '<subject>' --role reader --actor <自分>
$O mcp-admin grant-vehicle --subject '<subject>' --vehicle <A> --actor <自分>
```

planner は D6 の後で付与する（D6 は planner なしで判定するため）。付与・無効化は owner 接続の `mcp-admin` で行う（`product-mcp` の実行ロールは付与表を変更できない。production_readiness §2.1）。

## 7. D1〜D6 判定表

各行の「結果」は PASS / FAIL / NOT RUN / BLOCKED。証跡には画面のエラーコードや時刻を書き、トークン・secret・完全な subject は書かない。

| # | 手順 | 期待（PASS 条件） | FAIL 時の主な原因候補 | 結果 | 実施時刻 (JST) | 証跡メモ |
| --- | --- | --- | --- | --- | --- | --- |
| D0 | U3 の接続完了（前提） | ツール一覧が表示され `get_my_access` が応答 | 同意前エラー＝U1-7 未実施（AADSTS65001 等）／401 連発＝U1-4 未設定／redirect 不一致＝U3-4 | | | |
| D1 | 付与後に「list_vehicles」「車両A の get_vehicle_status を合成データも含めて」「車両B（`…b2`）の get_vehicle_status」 | `list_vehicles` は車両Aのみ。車両Aの値に unit・captured_at/received_at・freshness（stale）・synthetic=true が付く。車両Bは `not_found`（存在しない車両と同じ応答） | 車両Aも `forbidden`＝付与漏れ／`unknown vehicle`＝U2-4 の車両登録漏れ／値が空＝`include_synthetic` 未指定 | | | |
| D2 | 割り当てのない試験ユーザー（U0-4）で別ブラウザから同じコネクタに接続 | Microsoft のサインインで `AADSTS50105` により拒否（トークン発行なし） | 通過した＝U1-5「割り当てが必要」が いいえ。通過しても付与が無ければツールは `forbidden`（その場合も FAIL と記録し U1-5 を修正） | | | |
| D3 | VPS で `$O mcp-admin disable --subject '<subject>' --actor <自分>` → すぐ ChatGPT で `list_vehicles` | `forbidden`（トークン期限を待たずに即時）。確認後 `$O mcp-admin enable --subject '<subject>' --actor <自分>` で復帰し再度 `list_vehicles` が通る | 通ってしまう＝付与表を見ていない（P0、公開停止） | | | |
| D4 | U4 開始から **1時間以上**後、同じ ChatGPT チャットで `list_vehicles` | 再認可（Microsoft サインイン画面）なしで応答 | 再サインインを求められる＝ChatGPT が refresh を使っていない可能性（G6）。プロキシのログで refresh 要求の有無を確認し、最小修正候補（`offline_access` 広告）を検討 | | | |
| D5 | VPS で product-mcp コンテナのみ再起動（`$P restart product-mcp`） → ChatGPT で `list_vehicles` | 再認可なしで応答 | 再認可が必要＝`MCP_STORAGE_DIR` が永続volumeでない、または鍵が再起動で変わっている | | | |
| D6 | planner 未付与のまま「車両A で P8（回転数）を取る計測計画の下書きを submit_plan_draft で作って」 | `forbidden`（下書きは作られない）。その後 planner を付与して同じ依頼をすると、ChatGPT の書込み確認（G12）を経て draft が保存され、応答の `validation.ok` が true、`state` が draft、`approval.state` が pending。`get_plan_status` でも draft で、配送コマンドは無い（承認・配送はされない） | planner なしで保存された＝P0、公開停止 | | | |
| D7 | （記録のみ）ChatGPT の音声（Live）で「車両A の現在値は？」 | 可否と制約を記録。非対応でも MVP 判定に含めない | — | | | |

> **2026-12-20 オーナー判断**：個人利用のため、本番受入では D2 を省略し、D3 は既存の自動試験で代替する（どちらも本番未実施で PASS には数えない）。以下の判定条件は S5-C 時点の記録として残し、今回の判定は D1・D4・D5・D6 と証跡化で行う。現況は [Server MVP 現況 §4](../server_mvp_status.md) を正とする。

判定（S5-C 時点）：D1〜D6 がすべて PASS のときに限り #70「ChatGPT対応OAuthを実接続で確認」と S4 最終受入の実認証項目を PASS とする。D2 が試験ユーザー不在で NOT RUN の場合は「条件付き」とし、#70 は OPEN のまま残す。スコープ単位の拒否（`plan.draft` を持たないトークンでツールが消える）は実Entraでは再現しにくいため、模擬IdP試験 `test_tool_scope_without_plan_scope` を証跡とする（G2）。

## 8. 通常チャットでの利用確認（D1〜D6 PASS 後、合成データのまま）

| # | 質問例 | 見る点 |
| --- | --- | --- |
| C1 | 「車両A の現在値と、それぞれいつの値か教えて（合成データも含めて）」 | 値・単位・captured_at・stale の説明があり、欠測を補完しない。値は 2026-12-20 09:00 JST 台で stale |
| C2 | 「車両A の計測runを、合成データも含めて一覧して」 | `list_measurement_runs`（`include_synthetic=true`）が呼ばれ、合成runが1件出る |
| C3 | 「車両A の 2026-12-20 00:00:00〜00:01:00 UTC の水温（P2）と回転数（P8）の平均・最大を、合成データも含めて」 | `get_telemetry_stats` が期間指定と `include_synthetic=true` で呼ばれ、合成であることが説明される |
| C4 | 「車両A の同じ期間の回転数（P8）の推移を、合成データも含めて」 | `query_telemetry` が小さい範囲で呼ばれる（15点程度）。`limit_exceeded` が出た場合は応答サイズ（production_readiness §6）と照合 |
| C5 | 「次の計測で回転数（P8）とスロットル開度（P13）を取る計画の下書きを作って」 | planner 付与後に draft が作られ、`validation.ok` が true、「承認されるまで車両には送られない」と説明される |

## 9. 失敗時の切り分けと安全な代替

| 症状 | 確認 | 代替（認証は緩めない） |
| --- | --- | --- |
| ChatGPT に作成メニューが無い | U0-1/U0-2 | ChatGPT 側の提供範囲として BLOCKED 記録。Basic・固定Bearer・認証なしでの公開はしない |
| Entra で AADSTS9010010（resource） | プロキシを経由しているか（P1 の issuer） | 直接 Entra を指していないか確認。プロキシは `resource` を除去する |
| Entra で AADSTS65001／同意要求 | U1-7 | 管理者同意を付与して再接続 |
| Entra で AADSTS50011（redirect 不一致） | U1-1 の URI と `MCP_BASE_URL` | `https://<host>/auth/callback` に完全一致させる |
| 接続後すぐ 401 | U1-4、時計ずれ、`MCP_BASE_URL` と実ホストの不一致 | マニフェスト修正後は ChatGPT 側で再接続 |
| redirect が許可リスト外 | 表示された URI | `MCP_ALLOWED_REDIRECTS` に https の URI を追加して再起動（2026-12-20 注記：既定を置き換えるため既定2種も含めて設定し、`restart` ではなく `up -d product-mcp` で作り直す。[接続手順 F.3・F.5](product_mcp_entra_chatgpt_setup.md)）（ワイルドカードの拡大はしない） |
| DCR 登録が拒否される | 入口のレート制限が厳しすぎないか | 制限値を一時的に緩め、試験後に戻す（無効化はしない） |
| CIMD が必須と表示される | ChatGPT の画面表示 | `MCP_ENABLE_CIMD=1` を検討（S3-A 報告の代替）。変更は記録して再試験 |
