# HTTPS 入口の例：Cloudflare Tunnel（任意で Access を外側に追加、例・未適用）

> **この手順は例です。Cloudflare アカウント・DNS・Tunnel・Access には何も設定していません。本番の設定と公開はオーナーの別承認が必要です。** 背景と出典は [../research/cloudflare_access.md](../research/cloudflare_access.md)。

W6（#140）以降、Web Console は **アプリ自身のログインを常に要求** します（[web_auth_v1](../../../docs/interfaces/web_auth_v1.md)、運用は [operations.md](operations.md) §7）。Cloudflare Tunnel は選べる HTTPS 入口の 1 つで、nginx や Caddy など別の入口でも構いません。Cloudflare Access は **任意の外側の追加層** で、使っても使わなくてもアプリのログインは省略されません。管理 API は Access に関与せず、Web が署名する owner assertion で認証します（[admin-boundary.md](../admin-boundary.md)）。

| | A. 単独開発 | B. 統合本番 |
| --- | --- | --- |
| Compose | `webconsole/compose.yaml`（`.env`） | リポジトリ直下 `compose.production.yaml` ＋ `compose.webconsole.yaml`（`.env.production`） |
| Web の待受 | `127.0.0.1:8090` | `127.0.0.1:18091` |
| 導入手順 | [operations.md](operations.md) §2 | [operations.md](operations.md) §6（#139 からは §6.6） |

## 共通の方針

- Web Console 専用のホスト名（例 `web.example.invalid`）を 1 つ用意し、**既存の API / MCP ホストの route・Access 設定は変更しない**（[deploy/ingress/README.md](../../../deploy/ingress/README.md)）。
- オリジン（web コンテナ）は `127.0.0.1` だけで待ち受け、入口（cloudflared）からだけ到達させる。ポート開放・公開 IP の DNS レコードは作らない。
- 公開する前に最初の owner を作り（[operations.md](operations.md) §7.1）、loopback でログインを確認しておく。
- `.env.production` に `WEB_PUBLIC_ORIGIN=https://<web host>` を設定する（POST の Origin 検査）。OIDC を使うなら redirect URI も同じホスト（§7.4）。

## B. 統合本番（overlay、127.0.0.1:18091）

前提：[operations.md](operations.md) §6.4 または §6.6 まで（Web の起動、owner 作成、loopback でのログイン確認）が終わっていること。本番 VPS の cloudflared は既存の入口（`deploy/ingress/compose.ingress.yaml`、host network、remotely-managed tunnel）を使います。

1. **（任意）Access アプリケーション**：外側の層を足す場合だけ、Zero Trust → Access controls → Applications → Self-hosted でホスト `<web host>`、パス `/*`、Allow ポリシー（例：owner のアドレス 1 件）。AUD タグとチームドメインを控え、`.env.production` に `WEB_ACCESS_TEAM_DOMAIN=https://<team>.cloudflareaccess.com`／`WEB_ACCESS_AUD=<AUD>` を設定して `up -d --no-deps web`（Web が全リクエストで JWT を再検証。オリジンへの JWT なしの `/api/health` も 403 になる）。OIDC SSO を使う場合、IdP からの戻り `/api/auth/oidc/callback` も Access の対象になるので、ブラウザが Access でログイン済みであることが前提。
2. **route より先に、このホストだけの HTTPS・キャッシュ設定**：route を作るとすぐ公開になるため、その前に Cache Rule でホスト `<web host>` を Bypass cache（アプリも `Cache-Control: no-store`）、HTTP→HTTPS はこのホストだけの Redirect Rule（308）を作っておく（ルールはホスト名の一致で効くので DNS レコードより先に作れる）。
3. **Tunnel の published application route を 1 つ追加**（Networking → Tunnels → 既存 tunnel → Routes）：`<web host>` → Service `HTTP` `127.0.0.1:18091`。Access を使う場合は Origin の設定で Protect with Access を有効にする。既存の API／MCP ホストの route は触らない。route の追加で CNAME が作られ、この時点で公開になる。直後に `http://<web host>/` が `https://` へ 308 で転送され、応答に `cf-cache-status: HIT` が出ないことを実経路で確かめる（違えば route を無効化して 2 を直す）。
4. **確認**（実経路）：
   - `https://<web host>/` でアプリのログイン画面が出る（Access を使う場合はその前に Access のログイン）。未ログインで `https://<web host>/api/status` が 401（Access 使用時は Access で止まる）。
   - owner でログインして画面が表示され、`/api/status` の `contract.code=ok`、`auth.mode`、管理を使うなら `admin=ok`。viewer では管理メニューが出ない。
   - オリジンのポート 18091 が外部から到達できない。
   - 既存の API ホスト（端末の取り込み）と MCP ホスト（ChatGPT／Claude コネクタ）が従来どおり動く。

### 止める・戻すとき

- **W6 以前（アプリのログインなし）の Web イメージに戻す前に、この route を無効化または削除**し、`https://<web host>/` に外部から届かないことを実経路で確認する（Access があってもそれだけに頼らない）。API／MCP ホストの route は残す。旧 Web は loopback（`127.0.0.1:18091`）の閲覧だけで使う（[operations.md](operations.md) §6.6 のロールバック）。
- 再公開は W6 の Web に戻し、loopback で未ログインの `/api/status` が 401 になることを確かめてから、上の 2 → 3 → 4 の順で行う。

## A. 単独開発（127.0.0.1:8090、本番では使わない）

試験用の別ホスト名で Tunnel を試す場合だけの例です。

```yaml
# 例（設定ファイル型の cloudflared）。適用していない。access: は Access を使う場合だけ。
ingress:
  - hostname: test-web.example.invalid
    service: http://127.0.0.1:8090
    originRequest:
      access:
        required: true
        teamName: <team>
        audTag: [<AUD>]
  - service: http_status:404
```

`webconsole/.env` に `WEB_PUBLIC_ORIGIN=https://test-web.example.invalid`（Access も試すなら `WEB_ACCESS_TEAM_DOMAIN`／`WEB_ACCESS_AUD`）を設定して `docker compose up -d`。

## やらないこと

- owner 作成・ログイン確認の前にホスト名を公開しない。
- W6 以前の Web イメージを入口につながったまま動かさない。
- 既存 API / MCP ホストの Access・Tunnel・nginx 設定を変更しない。
- 管理 API（admin-api）を入口に出さない（内部ネットワークのみ）。
- パスワード・Cookie・JWT・メールアドレスをログに出さない（アプリはアクセスログ無効）。
