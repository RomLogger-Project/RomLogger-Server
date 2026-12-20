# 専用本番VPS 非公開構築・受入の証跡（公開前）

| 項目 | 内容 |
| --- | --- |
| 指示書 | [2026-12-20_PROD_vps_deployment.md](../instructions/2026-12-20_PROD_vps_deployment.md)、追補 [2026-12-20_PROD_mcp_multi_client.md](../instructions/2026-12-20_PROD_mcp_multi_client.md)（§7） |
| 実施日 | 2026-12-20（JST） |
| 実行SHA | P1 全項目・P2：main `88a0154`（製品コードは `3442dc2`＝#106 と同一）。作業中に #103 が統合されたため、**main `a1733b2` で smoke・バックアップ/復元・再起動・ペアリング交換（入口経由）を再確認**（§2.5）。追補 §7 は `4432295`（`a1733b2` からの差分は指示書のみ）。配備用 clone は `4432295` |
| 実行場所 | オーナー選定の専用VPS（Remote Control セッション）。ホスト名・IP・ユーザー名・パスは本文書に記載しない |
| 方針 | オーナー指示により、この VPS を恒久 staging を挟まず本番として直接準備。初回接続受入のみ合成データ。公開承認ゲートは維持 |
| 状態 | **完成条件を満たす（非公開）。公開は BLOCKED**（#115・#117 のマージと、オーナー操作待ち）。レビュー対応は §8 |

## 0. 結果サマリー

| Phase | 項目 | 結果 |
| --- | --- | --- |
| P0 | VPS 現状確認 | PASS |
| P1 | 製品 Compose 隔離 smoke（起動・ロール・認可・取込・回転/失効） | PASS（19/19） |
| P1 | 小規模負荷測定 | PASS（S5-A と同等） |
| P1 | 暗号化バックアップ→別DB復元→比較→ロール再適用 | PASS（使い捨て age 鍵、age はコンテナで実行。ホストの age は未導入 → 本番の日次バックアップは BLOCKED） |
| P1 | 再起動・down/up 後の保持 | PASS |
| P2 | nginx 入口のローカル試験 | PASS（22項目） |
| P2 | `check_ingress_log.sh`（ローカルTLSスタブ経由） | `88a0154` で **FAIL**（product-mcp が無効 callback の `state` を出力、#112）→ 修正 #115＋#117 を合わせた tree で **PASS（exit 0）**（§8） |
| P2 | Cloudflare Tunnel 作成・connector 起動・DNS | NOT RUN（未承認。設定案と手順のみ） |
| P2 | 実入口での #16 検査・偽装 `CF-Connecting-IP` の実経路確認 | NOT RUN（公開承認後） |
| P3 | 運用引継ぎ・オーナー操作リスト | 作成（§5） |

## 1. P0 VPS 現状（読取りのみ）

| 項目 | 結果 |
| --- | --- |
| OS / Kernel | Ubuntu 24.04.5 LTS / 6.8 |
| CPU / RAM / Swap | 4 vCPU / 7.8 GiB / **なし**（必須ではない。§5 の任意作業） |
| ディスク | ext4 145 GB、使用 2.6 GB（開始時）→ 4.5 GB（イメージ・ビルドキャッシュ込み、作業後） |
| Docker / Compose | Engine 29.10.2 / Compose v5.8.1、daemon active |
| 権限 | 作業ユーザーは docker グループ所属・sudo はパスワード要（NOPASSWD なし）。Remote Control の systemd ユーザーサービス active、linger 有効、プロセスに docker グループ反映済み |
| 既存環境 | コンテナ・volume・独自 network なし（hello-world イメージのみ）。待受は SSH と systemd-resolved（loopback）のみ。競合なし |
| 未導入ツール | `age`、`nginx`、`cloudflared`、`psql`（nginx/cloudflared は公式コンテナで使用、psql は不要） |
| main / PR | #106 統合済み。開始時 #103 は未統合 → 作業中に統合（`a1733b2`）。本番 `.env.production` ではペアリング秘密は空（無効）のまま |

