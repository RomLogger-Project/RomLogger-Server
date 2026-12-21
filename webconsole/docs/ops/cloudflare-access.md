# Cloudflare Access 導入手順（例・未適用）

> **この手順は例です。Cloudflare アカウント・DNS・Tunnel・Access には何も設定していません。本番の設定と公開はオーナーの別承認が必要です。** 背景と出典は [../research/cloudflare_access.md](../research/cloudflare_access.md)。

構成が 2 つあります。取り違えないでください。

| | A. 単独開発 | B. 統合本番（推奨） |
| --- | --- | --- |
| Compose | `webconsole/compose.yaml`（`.env`） | リポジトリ直下 `compose.production.yaml` ＋ `compose.webconsole.yaml`（`.env.production`） |
| Web の待受 | `127.0.0.1:8090` | `127.0.0.1:18091` |
| 用途 | 開発・Lab の動作確認 | 本番（Server と同じ DB・同じ Compose プロジェクト `romlogger-prod`） |
| 導入手順 | [operations.md](operations.md) §2 | [operations.md](operations.md) §6（0008→0009 の更新を含む） |

## 共通の方針

- Web Console 専用のホスト名（例 `<console-host>`）を 1 つ用意し、**既存の API / MCP ホストの route・Access 設定は変更しない**（それらは非対話クライアントのため Access をかけない。[deploy/ingress/README.md](../../../deploy/ingress/README.md)）。
- アプリにログイン機能はない。認証は Access に完全委任する。
- オリジン（web コンテナ）は `127.0.0.1` だけで待ち受け、cloudflared からだけ到達させる。ポート開放・公開 IP の DNS レコードは作らない。

## B. 統合本番（overlay、127.0.0.1:18091）

前提：[operations.md](operations.md) §6.3 まで（Server の 0009 更新と確認）が終わっていること。本番 VPS の cloudflared は既存の入口（`deploy/ingress/compose.ingress.yaml`、host network、remotely-managed tunnel）をそのまま使います。

1. **Access アプリケーションを先に作る**（Zero Trust → Access controls → Applications → Self-hosted）。ホスト名 `<console-host>`、パスはすべて（`/*`）。`/api/health` も例外にしない。
2. **ポリシー**：Action = Allow、Include = Emails = `<owner の1アドレス>` の 1 件だけ。Bypass / Everyone / Service Auth の例外は作らない。セッション時間は短め（例 8〜24 時間）。AUD タグとチームドメイン `https://<team>.cloudflareaccess.com` を控える。
3. **アプリ側の再検証と管理 API の設定**（ルート追加の前）：`.env.production` に次を設定し、`docker compose -f compose.production.yaml -f compose.webconsole.yaml --env-file .env.production up -d --no-deps web`（管理も使うなら `--profile admin ... web admin-api`）で再作成する。
   - `WEB_ACCESS_TEAM_DOMAIN=https://<team>.cloudflareaccess.com`、`WEB_ACCESS_AUD=<AUD>`（Web が全リクエストで `Cf-Access-Jwt-Assertion` を検証し、無効なら 403）
   - 管理を使う場合：`ROMLOGGER_ADMIN_INTERNAL_TOKEN`、`ROMLOGGER_ADMIN_WEB_ASSERTION_KEY`（32 バイト以上、内部トークンと別の乱数）、`WEB_ADMIN_API_URL=http://admin-api:8095`。W6-C（#140）以降、admin-api は Access JWT を読まず、Web が署名する内部 assertion で owner を確認する（[admin_api_v1](../../../docs/interfaces/admin_api_v1.md) §1.2）。旧 `ROMLOGGER_ADMIN_ACCESS_*`・`ROMLOGGER_ADMIN_OWNER_EMAILS` は削除してよい（読まれない）
   - この時点でオリジンの `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18091/api/status` は **403**（JWT なし）になるのが正しい。JWT の検証は全リクエストに掛かるので `/api/health` も 403 が正常。生存・状態は B-6 の認証済みブラウザで確認する。
4. **Tunnel の published application route を 1 つ追加**（Networking → Tunnels → 既存 tunnel → Routes）：`<console-host>` → Service `HTTP` `127.0.0.1:18091`。Origin の設定で **Protect with Access** を有効にし、Team domain と AUD を入れる（cloudflared も JWT を検証し、無効なら拒否）。既存の API／MCP ホストの route（→ nginx `127.0.0.1:18080`）は触らない。route の追加で CNAME が作られ、この時点で公開になる。
5. **このホストだけの HTTPS・キャッシュ設定**（同じゾーンの他サービスに影響させない）：
   - Cache Rule：ホスト名が `<console-host>` に一致するとき「Bypass cache」（アプリも全応答に `Cache-Control: no-store` を付ける）。
   - HTTP→HTTPS：ゾーン全体の Always Use HTTPS ではなく、`<console-host>` だけに一致する Redirect Rule（308、ホスト・パス・クエリ保持）。既存の API／MCP 用ルールに条件を足す場合も、ホスト条件で分ける。
6. **確認**（実経路）：
   - 未ログインのブラウザ／別アカウントで拒否される。`curl -s -o /dev/null -w '%{http_code}' https://<console-host>/api/health` が Access のログインへ誘導（302/403）され、アプリに届かない。
   - owner で Access 認証したブラウザで `https://<console-host>/api/status` を開き、`contract.code` が `ok`、`access_jwt_verification` が `true`、管理を使うなら `admin` が `ok`。
   - 同じブラウザで画面（ダッシュボード、管理を使うなら車両・端末）が表示される。
   - オリジンのポートが外部から到達できない（VPS の公開 IP に 18091 が開いていない）。
   - 既存の API ホスト（端末の取り込み）と MCP ホスト（ChatGPT／Claude コネクタ）が従来どおり動く。

## A. 単独開発（127.0.0.1:8090、本番では使わない）

Lab や開発機で Access の動作を試す場合だけの例です。

1. 上の B-1・B-2 と同じ（試験用の別ホスト名・別 Access アプリにする）。
2. Tunnel のルート：`<test-console-host>` → `http://127.0.0.1:8090`、Protect with Access。
   ```yaml
   # 例（設定ファイル型の cloudflared）。適用していない。
   ingress:
     - hostname: <test-console-host>
       service: http://127.0.0.1:8090
       originRequest:
         access:
           required: true
           teamName: <team>
           audTag: [<AUD>]
     - service: http_status:404
   ```
3. `webconsole/.env` に `WEB_ACCESS_TEAM_DOMAIN`／`WEB_ACCESS_AUD` を設定し `docker compose up -d`。

## やらないこと

- Access を設定する前にホスト名を公開しない（B-4 の route 追加は B-1〜B-3 の後）。
- 既存 API / MCP ホストの Access・Tunnel・nginx 設定を変更しない。
- JWT・メールアドレス・Cookie をログに出さない（アプリはアクセスログ無効）。
