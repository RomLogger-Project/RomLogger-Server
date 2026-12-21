# Cloudflare Access 導入手順（例・未適用）

> **この手順は例です。Cloudflare アカウント・DNS・Tunnel・Access には何も設定していません。本番の設定と公開はオーナーの別承認が必要です。** 背景と出典は [../research/cloudflare_access.md](../research/cloudflare_access.md)。

## 方針

- Web Console 専用のホスト名（例 `<console-host>`）を 1 つ用意し、**既存の API / MCP ホストには適用しない**。
- アプリにログイン機能はない。認証は Access に完全委任する。
- オリジン（web コンテナ）は `127.0.0.1` だけで待ち受け、cloudflared からだけ到達させる。ポート開放・公開 IP の DNS レコードは作らない。

## 手順（例）

1. **Access アプリケーションを先に作る**（Zero Trust → Access controls → Applications → Self-hosted）。ホスト名 `<console-host>`、パスはすべて（`/*`）。`/api/health` も例外にしない。
2. **ポリシー**：Action = Allow、Include = Emails = `<owner の1アドレス>` の 1 件だけ。Bypass / Everyone / Service Auth の例外は作らない。セッション時間は短め（例 8〜24 時間）。
3. アプリケーションの **AUD タグ** とチームドメイン `https://<team>.cloudflareaccess.com` を控える。
4. **Tunnel の公開ホスト名**：`<console-host>` → `http://127.0.0.1:8090`。Origin の設定で **Protect with Access** を有効にし、Team domain と AUD を入れる（cloudflared が JWT を検証し、無効なら拒否）。
   ```yaml
   # 例（設定ファイル型の cloudflared）。適用していない。
   ingress:
     - hostname: <console-host>
       service: http://127.0.0.1:8090
       originRequest:
         access:
           required: true
           teamName: <team>
           audTag: [<AUD>]
     - service: http_status:404
   ```
5. **アプリ側の再検証（多層防御）**：`.env` に `WEB_ACCESS_TEAM_DOMAIN=https://<team>.cloudflareaccess.com` と `WEB_ACCESS_AUD=<AUD>` を設定して再作成（`docker compose up -d`）。全リクエストで `Cf-Access-Jwt-Assertion` を検証し、無効なら 403。
6. **キャッシュ**：アプリは全応答に `Cache-Control: no-store` を付けている。Cloudflare 側でもこのホストに Cache Rule「Bypass cache」を設定する（推測を含む。公式ページでキャッシュの記述は未確認）。
7. **確認**：未ログインのブラウザ／別アカウントで拒否されること、`curl https://<console-host>/api/health` が Access のログイン画面へ誘導されること、オリジンのポートが外部から到達できないこと、`/api/status` の `access_jwt_verification` が true。

## やらないこと

- Access を設定する前にホスト名を公開しない。
- 既存 API / MCP ホストの Access・Tunnel 設定を変更しない。
- JWT・メールアドレス・Cookie をログに出さない（アプリはアクセスログ無効）。