既存の残余リスク（[production_readiness §4.1](../ops/production_readiness.md)）：両実行ロールへの `v1_vehicles.created_at` 列 UPDATE、owner の SUPERUSER。**公開前にオーナー確認が必要**（§5 O-8）。

## 2. P1 隔離 smoke（合成データのみ）

条件：Compose project `rr-vps-smoke`、loopback 28083/28090（override で本番の 18083/18090 と分離）、使い捨ての DB/volume/鍵/トークン、Entra はダミー値（実接続なし）。既存の `scripts/s5a/lab_smoke.sh` を流用。固定 SHA の配備用 clone から起動。

再現：`S5A_WORK=<作業dir> S5A_PROJECT=rr-vps-smoke scripts/s5a/lab_smoke.sh up|check|load 10|backup|restart`

| 確認 | 結果 |
| --- | --- |
| 起動（ops/mcp-admin も build）→ health | PASS（約 76 秒、初回ビルド込み） |
| loopback のみ（28083/28090）、5432/8080/18083/18090 にホスト待受なし、PoC 8080 応答なし | PASS |
| サービスは `api-v1 db db-setup product-mcp` のみ | PASS |
| api-v1 env 許可リスト（変数名）、product-mcp に owner/app/PoC 秘密なし | PASS |
| DB ロール：api-v1=`romlogger_app`、product-mcp=`romlogger_mcp`、`db_roles check` ok、`migrate check` current | PASS |
| 実行 UID：api-v1 / product-mcp = 10001（非 root）、read-only rootfs、ログ 10m ローテーション | PASS |
| claim / 模擬配送フラグ false | PASS |
| 未認証 401（MCP・端末API）、誤トークン 401 | PASS |
| synthetic_client：profile/capability 登録、ECU+GNSS+IMU 3 batch ACK（各 8 件 inserted）、ACK 喪失再送は全件 duplicate | PASS |
| 別車両への書込み 403 | PASS |
| トークン回転（旧 401／新 200）、失効 401 | PASS |
| MCP 付与（合成 subject、mcp-admin） | PASS |
| ログに座標・トークン・`Bearer` なし | PASS |

既存 CI でカバー済み（production-compose / S5 受入）の項目を VPS 実機で再確認したもの。JWT 4秒依存（#108）は今回の範囲外の試験側課題。

### 2.1 負荷・容量（S5-A と同条件：ECU 5Hz×3、GNSS 1Hz×6、IMU 10Hz×6、10分相当 9,600 records）

| 指標 | VPS（今回） | S5-A Lab |
| --- | --- | --- |
| 取込 | 9,600 records / 118.8 s ≈ **81 rec/s**（実時間 16 rec/s の約5倍） | 93 rec/s |
| DB 増分 | +22.3 MB / 10分相当（→ **約 134 MB/記録1時間**） | +22.6 MB（約 135 MB/h） |
| 表別 | `v1_records` 12.3 MB、`v1_values` 10.0 MB | 12.6 / 10.0 MB |
| 待機メモリ | api-v1 42 MiB、db 27 MiB、product-mcp 86 MiB | 42 / 27〜30 / 86 MiB |
| 負荷時ピーク | api-v1 CPU 79%・43 MiB、db CPU 94%・36 MiB | 72% / 80% |
| pgdata volume | 105.7 MB | 106 MB |
| `pg_dump -Fc` / age 暗号化後 | 1.45 MB / 1.45 MB | 1.45 MB |
| イメージ | api/ops 313 MB、product-mcp 348 MB、postgres 435 MB | — |

単一車両の取込には 4 vCPU / 8 GiB で十分。145 GB ディスクは 1時間/日の記録で数年分（外挿、実ECU項目の増加で変動）。

### 2.2 暗号化バックアップ→復元（使い捨て age 鍵）

ホストに age が無く導入に sudo が要るため、**Ubuntu 24.04 の `age` パッケージ（1.1.1）を入れた使い捨てコンテナ**をラッパー経由で使用（`--network none`、作業ユーザー UID）。スクリプト本体は無改変。

