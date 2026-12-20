# Cloudflare Access + Cloudflare Tunnel による保護（W0-A 調査）

- 調査日: 2026-12-20
- 対象: RomLogger Web Console（自己ホストの FastAPI。読み取り専用・単一利用者・アプリ内ログインなし）
- **重要: 本書の設定例はすべて「未適用の例」です。** Cloudflare アカウント、DNS、Tunnel、Access アプリケーションへの変更は一切行っていません。本番での設定・公開は**オーナーの別途承認が必要**です。
- 表記: **【公式資料で確認】** = developers.cloudflare.com の現行ページで確認。**【推測】** = 一般知識・設計上の判断。
- 個人情報（メールアドレス、ホスト名、チーム名、AUD 値）は記載せず、`<...>` のプレースホルダーで表します。

---

## 1. 構成の全体像

```
ブラウザ ──HTTPS──> Cloudflare エッジ ──(Access: 認証・Allow ポリシー判定)──>
          Cloudflare Tunnel ──(outbound 接続のみ)──> cloudflared ──> 127.0.0.1:<port> FastAPI
                                                     │
                                                     └ (任意) Protect with Access: cloudflared が JWT 検証
FastAPI 側でも Cf-Access-Jwt-Assertion を検証（多層防御）
```

- オリジンは `127.0.0.1` などループバックにのみ待ち受け、インターネットへ直接公開しない（ポート開放・公開 IP の A レコードなし）【推測：設計判断】。
- Tunnel は cloudflared からの外向き接続で確立するため、受信ポートを開ける必要がない【推測：Tunnel の一般的な仕組み】。

---

## 2. Access アプリケーションとポリシー

### 2.1 アプリケーション作成【公式資料で確認】（Publish a self-hosted application to the Internet）
1. Zero Trust ダッシュボードで Access controls > Applications から self-hosted アプリケーションを作成し、public hostname を追加する（アクティブな Cloudflare ゾーン上のドメイン）。
2. Access ポリシーを追加する。**アプリケーションは既定で拒否（deny-by-default）**で、Allow ポリシーに一致した利用者のみ到達できる。
3. Identity provider を選択する。IdP が 1 つだけなら instant authentication でログイン画面を省略できる。
4. セッション時間（application token の有効期間）を設定する。Access は毎リクエストを検査し、トークン失効時は再認証。
5. **Tunnel 経由で接続する場合、Tunnel のルートより先に Access アプリケーションを作成する。**
6. オリジン側でトークンを検証する: Tunnel 設定の「Protect with Access」を有効にする（cloudflared が検証）か、サーバー側で JWT を手動検証する。
7. Public path override で特定パス（例: `/health`）を Access の対象外にできるが、**すべての Access チェックを飛ばす**ため誰に見られても安全なパスに限る。

### 2.2 ポリシー【公式資料で確認】（Access policies）
- アクション: Allow / Block / Bypass / Service Auth。
- ルール種別: Include（OR、最低 1 つ必須）/ Exclude（NOT）/ Require（AND）。
- セレクタ `Emails`: 完全一致のメールアドレス。ログイン時に評価され、継続評価ではない。
- 評価順: Service Auth と Bypass が先（上から順）、次に Allow/Block（上から順）。最初に一致した Allow/Block で決定。
- **Bypass の注意**: Access の制御も記録も行われない。メール等の ID 系セレクタは使えない。内部アプリへの恒常的なアクセス手段としては非推奨。

### 2.3 本件の推奨ポリシー（未適用の例）

| 項目 | 値（例） | 根拠 |
| --- | --- | --- |
| アプリ種別 | Self-hosted | §2.1 |
| Public hostname | `<console-subdomain>.<owner-zone>` | プレースホルダー |
| ポリシー名 | `allow-owner-only` | — |
| Action | Allow | §2.2 |
| Include | Emails = `<owner-email>`（1 件のみ） | §2.2 |
| Require | （任意）IdP の MFA や国制限は W1 では設定しない【推測：オーナー判断】 | — |
| Bypass / Public path override | **使用しない**（`/health` も Access 配下に置く。死活監視は Tunnel 内部またはローカルで行う） | §2.1 の警告 |
| セッション時間 | 例: 24 時間【推測：利便性と再認証頻度の折衷】 | §2.1 |

