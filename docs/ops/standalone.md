# RomLogger を1台で動かす（`compose.yaml`）

受信 API、AI 接続（MCP）、Web Console、DB を1つの Compose で動かします。`.env` は不要です。パスワードと鍵は初回起動時に自動で作られ、設定はブラウザーで行います。外部の認証サービス（Entra ID など）も不要です。

必要なもの：Docker と Compose v2。

## 1. 起動と初期設定

```bash
git clone https://github.com/RomLogger-Project/RomLogger-Server.git
cd RomLogger-Server
docker compose up -d --build
docker compose logs web        # 確認コードが表示される
```

1. `http://localhost:8080`（別の PC からは `http://<サーバーのアドレス>:8080`）を開き、確認コードを入力して最初の利用者を作ります。
2. 「車両・端末」で車両を登録します。

確認コードは、最初の利用者を作るまで有効です。`web` を再起動すると新しいコードになります。

## 2. スマホと AI をつなぐ（HTTPS）

スマホのアプリと ChatGPT／Claude は、`https://` の URL でしか接続できません。ブラウザーだけなら、LAN 内の `http://` でも使えます。

1. 手元の HTTPS の入口（Cloudflare Tunnel、Caddy、nginx など）から、このサーバーのポート 8080 へ転送します。**ドメインは1つで足ります。** 入口には `Host` を変えずに渡し、`X-Forwarded-Proto: https` と `X-Forwarded-For` を付ける設定が必要です（Cloudflare Tunnel と Caddy は既定で付きます）。
2. その URL で Web Console を開き、「サーバー設定」で公開 URL を保存します。
3. **スマホ**：「車両・端末」でペアリングコードを発行し、公開 URL とコードをアプリに入力します。計測項目や表示を遠隔で変えるなら、「サーバー設定」のスイッチと、端末一覧の許可を両方オンにします。
4. **AI**：「AI 接続」をオンにし、利用者ごとに許可する範囲と車両を選びます。表示された URL（`<公開 URL>/mcp`）を ChatGPT／Claude のコネクタに追加し、Web Console のユーザー名でログインします。

Caddy の例（同じ PC で動かす場合）：

```
romlogger.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

### 1つのドメインの中の振り分け

| パス | 行き先 |
| --- | --- |
| `/api/agent/v1/`、`/health` | 受信 API（端末） |
| `/mcp`、`/authorize`、`/token`、`/register`、`/consent`、`/auth/callback`、`/.well-known/oauth-*` | AI 接続（MCP） |
| それ以外 | Web Console |

定義は [`deploy/standalone/nginx.conf`](../../deploy/standalone/nginx.conf) です。アクセスログにはパスだけを残します（クエリには認証コードが入るため）。

## 3. 設定できる場所

| 内容 | 場所 |
| --- | --- |
| 公開 URL、遠隔変更、圧縮、タイムゾーン | サーバー設定 |
| AI 接続のオン・オフ、接続できるアプリ、利用者ごとの許可 | AI 接続 |
| 利用者の追加・役割・パスワード再設定、ログイン方法、SSO | アクセス設定 |
| 車両、端末、ペアリングコード、ロガー定義 | 車両・端末 |

SSO（任意）は、公開 URL（https）で開いた「アクセス設定」から設定します。Issuer は https で、このサーバーが信頼できる証明書（Let's Encrypt など）が必要です。

環境変数で変えられるのは入口のポートだけです。

```bash
ROMLOGGER_PORT=9000 docker compose up -d              # 別のポート
ROMLOGGER_PORT=127.0.0.1:8080 docker compose up -d    # HTTPS の入口が同じ PC にあり、LAN に直接出さない
```

毎回指定しないなら、`.env` に `ROMLOGGER_PORT=...` の1行だけを書きます。

## 4. 更新

```bash
git pull
docker compose up -d --build
```

DB の更新も自動です。元の版へは戻せないことがあるので、先にバックアップを取ります。

## 5. バックアップと復元

**`docker compose down -v` は、すべてのデータを消します。** 止めるときは `docker compose stop` か `docker compose down` を使ってください。

次の4つの volume が必要です。DB だけでは、利用者と鍵が戻りません。

| volume | 内容 |
| --- | --- |
| `romlogger_pgdata` | 記録、車両、端末、設定 |
| `romlogger_web-auth` | 利用者、SSO の設定 |
| `romlogger_secrets` | 自動生成したパスワードと鍵 |
| `romlogger_mcp-store` | AI アプリの登録（無くても、AI 側で接続し直せば戻る） |

```bash
umask 077
docker compose stop
docker run --rm -v "$PWD":/out \
  -v romlogger_pgdata:/v/pgdata:ro -v romlogger_web-auth:/v/web-auth:ro \
  -v romlogger_secrets:/v/secrets:ro -v romlogger_mcp-store:/v/mcp-store:ro \
  alpine tar czf /out/romlogger-backup.tgz -C /v .
docker compose start
```

このファイルには鍵と位置情報が入っています。暗号化して、別の場所に保管してください。

復元は、`romlogger_` で始まる volume がない PC で、同じ版のソースを使って行います。

```bash
docker run --rm -v "$PWD":/in:ro \
  -v romlogger_pgdata:/v/pgdata -v romlogger_web-auth:/v/web-auth \
  -v romlogger_secrets:/v/secrets -v romlogger_mcp-store:/v/mcp-store \
  alpine tar xzf /in/romlogger-backup.tgz -C /v
docker compose up -d --build
```

`volume ... already exists but was not created by Docker Compose` という警告は、そのままで構いません。

## 6. ログインできなくなったとき

```bash
docker compose exec web python -m romlogger_web.auth.cli set-mode local                    # パスワードでのログインに戻す
docker compose exec web python -m romlogger_web.auth.cli set-password --username <name>    # パスワードを作り直す
docker compose exec web python -m romlogger_web.auth.cli unlock --username <name>          # 失敗が続いて止まったとき
```

## 7. 従来の構成（`compose.production.yaml`）との関係

- `compose.production.yaml` と `.env.production` で動いている環境は、そのまま動きます。環境変数で決めた値は画面で「サーバーの環境変数で設定されています」と表示され、画面からは変えられません。
- その環境を1ドメインにまとめるときは、旧 URL を残したまま新しいドメインを足します。スマホは登録時の URL に送り続けるので、旧 URL を先に止めると記録が届きません。AI のコネクタは、新しい URL で登録し直します。
- 旧構成から `compose.yaml` へデータを移す手順は、まだ用意していません。

## 8. 試験

```bash
docker compose -p rl-standalone-test up -d --build
python3 scripts/acceptance/standalone_e2e.py --project rl-standalone-test
docker compose -p rl-standalone-test down -v
```

まっさらな環境で、初期設定からペアリング、AI アプリの登録・ログイン・権限、作り直した後の継続までを確認します。AI アプリは模擬です。CI（`standalone.yml`）でも実行します。`-test` で終わるプロジェクト名でだけ動きます。
