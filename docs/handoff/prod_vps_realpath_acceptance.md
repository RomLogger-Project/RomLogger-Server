# 専用本番VPS 本番起動と実HTTPS経路の受入（合成データ限定）

[非公開構築の証跡](prod_vps_deployment_evidence.md) の続き。この文書の結果により、同文書の「状態」と P2 の Tunnel／実入口検査の NOT RUN は更新される（Tunnel 接続・実経路ゲート 1〜4 とも PASS）。実Entra・ChatGPT/Claude 接続受入は下記「接続受入」のとおり（個人利用のためオーナー判断で D2 省略・D3 は自動試験で代替）。**サーバー側の構築・受入を完了と判定**（2026-12-20）。

## 本番起動と実HTTPS経路の受入（2026-12-20、合成データ限定の公開試験）

オーナーが Entra 登録・秘密入力（内部乱数6項目はオーナー承認のもと値を表示せず生成）・age 導入・Tunnel 作成とトークン保存・公開ルート2件・2ホスト限定のキャッシュバイパスと HTTPS リダイレクト（308）・Bot Fight Mode OFF を実施し、合成データ限定の公開試験を承認した。配備用 clone は `eeae034`。

| 確認 | 結果 |
| --- | --- |
| 本番スタック（db / db-setup / api-v1 / product-mcp）起動、`db_roles check` 問題なし、`migrate check` current（0008） | PASS |
| ホスト待受は 127.0.0.1 の 18080（nginx）・18083・18090 のみ | PASS |
| cloudflared（profile `tunnel`）：Cloudflare への接続 4本、`/ready` 200、ERR 0件、ログにトークンなし | PASS（警告：ICMP proxy 無効、UDP 受信バッファ不足。いずれも動作に影響なし。バッファ拡大は sudo の sysctl が要るため未変更） |
| 実経路ゲート1：MCP `/healthz`・API `/health` が製品の 200、`cf-mitigated` なし、`cf-cache-status: DYNAMIC` | PASS |
| 実経路ゲート2：nginx アクセスログに MCP の `/healthz`・`/auth/callback`・`/authorize`・`/consent`・`/mcp`・`/token`・`/register` | PASS |
| 実経路ゲート3：状態コードが実経路とローカルで一致（callback 400・authorize 400・consent 400・mcp 405・token 401・register 400）、Cloudflare 由来の 403/429/5xx なし | PASS |
| 実経路ゲート4：product-mcp に `ID: <redacted>`、`check_ingress_log.sh`（nginx・cloudflared・product-mcp）exit 0 | PASS |
| 未認証：API 端末 API 401、MCP `POST /mcp` 401、担当外パス 404 | PASS |
| 偽装 `CF-Connecting-IP` → Cloudflare が 403（error 1000）。偽装 `X-Forwarded-For` でも `/register` は burst 後 429 | PASS |
| HTTP→HTTPS：両ホストで GET・POST とも 308、同一ホスト・パス・クエリ保持。HTTPS 側の応答は不変、http の POST `/mcp` を追従すると 401（1回リダイレクト） | PASS（初回は `http://` が 200 で提供されていた → 2ホスト限定 Redirect Rule で解消） |
| U2 外部確認 P1〜P5（issuer・S256・DCR・`iss` パラメータ・CIMD なし／`POST /mcp` 401／`WWW-Authenticate` の `resource_metadata`／PRM の resource とスコープ／`/healthz`） | PASS |
| U2-4 合成データ：車両A（合成24件＋再送は全件 duplicate、送信後に端末トークン失効）、車両B（付与しない）、非合成観測 0件 | PASS |
| U3 ChatGPT 接続・Claude コネクタ・U4 付与・D1〜D6 | 下記「接続受入」 |

秘密（Entra secret、内部鍵、Tunnel トークン、端末トークン）は表示・記録していない。ホスト名・ID・パスは本文書に書かない。

## 接続受入（実Entra・ChatGPT・Claude、合成データのみ）

オーナー判断（個人利用）で受入を簡素化した。省略した本番試験は PASS に数えない。時刻は JST。