---

## 3. オリジンでの JWT 検証

### 3.1 仕様【公式資料で確認】（Validate JWTs）
- ヘッダー **`Cf-Access-Jwt-Assertion`** を検証する。Cookie **`CF_Authorization`** はブラウザ要求に付くが、オリジンへ渡る保証がないため**ヘッダー検証を推奨**。
- AUD タグ: Zero Trust > Access controls > Applications > 対象アプリの Edit > Additional settings の「Application Audience (AUD) Tag」。
- 公開鍵: `https://<team-name>.cloudflareaccess.com/cdn-cgi/access/certs`。
- 検証項目: 署名（RS256）、`iss` がチームドメインと一致、`aud` に AUD タグを含む、`exp` が未来、`nbf` が未来でない。
- 鍵は約 6 週間ごとにローテーションし、旧鍵は 7 日間有効。JWT ヘッダーの `kid` を `public_certs` と照合する（`public_cert` 単体に依存しない）。
- Python 例は PyJWT + cryptography（＋requests）を使い、鍵集合を 1 つずつ試す方式。

### 3.2 FastAPI チュートリアルとの差異【公式資料で確認】（tutorials/fastapi）
- 公式 FastAPI チュートリアルは **Cookie `CF_Authorization`** から読み、`APIRouter` の dependency で検証している。一方 Validate JWTs ページはヘッダー検証を推奨。
- 本件では **ヘッダー優先**（必要なら Cookie をフォールバック）とする【推測：両ページの整合を取った判断】。チュートリアルのコード片は import 不足などがあるため流用しない（いずれにせよ第三者コードは複製しない方針）。

### 3.3 実装方針（設計メモ、コードではない）
- 全ルート（静的ファイル配信を含む）に検証 dependency/middleware を適用。未検証は 401/403、本文に詳細を出さない。
- 設定値: `CF_ACCESS_TEAM_DOMAIN`、`CF_ACCESS_AUD`、`CF_ACCESS_REQUIRED`（開発時のみ false 可。false のときは起動ログと画面に警告を出し、`127.0.0.1` 以外での待ち受けを拒否）【推測：設計判断】。
- 公開鍵は TTL 付きでメモリキャッシュし、未知の `kid` を受け取ったときだけ再取得（ローテーション対応）。
- 利用者メールは JWT の `email` クレームから取得できるが、ログには出さない（または必要最小限のハッシュ）【推測】。

---

## 4. cloudflared の「Protect with Access」

**【公式資料で確認】**（Origin parameters）
- `originRequest.access`（ダッシュボード名: "Protect with Access"）を設定すると、cloudflared がオリジンへ転送する前に Access JWT を検証する。Access は保護対象ホスト名への L7 要求で `Cf-Access-Jwt-Assertion` ヘッダーを cloudflared に送る。
- ローカル管理 Tunnel の設定例（下記）。`audTag` はリストで、先頭は必須、追加は任意。
- cloudflared 2026.10.0 以降、Access 検証を要するルールに対して、ingress 照合前の URL 正規化（ドットセグメント除去、`\`→`/`、連続スラッシュ統合。2026.11.0 で `;` パスパラメータ除去も）を利用可能。2026.10.0 / 2026.11.0 では既定 OFF。

**未適用の設定例（ローカル管理 Tunnel、値はすべてプレースホルダー）**

```yaml
# 例示のみ。適用していない。本番適用にはオーナーの別途承認が必要。
tunnel: <tunnel-uuid>
credentials-file: <path-to-credentials-json>   # 秘密情報。リポジトリに置かない
ingress:
  - hostname: <console-subdomain>.<owner-zone>
    service: http://127.0.0.1:<port>
    originRequest:
      access:
        required: true
        teamName: <team-name>
        audTag:
          - <access-application-aud-tag>
  - service: http_status:404
