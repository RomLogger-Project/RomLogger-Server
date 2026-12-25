# 車載端末ペアリング登録 契約 v1（device_enrollment_v1）

| 項目 | 内容 |
| --- | --- |
| 契約版 | **1.0**（2026-12-20 確定） |
| 対象 | [Server #101](https://github.com/RomLogger-Project/RomLogger-Server/issues/101) / [Android #27](https://github.com/RomLogger-Project/RomLogger-Android/issues/27) |
| 指示書 | [docs/instructions/2026-12-20_pairing_enrollment.md](../instructions/2026-12-20_pairing_enrollment.md) |
| 関係 | 発行・交換だけを追加する。交換で得た `device_token` による通常の通信は既存 [Server–Agent通信契約v1](server_agent_wire_v1.md) の Bearer 認証のまま。MCP OAuth の DCR `/register` や旧PoCの登録とは**別物** |

この文書の値（UUID・コード・トークン）はすべて合成値。実環境URLは載せない。

## 1. 流れ

1. 管理者がサーバー上のローカル管理CLIで、**既存の車両**を指定して8桁のペアリングコードを発行する。コードは1回だけ表示される（有効期限 既定5分、単回使用）。
2. 利用者が Android に「サーバーURL」と「ペアリングコード」を入力する。
3. Android が `POST /api/agent/v1/enrollment/exchange` を HTTPS で呼ぶ。
4. 成功すると Server は新しい端末（device UUID）を作って、コードに紐付いた車両へ登録し、端末専用トークンを1回だけ返す。
5. 以後 Android は既存の `/api/agent/v1/*` を `Authorization: Bearer <device_token>` で呼ぶ。

車両の決定はサーバー側（コード発行時に管理者が指定した車両）が正。クライアントは車両・端末IDを指定できない。匿名APIで車両は作られない。

## 2. リクエスト

```
POST /api/agent/v1/enrollment/exchange
Content-Type: application/json

{"code":"01234567"}
```

- `code`：**ASCII数字8桁の文字列**（正規表現 `^[0-9]{8}$`）。先頭ゼロを保持するため数値型にしない。
- 画面上の区切り（`0123-4567`、空白など）や全角数字の正規化は**クライアントの責務**。サーバーは正規化しない（区切り入りは 422）。
- `code` 以外のフィールドは受け付けない（422）。`Authorization` ヘッダーは不要で、付けても無視する。
- 本文上限 1024 バイト（超過は 413）。
- HTTPS 必須（§5）。コードを URL・クエリ・ヘッダーに載せない。

## 3. 成功応答

HTTP **201 Created**（200 は使わない）。`Cache-Control: no-store`。

```json
{
  "device_id": "3f9a8c4e-1b2d-4e6f-9a0b-1c2d3e4f5a6b",
  "vehicle_id": "7d1e2f30-4a5b-4c6d-8e9f-0a1b2c3d4e5f",
  "vehicle_display_name": "合成テスト車両",
  "device_token": "synthetic_token_do_not_use_0123456789abcdefghijklmnopqrstuvwxyzABCD"
}
```

- 返すのはこの4フィールドのみ。`device_id`／`vehicle_id` は小文字ハイフン付き UUID 文字列。
- `device_token` は不透明な文字列（現実装は URL-safe Base64、64文字程度、最大512文字）。形式に依存しないこと。サーバーは平文を保存せず、**再取得はできない**。クライアントは安全な保存領域へ保存し、ログ・画面・クラッシュ報告に出さない。
- 以後の要求本文の `device_id`／`vehicle_id` にはこの値を使う（既存契約のとおり、トークンの端末・車両と一致しないと 403）。

## 4. 失敗応答

形式は既存の Agent API と同じ：

```json
{"request_id":"<uuid>","error":{"code":"...","message":"...","retryable":false,"details":{}}}
```

`message` は固定の英文で、入力値（コード）やトークン・内部情報を含まない。クライアントは `code` と HTTP ステータスで分岐する。すべての失敗応答に `Cache-Control: no-store` を付ける。

| HTTP | `error.code` | retryable | 意味・クライアントの扱い |
| --- | --- | --- | --- |
| 400 | `ENROLLMENT_CODE_REJECTED` | false | コードが**無効・期限切れ・使用済み・失効済み**のいずれか（区別しない）。同じコードで再試行しない。「コードを確認するか、管理者に新しいコードを発行してもらう」と案内 |
| 422 | `INVALID_REQUEST` | false | 本文がJSONでない／`code` が8桁数字でない／余計なフィールド。`details.issues` は位置と種別のみで値を含まない。入力を直してから再送 |
| 413 | `PAYLOAD_TOO_LARGE` | false | 本文 1024 バイト超 |
| 429 | `ENROLLMENT_RATE_LIMITED` | true | 試行回数の上限。`Retry-After` ヘッダー（秒）まで待つ。自動の連続再試行はしない（利用者操作で再送） |
| 403 | `HTTPS_REQUIRED` | false | HTTPS 以外で到達した。URL を確認 |
| 503 | `ENROLLMENT_UNAVAILABLE` | false | サーバーでペアリングが無効（秘密鍵未設定など）。管理者へ連絡 |
| 503 | `STORAGE_UNAVAILABLE` | true | DB確認不可。登録が**確定したか不明**。§6 の手順 |

## 5. HTTPS と送信元

- 交換APIは HTTPS 経由でのみ受け付ける。TLS はサーバー前段のリバースプロキシで終端し、プロキシ→API は loopback/内部網。API は「信頼済みプロキシ」（`ROMLOGGER_TRUSTED_PROXIES` に列挙したアドレス）から来た `X-Forwarded-Proto` / `X-Forwarded-For` だけを信用する。それ以外の転送ヘッダーは無視する。
- クライアントは証明書検証を必須とする（自己署名を黙って受け入れない。Lab の私設CAは端末に明示的に登録する）。

## 6. 通信未確定・再登録

- 送信後に応答が得られない（タイムアウト・切断・`STORAGE_UNAVAILABLE`）場合、サーバー側で登録が確定している可能性がある。
- クライアントは**同じコードで1回だけ**再送してよい。未確定だった場合は成功（201）、確定済みだった場合は `ENROLLMENT_CODE_REJECTED`（400）になる。
- 400 になった場合や再送も失敗した場合は、自動で別の資格情報を作らず「管理者に新しいコードを依頼」と案内する。サーバーは勝手にトークンを再発行しない。
- 管理者はCLIで車両のコード状況（使用済みの場合は作られた device_id）を確認し、応答を受け取れなかった端末を `credentials revoke` で失効してから新しいコードを発行する（runbook：[docs/ops/device_enrollment.md](../ops/device_enrollment.md)）。
- 既存の正常な資格情報を持つクライアントは、新しい登録が成功するまで既存設定を上書きしない。

## 7. 発行側の性質（サーバー内部、クライアントは依存しない）

- コードは `secrets` による一様乱数の8桁、既定有効期限300秒（CLIで60〜900秒）、単回使用。同じ車両に新しいコードを発行すると、その車両の未使用コードは失効する。
- 同じコードの同時交換は DB の行ロックで1件だけ成功する。コード消費と端末作成は同一トランザクション。
- DB には平文コードを保存せず、サーバー専用秘密鍵による HMAC-SHA256 だけを保存する。トークンは既存どおり SHA-256 のみ。
- 試行制限は DB に保存し（複数 worker・再起動でも共有）、送信元ごと・全体の双方に掛ける。既定は送信元 10回／10分、全体 30回／10分。

## 8. 受入例（Android Mock 用）

| # | 入力 | 期待 |
| --- | --- | --- |
| E1 | 発行直後の有効コード `{"code":"01234567"}` | 201、4フィールド、`Cache-Control: no-store` |
| E2 | E1 と同じコードを再送 | 400 `ENROLLMENT_CODE_REJECTED` |
| E3 | 期限切れコード | 400 `ENROLLMENT_CODE_REJECTED`（E2 と同一応答） |
| E4 | 存在しないコード `{"code":"99999999"}` | 400 `ENROLLMENT_CODE_REJECTED`（E2 と同一応答） |
| E5 | `{"code":"0123-4567"}` / `{"code":"1234567"}` / `{"code":12345678}` / `{}` | 422 `INVALID_REQUEST` |
| E6 | `{"code":"01234567","vehicle_id":"..."}` | 422 `INVALID_REQUEST`（車両指定は不可） |
| E7 | 短時間に誤ったコードを11回 | 11回目以降 429 `ENROLLMENT_RATE_LIMITED`、`Retry-After` 付き |
| E8 | http:// で送信 | 403 `HTTPS_REQUIRED` |
| E9 | E1 で得た token で `GET /api/agent/v1/telemetry/recent` | 200 |
| E10 | 管理者が E1 の端末を失効した後の E9 | 401 `UNAUTHORIZED` |

## 9. 互換性

- 本契約の破壊的変更（成功ステータス・フィールド名・エラーコード・コード形式の変更）は新しいパス（`/enrollment/v2/...` 等）で行い、v1 は Android と合意するまで残す。
- フィールドの追加は成功応答にのみ許し、クライアントは未知フィールドを無視する。
- 変更時は Server #101 と Android #27 の両方に通知し、無断で変更しない。

## 10. 改訂履歴

| 日付 | 版 | 内容 |
| --- | --- | --- |
| 2026-12-20 | 1.0 | 初版（P-A 契約確定） |
