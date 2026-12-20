# S5-A Lab 本番相当隔離 smoke — 証跡（2026-12-20）

| 項目 | 内容 |
| --- | --- |
| 指示書 | [docs/instructions/2026-12-20_S5_production_readiness.md](../instructions/2026-12-20_S5_production_readiness.md) §2 S5-A |
| 検証SHA | **`1b453dc`**（`sprint/server-s5-readiness`、PR #88 の main 統合後の最終 main を取込み済み）。本表の結果はすべてこの SHA。作業は当初 `f270932`（#88 統合前、台帳の起点 `96601fe` 以降の #97/#98/#99/#90 取込み済み）で開始し同じ手順を一度通したが（同結果、受入 31 passed）、統合後に `1b453dc` へ更新して全項目を再実施した |
| 実行場所 | 既存 Ubuntu Lab（4 vCPU / 15.6 GiB / ルート 62 GB）。Docker Compose v5.8.1、PostgreSQL 16（`postgres:16-alpine`） |
| 隔離 | Compose project `rr-s5a-smoke`（製品専用 `compose.production.yaml`＋使い捨て `.env.production`、[docs/ops/production_readiness.md](../ops/production_readiness.md) の手順）＋試験用の単独 PG16 コンテナ `rr-s5a-pg`／`rr-s5a-runner`（network `rr-s5a-net`）。**loopback のみ**（API `127.0.0.1:28083`、MCP `127.0.0.1:28090`。既定の 18083/18090 は他の検証と分けるため上書き）。DB は外部非公開。秘密は使い捨て乱数でスクラッチ領域に置き、コミットしていない |
| データ | 合成のみ（`source_kind=synthetic`、座標は 0°N 0°E 付近の架空値）。実車・実Android・実Entra・公開DNS/TLS・本番DBは使っていない |
| 既存環境 | 開始前に `docker ps`／`ss -ltnp`／`free`／`df` を記録。既存の別 Lab Compose（TLS proxy・DB）と ADB（loopback）のポート・volume・network には触れていない。終了時に自分の作成物のみ削除し、開始前と比較（§8） |

状態の語: PASS（本Labで実行し成功）／FAIL／NOT RUN／BLOCKED（外部要因・承認待ち）。

## 1. 結果サマリ