| # | 内容 | 結果 | 証跡メモ |
| --- | --- | --- | --- |
| 前提 | 初回トークン交換で AADSTS7000215（client secret 不一致）→ オーナーが secret を更新、product-mcp のみ再作成（コンテナ内の値がファイルと一致することをハッシュで確認）。client credentials で Entra がトークンを発行することを確認（即破棄） | 解消 | 17:59 以降、プロキシ→Entra のトークン交換 200 |
| D0 | ChatGPT 接続、`get_my_access` 応答。subject（issuer と oid を連結した形式）はオーナーが VPS 上のファイルに保存し、チャット・リポジトリには出していない | PASS | 18:03 に subject 登録、reader と合成車両A を付与（planner なし） |
| D1 | `list_vehicles` は車両Aのみ、車両Aの値に単位・時刻・stale・synthetic、未付与の車両Bは `not_found` | PASS（ChatGPT、オーナー確認） | — |
| D2 | 割り当てのないユーザーの拒否（AADSTS50105） | **NOT RUN**（オーナー判断で省略） | 「割り当てが必要」設定の実確認は未実施 |
| D3 | subject 無効化の即時反映 | **NOT RUN（自動試験で代替）** | `tests/product_mcp/test_authz_pg.py::test_mcp_follows_grant_changes_immediately`（同一トークンで disable → 次の呼び出しで `forbidden`、enable で復帰）。同日 VPS 上の PG ありの実行で PASS |
| D4 | U4 から1時間以上後、同じチャットで再サインインなしに `list_vehicles` | PASS | 19:05 に `POST /token` 200 → プロキシが Entra でトークン更新（200）→「Issued new FastMCP tokens (rotated refresh)」→ `POST /mcp` 200。refresh が使われたことをサーバーログで確認 |
| D5 | product-mcp のみ再起動（18:05）後、再サインインなしに `list_vehicles` | PASS | 車両A が返った |
| D6 | planner なしで `submit_plan_draft` → `forbidden` | PASS（ChatGPT、オーナー確認） | — |
| Claude | Claude コネクタで車両Aの状態を合成データ込みで取得 | PASS | 合成のみ・stale・単位付き。合成を除くと空。位置は 0° 付近の架空値 |

判定：実施した項目に重大な問題なし。D2 が NOT RUN、D3 が自動試験による代替のため、#70 は受入シートの規定どおり「条件付き」とし、完全な PASS とはしない。実車データ・実位置の投入は別承認（#91 のゲートを維持）。

観察（別 Issue 候補、今回は変更しない）：`mcp-admin show` は `--actor` を省くと、コンテナに uid 10001 の passwd エントリが無いため `getpwuid` で失敗する。`list_vehicles` の `last_received_at` は合成データしか無い車両では null（既定で合成を除外する仕様と整合）。

## ペアリング（#101/#103）の本番有効化（Android 本番結合の準備）

オーナー承認のもと、`ROMLOGGER_ENROLLMENT_SECRET`（値を表示せず生成、48 バイト相当の URL-safe）と `ROMLOGGER_TRUSTED_PROXIES`（製品 Compose ネットワークの bridge gateway /32）を設定し、api-v1 のみ再作成した（DB・Tunnel は変更なし）。合成車両A で確認。

| 確認 | 結果 |
| --- | --- |
| api-v1 healthy、実経路 `/health` 200 | PASS |
| 管理 CLI でコード発行（8桁、期限 5分） | PASS |
| api-v1 ポートへ直接 HTTP で交換 → 403 `HTTPS_REQUIRED` | PASS |
| 実 HTTPS 経路で交換 → 201（device_id・vehicle_id・トークン。vehicle は発行時の車両と一致）、新トークンで端末 API 200 | PASS |
| 同じコードの再利用 → 400 `ENROLLMENT_CODE_REJECTED`、コード状態 consumed | PASS |
| 試験で発行した端末トークンは直後に失効、試行カウンタはリセット | 実施 |
| api-v1・nginx ログにコード・トークンなし | PASS（0件） |

観察：Cloudflare 側で User-Agent `Python-urllib/*` の要求が 403 になる（両ホスト）。`okhttp`・`Dalvik`・`Ktor`・`Java`・curl・UA なしは通る。Android（okhttp/Dalvik）には影響しない見込み。実車両の登録・実データ投入は別承認。
