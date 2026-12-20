# 専用本番VPS 本番起動と実HTTPS経路の受入（合成データ限定）

[非公開構築の証跡](prod_vps_deployment_evidence.md) の続き。この文書の結果により、同文書の「状態」と P2 の Tunnel／実入口検査の NOT RUN は更新される（Tunnel 接続・実経路ゲート 1〜4 とも PASS）。実Entra・ChatGPT/Claude 接続受入（U3/U4、D1〜D6）はオーナー操作待ち。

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
| U3 ChatGPT 接続・Claude コネクタ・U4 付与・D1〜D6 | NOT RUN（オーナー操作待ち） |

秘密（Entra secret、内部鍵、Tunnel トークン、端末トークン）は表示・記録していない。ホスト名・ID・パスは本文書に書かない。
