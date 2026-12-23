# RomLogger 入口（nginx ＋ Cloudflare Tunnel）

製品 Compose（`compose.production.yaml`）とは独立した入口。要件は [production_readiness §5.1](../../docs/ops/production_readiness.md)。
**公開・トンネル作成・DNS 変更はオーナーの承認後**。それまでは nginx をローカル試験でのみ起動する。

## 構成

```
ChatGPT / 車載端末 ──HTTPS──▶ Cloudflare edge（TLS終端・CF-Connecting-IP を上書き）
        ▲ 外向き接続のみ
   cloudflared（host network、metrics 127.0.0.1:20241）
        │ http://127.0.0.1:18080（Host ヘッダーで振り分け）
   nginx（host network、127.0.0.1:18080 のみ listen）
        ├─ API ホスト: /api/agent/v1/ と /health → 127.0.0.1:18083（api-v1）
        └─ MCP ホスト: /.well-known/oauth-authorization-server, /.well-known/oauth-protected-resource/mcp,
                       /authorize, /token, /register(429制限), /auth/callback, /consent, /mcp, /healthz → 127.0.0.1:18090
```

- 未知の Host は 444（応答なしで切断）、各ホストの許可外パスは 404。DB・Docker socket・ADB・PoC は経路に無い。
- アクセスログは path-only（`$uri`、クエリ・ヘッダー・本文なし）を stdout へ、json-file で 10 MB×5 にローテーション。MCP ホストのエラーログは `crit` のみ（上流障害時のエラー行に OAuth の code/state を含むクエリが出るため）。
- `/register` は `CF-Connecting-IP` 単位で `1r/m`・burst 5。信頼するのは loopback（cloudflared）からのヘッダーだけ。ヘッダーが無ければ全件 127.0.0.1 の同じ枠（厳しい側）。
- `/mcp` はバッファリング無効、読み取り/送信タイムアウト 300 秒。応答サイズ（最大約 2.2 MB）の上限なし。
- `X-Forwarded-For` は `$remote_addr` で上書き（クライアント入力を連結しない）。#103 の `ROMLOGGER_TRUSTED_PROXIES` は 127.0.0.1 ではなく、api-v1 から見た接続元＝製品 Compose ネットワークの bridge gateway（`docker network inspect romlogger-prod_default` の Gateway）/32。ペアリングを有効化するときに設定する。

- 計測データの gzip 要求本文と、応答ヘッダー `Accept-Encoding: gzip`（[wire §4.6](../../docs/interfaces/server_agent_wire_v1.md)）は、この nginx 設定をそのまま通る（2026-12-23、nginx 1.24、合成データ）。設定の変更は不要。本番の Cloudflare 経由の結果は下の「gzip の通過確認」。

## ローカル試験（公開なし）

```bash
WORK=<作業用ディレクトリ> ROMLOGGER_DIR=<compose.production.yaml と .env.production のあるディレクトリ> \
COMPOSE_PROJECT_NAME=<製品の project 名> API_UPSTREAM_PORT=<api port> MCP_UPSTREAM_PORT=<mcp port> \
bash deploy/ingress/local_ingress_test.sh
```

nginx -t、loopback バインド、Host 別振り分け、未認証 401、許可外 404、`/register` 429、別IPの非制限、ストリーミング（初回バイトが即時・3 MiB 通過）、ローカル TLS スタブ経由の `check_ingress_log.sh`、偽装 `CF-Connecting-IP` の無効化（エッジ相当が上書き）、上流障害時のエラーログを確認する。TLS スタブはローカルの代用であり、**実入口の検査（公開前チェック #16）の代わりにはならない**。

## 本番起動（オーナー承認後）

1. 配備用 clone（固定 SHA、`umask 022` で clone。`077` だとコンテナの非 root ユーザーがコードを読めず起動しない）で：
   ```bash
   cd deploy/ingress
   cp .env.ingress.example .env.ingress && chmod 600 .env.ingress   # API_HOST / MCP_HOST を確定値に
   docker compose -f compose.ingress.yaml --env-file .env.ingress up -d nginx
   ```
2. Cloudflare（オーナー操作、画面名は 2026-12 時点の公式手順 [Create a tunnel (dashboard)](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/)）：Networking → Tunnels で **named tunnel（remotely-managed）を作成**。Routes タブで published application route を2つ（追加すると `<UUID>.cfargotunnel.com` への CNAME が自動作成される＝この時点で公開）：
   - `<API ホスト>` → Service `HTTP` `127.0.0.1:18080`
   - `<MCP ホスト>` → Service `HTTP` `127.0.0.1:18080`
   - それ以外は catch-all `http_status:404`（ダッシュボード既定）
   - ルートは**cloudflared 起動前**に確定する（起動＝公開）。VPS から Cloudflare への外向き 7844 が必要（受信ポートは開けない）。
   - 両ホストとも：キャッシュをバイパス（Cache Rule で「Bypass cache」）、Cloudflare Access／対話型 Challenge／Bot Fight Mode を**かけない**（ChatGPT と車載端末は非対話）。HTTP→HTTPS は、ゾーン全体の Always Use HTTPS ではなく、**この2ホストだけに一致する Redirect Rule（308、ホスト・パス・クエリを保持）**で行う（2026-12-20 の本番で採用・確認済み、PR #118。同じゾーンの他サービスに影響させないため）。Always Use HTTPS を使ってもよいが、ゾーン内の全ホストに効く点を確認してから選ぶ。