| 確認 | 結果 |
| --- | --- |
| `AGE_RECIPIENT` 未設定は拒否、何も書かない | PASS |
| 暗号化取得 ×3、`KEEP=2` で古い世代を削除、平文・`.partial` なし、age 形式 | PASS |
| 復号はパイプ内のみで新規空DBへ `pg_restore --single-transaction` | PASS |
| 原本と復元先の表別件数＋md5 一致（`disposable_pg.py compare`） | PASS |
| `ROMLOGGER_TARGET_DB` で復元先の `migrate check`、`db-setup`（ロール再適用）、`db_roles check` | PASS |
| `romlogger_healthcheck.sh` が暗号化世代を数えて ok（平文フラグなし） | PASS |
| 平文モード（lab 経路）でも復元・比較・非空DBへの復元拒否 | PASS |
| 使い捨て復元DBの削除 | PASS |

### 2.3 再起動

restart → down → up 後に health OK、件数（records/values/mcp_subjects/active devices = 9624/48699/1/1）保持、`db_roles check` ok、端末トークン有効、確定済み記録の再送は duplicate のみ：PASS。

### 2.5 最新 main `a1733b2`（#103 統合後）での再確認

| 確認 | 結果 |
| --- | --- |
| `lab_smoke.sh check` | 18/19 PASS。1件 FAIL は api-v1 env 許可リストの**試験側の期待値が古い**（#103 で `ROMLOGGER_ENROLLMENT_SECRET`/`ROMLOGGER_TRUSTED_PROXIES`/`ROMLOGGER_ENROLLMENT_ALLOW_HTTP` が正規に追加）。compose どおりで製品の問題ではない（P3：`scripts/s5a/lab_smoke.sh` の期待値更新） |
| `migrate check`（0008）・`db_roles check`（#103 POLICY） | PASS |
| ペアリング交換：秘密鍵と `ROMLOGGER_TRUSTED_PROXIES=<製品 Compose の bridge gateway>/32` を使い捨て環境で設定。api-v1 ポートへ直接 HTTP → 403 `HTTPS_REQUIRED`、nginx 経由（クライアントが XFF を偽装しても nginx が上書き）→ 201、新トークンで 200、再利用 400、`status`=consumed | PASS |
| api-v1・nginx ログにコード/トークンなし | PASS（0件） |
| 平文 lab 経路のバックアップ→復元→比較→migrate check、restart→down/up 保持・`db_roles`・トークン有効・healthcheck | PASS（`lab_smoke.sh restart` の「再送は duplicate のみ」は、この再確認では事前の load を省いたため新規記録となり FAIL 表示。試験順序の問題で製品の問題ではない） |

注意：`ROMLOGGER_TRUSTED_PROXIES` は 127.0.0.1 ではなく、api-v1 から見た接続元＝**製品 Compose ネットワークの bridge gateway**（`docker network inspect romlogger-prod_default` の Gateway、/32）。この設定では、VPS 上のローカルプロセスが api-v1 のループバックポートへ `X-Forwarded-Proto: https` を付けて直接送ると HTTPS 判定を通る（確認済み：誤コードで 400）。外部からは到達できないため残余リスクとして記録（ローカル侵害が前提）。

### 2.4 発見事項（運用手順）

- 配備用 clone を `umask 077` で作るとファイルが 0600 になり、イメージ内の非 root ユーザー（10001）がコードを読めず `db-setup` が `PermissionError` で失敗する。**配備用 clone は `umask 022` で作成**（`.env.production` だけを 0600）。手順書に追記（deploy/ingress/README.md）。P3 相当、製品変更なし。

## 3. P2 入口（nginx ＋ Cloudflare Tunnel、非公開）

成果物：[deploy/ingress/](../../deploy/ingress/README.md)（`compose.ingress.yaml`、`nginx/`、`.env.ingress.example`、`local_ingress_test.sh`）。nginx 1.30.9・cloudflared 2026.12.2 の公式イメージをダイジェスト固定。cloudflared は profile `tunnel` で、通常の `up` では起動しない。