```

- `required` / `teamName` の厳密な意味は今回のページ本文では定義が見つからなかった【推測：`required: true` で JWT が無い/不正な要求を拒否、`teamName` は `<team-name>.cloudflareaccess.com` のチーム名】。適用前に公式ページで再確認する。
- 推奨: **cloudflared の Protect with Access と FastAPI 側検証の両方**を有効にする（Tunnel 設定の誤りや、将来の別経路公開に対する多層防御）【推測】。

---

## 5. キャッシュの扱い

**【推測】**（今回参照したページにキャッシュの記述はなかった）
- Cloudflare は既定では HTML や API の JSON をキャッシュしない（拡張子ベースの静的ファイルのみ）とされるが、誤設定（Cache Everything 等）で位置情報や走行データがエッジに残る事故を避けるため、次を推奨する。
  1. オリジンの API 応答（`/api/*`）と HTML に `Cache-Control: no-store, private` を付ける。
  2. 対象ホスト名に Cache Rule「Bypass cache」を設定する（未適用の例。ゾーン設定の変更にあたるためオーナー承認が必要）。
  3. ハッシュ付きの静的アセット（`/assets/*.js` 等）も、単一利用者で効果が小さいため既定では `private` とし、ブラウザキャッシュのみ利用する。
- CSV エクスポート応答は `Content-Disposition: attachment` と `no-store` を必須とする。

---

## 6. オリジンを直接公開しないためのチェックリスト（未適用）

- [ ] FastAPI（uvicorn）は `127.0.0.1` のみで待ち受け。Docker の場合は `127.0.0.1:<port>:<port>` で公開し、`0.0.0.0` 公開をしない。
- [ ] 公開 IP を指す A/AAAA レコードを作らない。DNS は Tunnel の CNAME のみ。
- [ ] ホストのファイアウォールで受信を既定拒否（SSH 等の既存管理経路は現状維持）。
- [ ] Access アプリを Tunnel ルートより先に作成（§2.1）。
- [ ] Allow ポリシーは Emails 1 件のみ、Bypass・Public path override なし。
- [ ] cloudflared の Protect with Access を有効化し、FastAPI 側でもヘッダー検証。
- [ ] `CF_ACCESS_REQUIRED=false` の開発モードがループバック以外で起動しないことを試験で確認。
- [ ] 外部への通信（タイル・CDN・解析）が既定でゼロであることを確認（library_comparison.md §3.3）。

---

## 7. 試験観点（W1 で自動試験化する候補）

| 観点 | 期待結果 |
| --- | --- |
| ヘッダーなし | 401（本文に詳細なし） |
| 署名不正・`aud` 不一致・`iss` 不一致・期限切れ・`nbf` 未来 | 401/403 |
| 未知 `kid` | 鍵を 1 回だけ再取得し、なお不一致なら拒否 |
| 正しい JWT（テスト用に生成した鍵で署名） | 200 |
| Cookie のみ | 設定に応じて許可（フォールバック）または拒否 |
| 開発モードで `0.0.0.0` 待ち受け | 起動拒否 |

試験はローカルで生成したテスト鍵と JWKS のスタブで行い、実際の Cloudflare には接続しない。

---

## 8. 出典（アクセス日: 2026-12-20）

- Publish a self-hosted application to the Internet: https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/
- Access policies: https://developers.cloudflare.com/cloudflare-one/access-controls/policies/
- Validate JWTs: https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/
- FastAPI チュートリアル: https://developers.cloudflare.com/cloudflare-one/tutorials/fastapi/
- Tunnel origin parameters（Protect with Access）: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/
- 参考（未精読）: Design an identity-gated edge: https://developers.cloudflare.com/reference-architecture/design-guides/identity-gated-edge/