| # | 項目 | 手段 | 状態 |
| --- | --- | --- | --- |
| A1 | 受入試験一式（P1〜P12, C1〜C6, F1〜F8, S5 DBロール） | `pytest tests/acceptance`、`ACCEPTANCE_REQUIRED=1`、PG16＋pg_dump 16.16 | **PASS**（32 passed / 0 skipped、205 s） |
| A2 | 製品MCP（模擬OIDC・実FastMCP 4.2.10・PG16）: E2E、拒否（未認証/他車両/付与取消/期限切れ）、応答バイト | A1 に含む（`test_acceptance_s4_mcp.py`） | **PASS** |
| A3 | 製品専用起動: db → db-setup（migrate upgrade/check/db_roles apply）→ api-v1・product-mcp healthy | `compose.production.yaml` | **PASS** |
| A4 | 実バインドが loopback のみ、PoC サービス（api/mcp/proxy）が定義されない | `ss -ltn`、`compose config --services` | **PASS** |
| A5 | env 許可リスト: api-v1 は `DATABASE_URL` と claim 2フラグのみ、MCP鍵・Entra秘密・旧PoCトークンが渡らない | コンテナ内の環境変数名を列挙 | **PASS** |
| A6 | DBロール分離: api-v1=`romlogger_app`、product-mcp=`romlogger_mcp`、`db_roles check` ok、`migrate check` = `0007_mcp_authz` | ops profile | **PASS** |
| A7 | claim／模擬配送フラグが本番構成で `false` 固定 | コンテナ環境 | **PASS** |
| A8 | 未認証 MCP `initialize` → 401、未認証/誤トークンの端末API → 401 | curl | **PASS** |
| A9 | 合成client（HTTP）: profile×3・capability・ECU/GNSS/IMU 3 batch ACK（各8件）、ACK喪失再送 → 8件すべて duplicate、status 200 | `scripts/acceptance/synthetic_client.py` | **PASS** |
| A10 | 他車両: 車両Aの端末トークンで車両Bへ profile/batch → 403 | 同上 | **PASS** |
| A11 | ローテーション後の旧トークン 401・新トークン 200、失効後 401 | `product_v1.credentials` | **PASS** |
| A12 | api-v1/product-mcp のログに架空座標・端末トークン・`Bearer` が出ない | `compose logs` を grep（0件） | **PASS** |
| B1 | backup（`scripts/ops/romlogger_backup.sh`）→ 別DB `rl_restore` へ `pg_restore --single-transaction` → 表ごとの件数＋md5 一致 → 復元DBで `migrate check` | `disposable_pg.py digest/compare` | **PASS**（compare: PASS、9,624 records、dump 1.45 MB） |
| B2 | 非空DBへの再 restore は全体失敗し内容不変 | 同上 | **PASS**（exit 1、件数不変） |
| R1 | `restart api-v1 product-mcp` → `down`（volume保持）→ `up -d` 後、records/values/MCP subject/有効端末の件数一致 | psql | **PASS**（9624/48699/1/1 一致） |
| R2 | 再起動後も端末トークン有効、DBロール check ok、同じ record を再送 → 全件 duplicate（件数不変） | 同上 | **PASS** |
| R3 | ヘルスチェックスクリプト、ログローテーション設定（json-file 10m）、read-only rootfs | `romlogger_healthcheck.sh`、`docker inspect` | **PASS**（ポート上書きのため `API_URL`/`MCP_URL` を指定） |
| R4 | MCP の OAuth クライアント/セッションが再起動後も保持される（`product_mcp_store`） | — | **NOT RUN**（実IdPなし。Lab の Entra 値はダミー。保持は volume 構成のみ確認、模擬OIDCでの鍵変更挙動は既存試験） |
| M1 | CPU/RAM/ディスク・DB増分の実測と 1日/1か月概算 | §4 | **PASS**（測定条件付きの概算） |
| W1 | Android wire 契約照合（合成・静的） | §5 | **PASS**（差分表作成。P1候補1件・P2 2件は Android 側） |
| W2 | 実機（Android）から LAN 専用 HTTPS で送信・ACK/再送/位置送信設定 | — | **NOT RUN**（実機・LAN HTTPS 入口が未準備、位置送信トグル未統合 §5） |
| T1 | HTTPS 入口・`/register` レート制限・OAuth redirect/scope の実入口検証 | — | **NOT RUN**（TLS 入口は本番VM選定後。S5-B 手順に従う。公開は BLOCKED のまま） |
| T2 | 実Entra/ChatGPT 接続 | — | **BLOCKED**（公開承認待ち、S5-C） |
| T3 | 単体・結合試験（`tests/` のうち acceptance/e2e 以外） | §6 | **FAIL 3件（試験側のタイミング依存、製品不具合ではない）**／189 passed |

P0/P1: Server 側には無し。Android 側の P1 候補（位置送信トグル未統合）は §5。

## 2. 再現手順（Lab、使い捨て）

S5-A 専用の [`scripts/s5a/lab_smoke.sh`](../../scripts/s5a/lab_smoke.sh) にまとめた（共有の compose・env例・README は変更していない）。秘密は使い捨て乱数を `$S5A_WORK/rldir/.env.production`（リポジトリ外、umask 077）に生成し、ポートは `$S5A_WORK` に生成する override で 127.0.0.1:28083/28090 に変える。出力は状態コード・件数・サイズのみ。

```bash
export S5A_WORK=/path/outside/repo
scripts/s5a/lab_smoke.sh up        # ops profile も含めてビルド → 起動 → healthy 待ち
scripts/s5a/lab_smoke.sh check     # A3〜A12
scripts/s5a/lab_smoke.sh load 10   # §4（scripts/s5a/lab_load.py で10分相当の合成負荷）
scripts/s5a/lab_smoke.sh backup    # B1〜B2
scripts/s5a/lab_smoke.sh restart   # R1〜R3
scripts/s5a/lab_smoke.sh down      # この project の container/volume/ローカルimage のみ削除
```

注意: `docker compose up --build` は profile `ops` のイメージを再ビルドしない。コードを更新した後に古い `ops` イメージで `db_roles check` を実行すると、旧ポリシーとの比較で `mismatch` を誤報する（本作業で一度発生。`--profile ops build` で解消）。本番でも更新時は `--profile ops build` を併せて行う（runbook への追記候補、S5-B 所有）。