ローカル試験（ダミーホスト `api/mcp.example.invalid`、nginx 127.0.0.1:28080 → smoke の 28083/28090）：

| 確認 | 結果 |
| --- | --- |
| `nginx -t`、127.0.0.1 のみ listen | PASS |
| API ホスト：`/health` 200、`/api/agent/v1/*` 未認証 401、`/healthz`・`/mcp`・`/docs` 404 | PASS |
| MCP ホスト：`/healthz` 200、OAuth メタデータ 2種 200、`/mcp` 未認証 401、端末API・`/health` 404 | PASS |
| 未知 Host は 444（切断） | PASS |
| `/register`：同一クライアントは burst 後 429（201×6 → 429）、別 IP は非制限 | PASS |
| `/mcp` 非バッファ（初回バイト 0.002 s、5 s 間ストリーム、3 MiB 通過）、read timeout 300 s | PASS |
| エッジ相当（ローカルTLSスタブが `CF-Connecting-IP` を上書き）経由で偽装ヘッダーを付けても 429 | PASS（実 Cloudflare での確認は公開後） |
| 上流障害時、MCP ホストのエラーログにクエリが出ない（`crit`） | PASS（API ホストは `warn` でリクエスト行が出るが OAuth/トークン情報は扱わない） |
| nginx アクセスログは path-only、マーカー 0件 | PASS |
| `check_ingress_log.sh`（ローカルTLSスタブ、nginx＋product-mcp ログ） | **FAIL（exit 1）**：product-mcp（fastmcp 4.2.10 OAuthProxy）が `IdP callback with invalid transaction ID: <state>` を ERROR 出力。`code` は出ない。→ **#112**（製品側の最小修正を別PRで） |

これはローカル検査であり、公開前チェック #16 の実入口検査（実 HTTPS 経路、cloudflared ログも対象）は公開承認後に別途行う。

Cloudflare 側の設計（作成はしない）：remotely-managed の named tunnel、published application route を API/MCP の2つ（どちらも `http://127.0.0.1:18080`、nginx が Host で振り分け）、キャッシュバイパス、Access/Challenge/Bot Fight Mode を API/MCP に重ねない、トークンはオーナーが端末で 0600 ファイルへ直接書き `TUNNEL_TOKEN_FILE` で渡す、metrics は 127.0.0.1、loglevel info（debug はヘッダーを記録するため禁止）。外部 TLS は Cloudflare、ローカルは loopback HTTP。

## 4. 残したもの・削除したもの

- 削除：smoke project `rr-vps-smoke`（コンテナ・volume・ローカルビルドイメージ）、入口試験の project、TLS スタブ、使い捨て age イメージ、使い捨て鍵・トークン・バックアップ。
- 残置：公式ベースイメージ（postgres/nginx/cloudflared、本番で使用）、配備用 clone（固定 SHA `4432295`、`.env.production` は雛型のみ 0600：秘密は CHANGE_ME のまま、§7 の `MCP_ALLOWED_REDIRECTS`/`MCP_ENABLE_CIMD` は記入済み、ペアリング秘密は空）、オーナー管理領域のローカル報告と試験ログ（秘密なし）。本番 project `romlogger-prod` は**未起動**（実 Entra 値の入力待ち）。

## 5. オーナー操作リスト（まとめ）

[実Entra・ChatGPT受入シート](../ops/entra_chatgpt_acceptance_s5.md) の U0〜U4、D1〜D6 に接続する。秘密は AI に渡さず、VPS の端末で直接入力。

