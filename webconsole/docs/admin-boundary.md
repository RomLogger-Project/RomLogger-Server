# 管理機能（W3/W4）との境界（W6 2026-12-21 時点）

Web Console は製品 DB を **読むだけ** です。車両・端末・ペアリング・計測計画・車載表示・ロガー定義XMLの管理操作は、Server の管理 API（`product_v1/admin_api`、`/admin/v1/*`）を経由します。契約は [admin_api_v1](../../docs/interfaces/admin_api_v1.md)（認証は §1.2）、[admin_api_v1_plans](../../docs/interfaces/admin_api_v1_plans.md)、表示の変更は [display_delivery_v1 §8](../../docs/interfaces/display_delivery_v1.md)、ロガー定義XMLは [logger_definition_delivery_v1 §4](../../docs/interfaces/logger_definition_delivery_v1.md)、Web 側の認証は [web_auth_v1](../../docs/interfaces/web_auth_v1.md)（§6）。

## 原則

- Web から製品 DB へは書き込みません（DB ロール `romlogger_web` は列単位 SELECT のみ。書込権限があれば全データ API を止めます）。Web に製品 DB の書き込み資格・owner DB URL・Docker socket・Server の CLI を渡しません。
- 業務ルール（ペアリングコードの期限・単回使用、承認時の内容ハッシュ先頭 12 桁の復唱、監査記録など）は Server 側にだけ置きます。Web はクライアントとして結果を表示するだけです。
- ECU 書込み・車両制御・実端末への配送・本番データ削除は対象外です。MCP の付与・OAuth 設定は Web から変更しません。

## 経路

```
ブラウザ ──（アプリのログイン、Cookie、X-RomLogger-CSRF）──▶ web
  web: guard がセッション・owner・Origin/CSRF を検査（オーナー以外の可否は admin-api が車両ごとに決める）
  web ──（X-RomLogger-Admin-Client: 内部トークン ＋ X-RomLogger-Admin-Assertion: 署名 JWT）──▶ admin-api（内部 network のみ）
  admin-api: 内部トークン・assertion（HS256、iss/aud/sub/role/amr/iat/exp/jti/htm/htu）を検査 → 業務ルール → 監査
```

- assertion は転送 1 回ごとに Web が署名します（有効 60 秒、`htm`＝メソッド・`htu`＝admin-api のパスに束縛、`jti` は 1 回限り）。鍵 `WEB_ADMIN_ASSERTION_KEY`＝`ROMLOGGER_ADMIN_WEB_ASSERTION_KEY` は内部トークン・MCP・OIDC・セッション用の値と別にします。
- 中継する本文の上限は 64 KiB。ロガー定義XMLの登録（`/api/admin/vehicles/{id}/logger-definition` への POST）だけ 12 MiB。Web は本文を保存・記録しない。
- ブラウザから来た `X-RomLogger-Admin-*`・`Cf-Access-Jwt-Assertion`・Cookie は上流へ転送しません。
- 監査の actor は `web:<user_id>` の SHA-256（ユーザー名・メール・OIDC の sub は記録しない）。

## 脅威モデルの要点

| 想定 | 結果 |
| --- | --- |
| 未ログインでブラウザから管理 API を叩く | Web が 401。admin-api まで届かない |
| 車両を管理していない利用者が管理 API を叩く | admin-api が 403（管理していない車両は 404） |
| 内部 network から admin-api へ直接到達（内部トークンだけ持つ） | assertion が無い・偽造・期限切れ・別メソッド/パス・再利用はすべて 401、`role≠owner` は 403 |
| owner/email/role を名乗るヘッダーを付ける | 読まない。署名した assertion だけが根拠 |
| Web 自体の侵害 | 鍵と内部トークンを読めるため管理操作も可能（Web が利用者認証を担う構成上の残余リスク）。緩和：Web の最小権限、短い期限、`htm/htu` 束縛、`jti`、監査 |
| admin-api の停止・未設定 | 管理メニューが消え `/api/admin/*` が使えないだけ。ログインと閲覧は従来どおり（認証は弱めない） |

詳細は [admin_api_v1](../../docs/interfaces/admin_api_v1.md) §1.2 の脅威モデル。Cloudflare Access は Web の外側に任意で追加できますが、admin-api の認証には関与しません。

## 経緯（履歴）

- W1/W2（2026-12-20）は表示のみで、管理 API は「別ホスト名・別 Access アプリで保護する」案を提案していました。
- W3/W4（2026-12-21）で管理 API を実装し、当初は Cloudflare Access JWT＋オーナーのメール許可リストで認証していました（未公開）。
- W6（2026-12-21、#140）でアプリ自身のログインを標準にし、管理 API の認証を Web 署名の assertion へ置き換えました。Access 専用構成は互換モードとして残していません（台帳 [progress/WEB_W6.md](progress/WEB_W6.md) D3）。