受入試験は Lab に PG16 クライアントが無いため、`postgres:16-alpine` 上の venv（Python 3.14.11、fastmcp 4.2.10 / mcp 2.4.0 / psycopg 3.3.10 / pytest 9.2.0）から使い捨て PG16 へ接続して実行した。`tests/product_mcp` は `python:3.12-slim` でも実行し、同じ結果（§6）。

## 3. 開始前の状態（要約）

- 既存コンテナ: 別 Lab の TLS proxy と PostgreSQL（稼働中）、同 API/migrate（停止済み）。既存 volume 2・network 1。
- 待受: SSH、別 Lab の TLS proxy（host-only 側）、ADB（loopback 5037）、Gradle/Java デーモン（loopback 高位ポート）。18083/18090/28083/28090 は空き。
- メモリ 15.6 GiB 中 使用約 3.0 GiB、ルート 62 GB 中 13 GB 使用。

## 4. リソース・容量の実測

### 4.1 測定条件

- 合成プロファイル（1 run・1端末）: **ECU 5 Hz × 3項目、GNSS 1 Hz × 6項目、IMU 10 Hz × 6項目** = 960 records/分、4,860 値/分。
- 5秒分（80 records）を1 batch とし、10分相当（120 batch、9,600 records、48,600 値）を単一クライアントで逐次送信。`1b453dc` で実施（`f270932` でも同条件で1回実施し、差は ±2%）。
- 値は合成で単調（実データより圧縮されやすい）。DB サイズは `pg_database_size` を CHECKPOINT 後に取得。

### 4.2 結果

| 指標 | 値 |
| --- | --- |
| 待機時メモリ | api-v1 約 42 MiB、db 約 27〜30 MiB、product-mcp 約 86 MiB（計 約 0.16 GiB） |
| 負荷時ピーク（`docker stats` 2秒間隔） | api-v1 CPU 72%・43 MiB、db CPU 80%・53 MiB、product-mcp CPU 53%・96 MiB（MCP へのリクエストは無し。15秒ごとの healthcheck が python を起動する瞬間と重なったサンプル。待機時は 0.4%） |
| 取込スループット | 9,600 records / 104 s ≈ **93 records/s**（本プロファイルの実時間 16 records/s の約5.8倍、単一逐次クライアント・ACK待ち。`f270932` 時は 62 records/s で、Lab 上の他負荷により変動） |
| DB サイズ増分 | 9.12 MB → 31.72 MB、**+22.6 MB / 10分相当** |
| 表別（索引込み / うち索引） | `v1_records` 12.6 MB / 3.4 MB（約 1.32 KB/record）、`v1_values` 10.0 MB / 6.7 MB（約 206 B/値） |
| PG volume | 初期化直後 約 49 MB → 106 MB（WAL を含む） |
| バックアップ（`pg_dump -Fc`） | 9,624 records の DB で **1.45 MB**（DBサイズの約 6.5%） |

### 4.3 概算（外挿。過信しない）

DB 増分 ≈ records × 1.3 KB ＋ 値 × 0.21 KB（索引込み）。本プロファイルでは **約 135 MB / 記録1時間**。

| 利用 | 1日 | 1か月（30日） |
| --- | --- | --- |
| 1時間/日 記録 | 約 0.14 GB | 約 4.1 GB |
| 2時間/日 記録 | 約 0.27 GB | 約 8.1 GB |
| ECU を 20項目に増やした場合（1時間/日） | 約 0.17 GB | 約 5.0 GB |

- 推奨構成の SSD 100 GiB では、1時間/日で概ね1年以上の余裕（OS・イメージ・WAL・バックアップ7世代を除く）。自動削除は実装しない方針のまま、ディスク残量監視（`romlogger_healthcheck.sh`）で判断する。
- バックアップは合成データで DB の約 6.5% だが、実データは値のばらつきが大きく圧縮率は下がる見込み。初回の実データで再測定する。
- CPU は取込中に api-v1 と db がそれぞれ約1コア。推奨 4 vCPU / 8 GiB で単一車両の取込には十分な余裕がある（MCP の大きな query と重なった場合は未測定）。

## 5. Android wire 契約照合（静的・参照のみ）