| # | 操作 | 担当 | 前提 |
| --- | --- | --- | --- |
| O-1 | 公開ホスト名を2つ決める（API 用・MCP 用、同一ゾーン）。Cloudflare に当該ドメインがあること | オーナー | — |
| O-2 | U0 事前確認（ChatGPT プラン・カスタム MCP 追加可否、Entra テナントと管理者権限、割当なし試験ユーザー） | オーナー | — |
| O-3 | ホストに `age` を導入：`sudo apt-get install -y age`。バックアップ用鍵は**VM 外**で `age-keygen` し、公開鍵（`age1…`）だけを VPS へ | オーナー（sudo） | — |
| O-4 | バックアップ・監視の systemd 登録（[production_readiness §7/§9](../ops/production_readiness.md) の unit を、配備パスに合わせて `/etc/systemd/system/` へ。`AGE_RECIPIENT` は公開鍵） | オーナー（sudo） | O-3、本番起動後 |
| O-5 | VM 外複製先（自宅 TrueNAS 候補）の接続方式・認証・保存先の指定 | オーナー | 指定後に設定 |
| O-6 | U1 Entra 単一テナントアプリ登録（redirect URI `https://<MCPホスト>/auth/callback`、スコープ `telemetry.read`/`plan.draft`、`requestedAccessTokenVersion=2`、割当必須・本人のみ、管理者同意） | オーナー | O-1 |
| O-7 | `.env.production` の CHANGE_ME を端末で入力（内部の乱数は `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` を各項目に、Entra 3値と `MCP_BASE_URL=https://<MCPホスト>`）。表示・貼付しない | オーナー | O-6 |
| O-8 | 残余リスクの確認（§4.1 の5点、§6 応答サイズ、#103 の `v1_devices` INSERT 付与） | オーナー | 公開前 |
| O-9 | **#112 の修正PRのマージ**（product-mcp の state ログ抑止）→ 入口ローカル試験の再実行で exit 0 | 開発（承認：オーナー） | 公開前必須 |
| O-10 | ingress PR（本PR）のマージ → 配備用 clone を新 SHA に更新 | オーナー | — |
| O-10b | Claude コネクタ追加（Claude の設定→コネクタ→カスタム、URL `https://<MCPホスト>/mcp`、OAuth は Automatic registration (DCR)）。ChatGPT と同じ受入シートで、合成データのみ | オーナー | O-12 後 |
| O-11 | 公開承認：Cloudflare で named tunnel 作成、routes 2つ、キャッシュバイパス、トークンを端末で 0600 ファイルへ | オーナー | O-1、O-9、O-10 |
| O-12 | 本番起動（`romlogger-prod`）→ 入口 nginx → cloudflared の順。公開前チェック #5〜#10・#16 を実経路で、合成データのみで実施 | オーナー＋Claude | O-7、O-11 |
| O-13 | U3 ChatGPT 接続・U4 付与と D1〜D6 判定（合成車両） | オーナー | O-12 |
| O-14 | 管理経路：SSH 鍵認証のみ・送信元制限／ufw 等（受信は SSH のみで足りる。Tunnel は外向き 7844） | オーナー（sudo） | 別承認、疎通確認必須 |
| O-15 | 任意：Swap 4 GiB | オーナー（sudo） | 任意 |
| O-16 | 実データ移行の判断（認証・セキュリティ・データ保全の受入後） | オーナー | D1〜D6 PASS |

運用開始前に、Remote Control の常駐（停止・必要時起動・権限）をオーナーと見直す（今回は変更していない）。

## 6. Issue への影響

- #70 / #72：実 Entra/ChatGPT 受入まで open のまま。
- #101 / #103：#103 は統合済み、VPS で交換API の入口経由動作を合成で確認（§2.5）。有効化（秘密鍵設定）は Android 実機結合と公開承認後。`ROMLOGGER_TRUSTED_PROXIES` は製品ネットワークの bridge gateway /32。
- #91：実位置を MCP に渡す前のゲート。今回は合成のみ。
- #112（新規）：product-mcp の state ログ出力。公開 BLOCKED 要因。

## 7. 追補：ChatGPT / Claude 共通 MCP

設定（Git 管理外 `.env.production`、配備用 clone の雛型に追記済み。値は秘密ではない）：

- `MCP_ALLOWED_REDIRECTS`＝ChatGPT の2つ（既定と同じ）＋ `https://claude.ai/api/mcp/auth_callback`（完全一致）。既定値を置換する設定のため ChatGPT 分も残す。
- `MCP_ENABLE_CIMD=false`。
- Entra の Web redirect URI は引き続き `https://<MCPホスト>/auth/callback` の1つだけ。ChatGPT/Claude の callback を Entra に登録しない。