3. トークン：ダッシュボードに表示されるトークンを**VPS の端末で直接**ファイルへ書く（チャット・履歴・ログに出さない）：
   ```bash
   install -m 600 /dev/null <トークンファイル>
   read -rs T && printf '%s' "$T" > <トークンファイル> && unset T
   ```
   `.env.ingress` に `TUNNEL_TOKEN_FILE=<トークンファイル>`、`CLOUDFLARED_UID=$(id -u)`、`CLOUDFLARED_GID=$(id -g)` を書く。
4. 起動：`docker compose -f compose.ingress.yaml --env-file .env.ingress --profile tunnel up -d cloudflared`
5. 公開直後に [production_readiness §5](../../docs/ops/production_readiness.md) の #5〜#10・#16 を実 HTTPS 経路で確認（`check_ingress_log.sh` は nginx ログを `docker compose logs nginx` でファイルに取り、cloudflared のログも対象に含める）。偽装した `CF-Connecting-IP` を付けた `/register` 連打で 429 になること（エッジが上書きすること）も実経路で確認する。

### gzip の通過確認（#148、gzip 対応版の反映時に1回）

認証なしで確認でき、何も保存されない。`<API_HOST>` は公開ホスト名。

```bash
printf '{}' | gzip | curl -sS -D - -o - --data-binary @- \
  -H 'Content-Type: application/json' -H 'Content-Encoding: gzip' \
  https://<API_HOST>/api/agent/v1/telemetry/batches
```

- 期待値は `401` と応答ヘッダー `accept-encoding: gzip`。圧縮本文が壊れて届くと `400 INVALID_CONTENT_ENCODING` になる。
- ヘッダーがない場合、端末は非圧縮のまま動く（記録は失われない）。原因を調べるまで、gzip は「本番で未使用」と記録する。
- 続けて、合成端末の gzip バッチ1件が `200 committed` になることを確認する。
- gzip 対応版の Android（rc.4 以降）で記録し、2回目以降の送信が圧縮されることと、欠落がないことを確認する。圧縮の有無は Server と入口のログに残らないため、端末側で確認する。

結果（2026-12-23、本番 `38b9dcc`）：401 と `accept-encoding: gzip` は PASS、破損した gzip の 400 も確認。合成端末の圧縮バッチは、使える合成端末がなく NOT RUN。Android rc.4 での確認は PASS（下の表）。

Android rc.4（X10、実車、2026-12-23 JST）の計測3本。送信回数と送信量は端末の記録（Android の担当の報告）、件数は端末と本番 DB で一致した。送信はすべて 200。

| 計測 | 記録 | 送信回数 | 送信量（バイト） | 1回の最大（バイト） |
|---|---:|---:|---:|---:|
| 17:10:28〜17:14:36 | 13,631 | 122 | 868,029 | 68,584 |
| 17:16:48〜17:20:12 | 15,221 | 129 | 809,850 | 7,118 |
| 17:20:49〜17:24:14 | 15,257 | 129 | 810,742 | 7,015 |

- 圧縮の有無を直接示す記録は、端末にも Server にもない。1回平均約118件が最大約7 KB（1件約53バイト）で、非圧縮の JSON（1件約500バイト）では収まらないことから、圧縮されていると判断した。
- 1本目の最大 68,584 バイトは、Server の対応を確かめる前の1回目（契約どおり非圧縮）と推定する。
- 圧縮後は非圧縮の約10分の1と推定する。本番 DB に保存された JSON（1件平均約504文字）との比較で、同じ計測の圧縮前の送信量は測っていない。

### 実経路ゲートの判定（偽 PASS 防止）

`check_ingress_log.sh` は HTTP 応答があれば「到達」とみなすため、Cloudflare の Challenge・429・5xx・エッジのエラーページで止まっても exit 0 になりうる。実経路では次をすべて満たしたときだけ PASS とする（どれか欠ければ BLOCKED）：

1. `https://<MCPホスト>/healthz` が 200 で、本文が product-mcp のもの（Cloudflare の HTML ではない）。応答ヘッダーに `cf-mitigated` が無い。
2. 検査時間内の nginx アクセスログ（`docker compose -f compose.ingress.yaml --env-file .env.ingress logs --since 10m nginx`）に、MCP ホストの `/auth/callback`・`/authorize`・`/consent`・`/mcp`・`/token`・`/register` の各行がある＝全リクエストが nginx まで届いた。
3. 各パスの状態が製品側の拒否であること：`/auth/callback` は 400（合成 state は未知の transaction）、他は製品が返す 4xx（`/register` は 429 でないこと）。同じ合成リクエストをローカル（`http://127.0.0.1:18080` に Host ヘッダー付き）でも送り、状態コードが実経路と一致すること。Cloudflare 由来の 403/429/5xx が混じれば BLOCKED。
4. product-mcp ログに `IdP callback with invalid transaction ID: <redacted>` が出ており（callback が製品に届いた証拠）、マーカーが無い。cloudflared のログ（loglevel info）にもマーカーが無い。

ローカル試験（`local_ingress_test.sh`）の PASS は入口設定の確認であり、この実経路ゲートの代わりにはならない。

停止（公開を止める）：`docker compose -f compose.ingress.yaml --env-file .env.ingress --profile tunnel stop cloudflared`。トンネル自体の削除・DNS の削除はダッシュボードで行う。