- Android 側: `RomLogger_AndroidApp` の最新統合 `origin/sprint/s3-android-hardware` @ `2e5311b`（S2 `887654a` を含む）。S3 task ブランチ（GNSS送信トグル・OpenPort・実Server試験）は未統合。
- Server 側: 本ブランチ（wire v1.2.0、`agent_api_v1.openapi.json` 1.2.0-draft、`product_v1/api.py`・`store.py`・`sensors.py`・`commands.py`）。

| 項目 | Android（2e5311b） | Server 契約 | 判定 | 影響度・メモ |
| --- | --- | --- | --- | --- |
| URI・メソッド | `/api/agent/v1`、PUT profile-revisions、POST telemetry/batches・status・claim・report・reconcile | wire v1、`api.py` | 一致 | — |
| capability-snapshots | 未実装 | `PUT /capability-snapshots/{id}` | 未実装 | P3（計測計画の項目選択に使う。後続） |
| 認証 | `Bearer`、トークン 0x21–0x7E・512文字以下、origin 結合 | sha256 照合・失効確認・512以下 | 一致 | — |
| 端末登録 | device/vehicle UUID とトークンを手入力 | 管理CLI `product_v1.admin` で発行。enrollment API なし | 一致（両側手動） | ペアリング設計は別指示書 |
| profile 本文 | ECU は `sensor_kind` 省略、GNSS/IMU は `gnss`/`imu` | params 1〜200、unit≤32、extra 禁止 | 一致 | Android に params≤200 の事前検査なし（P3） |
| batch 封筒・上限 | protocol_version=1、1 batch=1 run、128件・256 KiB | 128件・512 KiB | 一致 | Android の方が厳しい |
| record_id／batch_id | record_id 不変、batch_id は送信ごと新規 | 同じ | 一致 | — |
| observation 形状 | kind/record_id/segment_id/captured_at(RFC3339 ms)/source_kind/sequence/profile_revision_id/values | values 1〜200・有限数・TZ 必須 | 一致 | captured_at 書式は関数名・既存試験からの推定 |
| source_kind | ECU→`ecu`、GNSS/IMU→`device_sensor`、合成→`synthetic` | 同じ | 一致 | 実測と合成の区別は保たれる |
| GNSS/IMU 項目・単位・範囲 | 9＋6項目、範囲外は送信前に隔離 | `sensors.py` | 一致 | — |
| 欠測 | 非有限値は value から除き missing イベント化（ゼロ置換なし） | 同じ | 一致 | ECU 値の有限性再検査なし（実ECUソース統合時に確認、P2） |
| ACK 判定 | 200＋`committed`＋batch_id 一致＋件数一致のみ ACK、5xx・不明は未ACKで再送 | duplicate は 200 で計上 | 一致 | — |
| 409 | RECORD_ID/SEQUENCE_CONFLICT（record_id 付き）は隔離。その他の 409 は backoff 再試行 | PROFILE_SCOPE/RUN_CONFLICT/SEGMENT_* は record_id なしの恒久エラー | **差分** | **P2**（Android）: 恒久 409 で当該 run の送信が止まり続ける（データは消えない） |
| 422／413 | 再登録・二分探索・上限半減・単件隔離 | issues.loc／details.record_id／413 | 一致 | — |
| 401/403 | テレメトリは同一資格情報の間ブロック。status（10秒）・claim（30秒）は送り続ける | wire: 自動連打を抑制 | 一部差分 | P3（Android） |
| 426/429/503 | 426 停止、429/503 は Retry-After または指数 backoff | 503 は Retry-After なし | 一致 | — |
| 位置送信設定 | **統合SHAに無い**（GNSS 観測は既定で送信対象）。トグルは未統合の task ブランチ | Server 側に設定なし（端末側責務） | **未実装** | **P1候補**（Android）: 実位置の送信試験はトグル統合後 |
| claim/reconcile | 本番配線で常時有効（claim 30秒）。plan 適用は無効、`suspend_ai_changes` は有効 | Server は `ROMLOGGER_ENABLE_COMMAND_CLAIM` 既定 false（本番 compose は固定 false、A7） | **差分** | **P2**（Android）: 端末側の無効スイッチなし。Server 側で固定無効のため現構成では配送されない |
| lease 形状 | `measurement_plan` なし（寛容デコードで無視） | v1.2 の任意項目 | 差分（無害） | P3 |
| TLS/base URL | https 必須（http は loopback のみ）、システム CA、リダイレクト非追従 | wire v1 | 一致 | LAN 自己署名 Server へは CA 導入か adb reverse が必要（W2 の準備事項） |