非公開確認（`4432295` 相当、使い捨て smoke、模擬 DCR、実認証情報なし）：

| 確認 | 結果 |
| --- | --- |
| 設定ローダが3件を読み込み、CIMD off | PASS |
| DCR `/register` → `/authorize`：ChatGPT 固定 URL・ChatGPT ワイルドカード配下・Claude callback は 201 → 302（同意画面へ） | PASS |
| 拒否（400）：Claude callback の下位パス、claude.ai の別パス、無関係ドメイン、`chatgpt.com.evil.example`、http の Claude callback | PASS |
| 登録済みクライアントで無関係な redirect を `/authorize` に渡すと 400 | PASS |

観察：fastmcp の OAuthProxy は許可パターンを設定すると、DCR クライアントが**自分の登録した redirect 以外でも許可リスト内なら** `/authorize` に使えた（例：Claude callback で登録したクライアントが ChatGPT の redirect を指定しても同意画面へ進む）。レビューで RFC 9700 §2.1 との差として指摘 → #116 / PR #117 で登録済み URI との一致を必須化（§8）。

Claude の実接続は **NOT RUN**（公開・Entra 後、O-10b）。ChatGPT 側の MVP 公開ゲートは緩めていない。

## 8. レビュー対応と再検証（2026-12-20）

#112・#114 のレビュー（ChatGPT、オーナー投稿）への対応。外部公開はしていない。

| 指摘 | 対応 | 結果 |
| --- | --- | --- |
| #112 state のログ出力（公開前必須） | PR #115：fastmcp を改変せず、OAuthProxy ロガーの既知2メッセージの引数だけを `<redacted>` に置換。回帰試験追加（修正前 FAIL を再現） | `tests/product_mcp` PASS。VPS で callback の 400 は不変、ログは `ID: <redacted>`、マーカー 0件 |
| §7 登録済み redirect との一致（RFC 9700 §2.1） | #116 起票、PR #117：保存済み DCR クライアントに限り、許可パターン判定に加えて登録 URI との完全一致を必須化（fastmcp 既存関数を使用、OAuth 自作なし） | 模擬試験：ChatGPT 固定/ワイルドカード配下/Claude の正規 URI は同意画面へ、他クライアントの許可済み URI への差し替えは 400。VPS smoke でも同じ（Claude クライアント→ChatGPT 400、ChatGPT クライアント→Claude 400、自身 302） |
| 実経路ゲートの偽 PASS | `deploy/ingress/README.md` に判定条件を追記（nginx 到達・サービス側の期待した拒否応答・`<redacted>` 行の存在・Cloudflare 由来の 403/429/5xx を不可） | 実経路は公開承認後 |
| 運用 #11/#13/#14/#15、#91 | 未完のまま。初回公開は合成専用、実データ受入前に完了させる（§5） | — |
| owner の SUPERUSER・`created_at` 列 UPDATE | レビューは個人 MVP として許容を推奨（最終承認はオーナー、§5 O-8） | — |

再検証（VPS、#115＋#117 をローカルで合成した tree、使い捨て project・合成データのみ）：

| 確認 | 結果 |
| --- | --- |
| `lab_smoke.sh check` | 18 PASS、1件は §2.5 と同じ試験側の env 期待値（製品の問題ではない） |
| 入口ローカル試験（`check_ingress_log.sh` を含む全22項目） | **PASS**（log checker exit 0） |
| `tests/product_mcp`（PostgreSQL なし／あり） | PASS。PG ありでは `test_oauth_flow` の一部が間欠的に 401（`MCP_ACCESS_TOKEN_TTL=4` の既知 #108。main でも同条件の試験） |

確定した公開ホスト名は VPS 上の Git 管理外ファイル（`.env.production` の `MCP_BASE_URL`、入口の `.env.ingress`）だけに反映した。リポジトリの例はダミーのまま。本番スタック・入口・トンネルは未起動。