Server の wire 契約を変更する必要のある差分は無い。上記 P1候補/P2 は Android 側の課題（Android 担当へ連携。本PRでは Android を変更しない）。

## 6. 単体・結合試験

`tests/`（acceptance・e2e を除く）を `1b453dc`・使い捨て PG16 で実行: **189 passed / 3 failed**。

| 失敗 | 原因 | 判定 |
| --- | --- | --- |
| `tests/product_mcp/test_oauth_flow.py::test_request_body_cannot_claim_identity`／`test_plan_draft_and_status`／`test_unsupported_and_limits` | module scope の `srv` が `MCP_ACCESS_TOKEN_TTL=4`（秒）で、module scope の `alice` トークンを後続試験でも使う。直前の `test_vehicle_scope_and_roles` が Lab では 3.9 s かかり（4人分の OAuth 認可）、`alice` のトークンが期限切れ → 401。3件だけを単独実行すると 3 passed。Python 3.12 でも同様に再現し、Lab の速度で通ったり落ちたりする（3.12 で一度 50 passed） | **試験のタイミング依存（P3）**。製品の挙動としては「期限切れアクセストークンは 401」で正しい。CI（高速ランナー）では通っている。修正案: 該当試験で `alice` を都度取得するか、この module だけ TTL を延ばす（期限切れ試験は別途あり）。本PRでは試験を変更しない（Issue 化を推奨） |

## 7. 判明した事項

- Server 製品コード側に P0/P1 なし（P1 のバックアップ暗号化必須化はレビュー済み指摘として別対応）。
- 運用メモ: `romlogger_backup.sh`／`romlogger_healthcheck.sh` は `compose.production.yaml` の `name: romlogger-prod` を使うため、別 project 名で試す場合は `COMPOSE_PROJECT_NAME`、ポートを変えた場合は `API_URL`/`MCP_URL` を指定する（既存の環境変数で対応でき、修正不要）。
- 観測: 取込負荷中に product-mcp の CPU が1サンプルだけ 41〜53% を示した（待機時 0.4%、連続サンプルでも 0.4% 前後）。MCP へのリクエストは無く、healthcheck（15秒ごとに `python -c` を起動）と重なったサンプルと判断。対応不要。
- オーナーのレビュー指摘（P1: バックアップ暗号化の必須化）は本 smoke でも確認: `AGE_RECIPIENT` 未設定で平文 dump が `backup ok` になる（`1b453dc`）。修正は別タスク（S5-B 系）で、本PRでは変更しない。
- `compose up --build` が ops profile のイメージを再ビルドしない点（§2 注意）。
- 既存の P2 候補（`/health` が DB 到達・schema 版を返さない、MCP 応答の二重送出で約2.1倍）は acceptance_s4 §4 のとおりで、本 smoke でも変化なし。

## 8. 後片付けと開始前との比較

削除したもの（自分の作成物のみ）: Compose project `rr-s5a-smoke` のコンテナ・volume（pgdata・product_mcp_store）・network・ローカルビルドイメージ、試験用コンテナ `rr-s5a-pg`／`rr-s5a-runner`／`rr-s5a-runner312` とその匿名 volume 2個（作成時刻で自分のものと確認）、network `rr-s5a-net`、取得した `python:3.12-slim` イメージ、スクラッチの使い捨て秘密・dump・端末情報。

| 項目 | 開始前 | 終了後 |
| --- | --- | --- |
| コンテナ | 別 Lab の4個（TLS proxy・DB 稼働、API・migrate 停止） | 同じ4個（別 Lab の API は他の作業で再起動されていた。本作業では触れていない） |
| volume / network | 別 Lab の volume 2・network 1 ＋既定 | 同じ |
| 待受ポート | SSH、別 Lab TLS proxy、ADB（loopback）、Gradle/Java（loopback） | 同じ（ADB・Gradle は他の作業で再起動され PID のみ変化）。28083/28090 は解放済み |
| メモリ使用 / ルート使用 | 約 3.0 GiB / 13 GB | 約 1.7 GiB / 14 GB（clone とビルドキャッシュ分。clone は `~/git/s5-lab-smoke` に残す） |
