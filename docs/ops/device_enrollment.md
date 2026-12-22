# 車載端末ペアリング登録 runbook（#101）

契約：[device_enrollment_v1.md](../interfaces/device_enrollment_v1.md)（v1.0）。コマンド例の値はすべて合成値。実環境URL・実コード・実トークンを Issue／チャット／CI ログに貼らない。

## 1. 前提と設定

| 環境変数 | 既定 | 用途 |
| --- | --- | --- |
| `ROMLOGGER_ENROLLMENT_SECRET` | 未設定＝**無効** | コード照合値の HMAC 鍵。32バイト以上。API と発行CLIで同じ値。未設定・短すぎる場合は発行CLIがエラー、交換APIは 503 `ENROLLMENT_UNAVAILABLE` |
| `ROMLOGGER_TRUSTED_PROXIES` | 空 | TLS 終端プロキシのアドレス／CIDR（カンマ区切り）。ここから来た `X-Forwarded-Proto`/`X-Forwarded-For` だけを信用する |
| `ROMLOGGER_ENROLLMENT_SOURCE_LIMIT` | 10 | 送信元ごとの試行上限（直近10分） |
| `ROMLOGGER_ENROLLMENT_GLOBAL_LIMIT` | 30 | 全体の試行上限（直近10分） |
| `ROMLOGGER_ENROLLMENT_ALLOW_HTTP` | 未設定 | `true` で HTTP を許可。**ローカル試験専用**。公開環境では設定しない |

- 鍵の作成例：`python -c "import secrets;print(secrets.token_urlsafe(48))"`。`.env`（コミットしない）にだけ置く。鍵を変更すると未使用コードはすべて無効になる（登録済み端末のトークンには影響しない）。
- 開発用 overlay（`compose.product-v1.yaml`）は `.env` を api-v1 に渡すので、`.env` に追記して api-v1 を再作成する。本番 `compose.production.yaml` は許可リスト方式で、api-v1 に `ROMLOGGER_ENROLLMENT_SECRET`／`ROMLOGGER_TRUSTED_PROXIES`、ops に `ROMLOGGER_ENROLLMENT_SECRET` だけを渡す（`.env.production` で空なら無効）。api-v1 の `ROMLOGGER_ENROLLMENT_ALLOW_HTTP` は `false` に固定。発行CLIは `--profile ops run --rm ops python -m product_v1.enrollment issue ...`。
- 交換APIは HTTPS 必須。プロキシ→api-v1 が平文でも、`ROMLOGGER_TRUSTED_PROXIES` にプロキシのアドレス（Docker の場合はブリッジのゲートウェイ等、api-v1 から見た接続元）を入れ、プロキシが `X-Forwarded-Proto: https` を付ける構成にする。未設定のままだと交換は 403 `HTTPS_REQUIRED`（fail closed）。
- uvicorn は既定で 127.0.0.1 からの転送ヘッダーを自身でも信用する（`--forwarded-allow-ips`）。プロキシが同一ホストの loopback から直接接続する構成以外では影響しないが、意図しない場合は `--forwarded-allow-ips ''` を付ける。
- 確認：`curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<server>/api/agent/v1/enrollment/exchange -H 'Content-Type: application/json' -d '{"code":"00000000"}'` が `400`（無効コード）なら HTTPS・鍵の設定は通っている。`403` は HTTPS 判定、`503` は鍵未設定。
- DB 権限（`product_v1/db_roles.py`）：app ロールは `v1_enrollment_codes` の SELECT と UPDATE(`consumed_at`,`device_id`)、`v1_enrollment_attempts` の SELECT/INSERT と UPDATE(`attempts`)、`v1_devices` の INSERT。DELETE は持たない（古い試行計数は発行CLI・`reset-rate-limit` が owner で削除）。mcp ロールは新2表に一切アクセスできない。発行・失効CLIは owner で実行する。
- **残余リスク**：app ロールに `v1_devices` の INSERT を付与したため、api-v1 が侵害された場合は任意の既存車両に端末を追加できる（従来は SELECT のみ）。コード照合を経ない追加は `v1_enrollment_codes.device_id` に対応が無いので、`enrollment status` と `v1_devices` の突合で検出できる。SECURITY DEFINER 関数に交換を閉じ込める案は後続検討。

## 2. 発行（管理者）

車両はあらかじめ既存CLIで作成しておく（匿名APIでは作られない）。

```bash
python -m product_v1.admin --vehicle-only --display-name "合成テスト車両"  # vehicle_id を控える（端末は作らない）
python -m product_v1.enrollment issue --vehicle-id <vehicle_id> # 既定5分、--ttl-seconds 60..900
```

出力の `pairing_code`（`pairing_code_display` は見やすい区切り付き）を**口頭または画面で**利用者に伝え、Android の初回登録画面にサーバーURLと一緒に入力してもらう。コードはこの1回しか表示されない。同じ車両に再発行すると前のコードは失効する。

## 3. 状態確認・失効

```bash
python -m product_v1.enrollment status --vehicle-id <vehicle_id>   # pending/expired/consumed/revoked と作られた device_id（コードは表示しない）
python -m product_v1.enrollment revoke --vehicle-id <vehicle_id>   # 未使用コードをすべて失効
python -m product_v1.credentials status --device-id <device_id>
python -m product_v1.credentials revoke --device-id <device_id>    # 端末の失効（永続）
python -m product_v1.credentials rotate --device-id <device_id>    # トークン再発行（旧トークン即時無効）
```

## 3.1 ロガー定義XMLの登録（車両ごとに1回、0012 以降）

登録しておくと、Android 端末はペアリング後に定義を自動で取り込む。登録は車両単位なので、同じ車両で端末を登録し直しても再登録は要らない。契約は [logger_definition_delivery_v1](../interfaces/logger_definition_delivery_v1.md)。

- **Web（通常）**：owner でログインし、「車両・端末」→ 車両の詳細 →「ロガー定義XML」でファイルを選んで登録する。置き換え・削除も同じ欄。端末ごとの反映状況もここに出る。
- **CLI（保守）**：`python -m product_v1.logger_definition register --vehicle-id <UUID> --file <path>`。`show` で確認、`remove --confirm-sha256 <sha256>` で削除。owner の `DATABASE_URL` が要る。
- ファイルは 8 MiB 以下・UTF-8・根が `<logger>` のもの。**ECU 定義（`<roms>`）とは別のファイル**。
- XML は第三者の著作物。リポジトリ・共有チャット・公開場所に置かない。
- 登録・置換が端末に届くのは、端末が次に確認したとき（記録中は確認しない）。端末の手元の定義は、Server で削除しても消えない。

## 4. 失敗時の再登録

| 症状（Android 側） | 対応 |
| --- | --- |
| 400（無効・期限切れ・使用済み） | `status` で確認。`pending` が無ければ `issue` で新しいコードを発行 |
| 応答なし・503 `STORAGE_UNAVAILABLE` の後、再送で 400 | 登録は成立したが応答を受け取れなかった可能性。`status` で `consumed` と `device_id` を確認し、その端末が実機に保存されていなければ `credentials revoke` で失効してから `issue` で再発行。既存の稼働端末は失効しない |
| 429 | `Retry-After` 秒待って再入力。攻撃などで全体上限に達し正規利用者が登録できない場合は、原因を確認したうえで `python -m product_v1.enrollment reset-rate-limit` |
| 403 `HTTPS_REQUIRED` | URL が https か、プロキシの `X-Forwarded-Proto` と `ROMLOGGER_TRUSTED_PROXIES` を確認 |
| 503 `ENROLLMENT_UNAVAILABLE` | `ROMLOGGER_ENROLLMENT_SECRET` を設定して api-v1 を再起動 |

## 5. 試行制限の性質

- 計数は PostgreSQL（`v1_enrollment_attempts`、1分単位の枠を直近10分ぶん合算）に保存するため、uvicorn worker を増やしても再起動しても共有・維持される。送信元アドレスは HMAC 化して保存する。IPv6 は /64 単位で1送信元として数える。
- 送信元の上限を先に判定し、送信元で止められた要求は全体の枠を消費しない。全体上限に達すると正規利用者も待たされる（総当たり防止を優先）。
- 信頼済みプロキシ未設定では全要求がプロキシの1アドレスとして数えられるため、より厳しい（実質全体10回／10分）。
- 既定値での総当たり成功確率：有効なコード1件・5分の有効期間に対し最大30回の試行で 30/10^8。
- MCP の `/register`（DCR）の rate limit とは別物。

## 6. 公開前ゲート

- [ ] `ROMLOGGER_ENROLLMENT_SECRET` を本番用に生成し、`.env.production` 等の非コミット領域にのみ保存
- [ ] TLS 終端プロキシ経由でのみ到達でき、`ROMLOGGER_TRUSTED_PROXIES` が最小範囲
- [ ] `ROMLOGGER_ENROLLMENT_ALLOW_HTTP` が未設定
- [ ] プロキシのアクセスログに要求本文を記録しない設定
- [x] 本番 DB ロール（`db_roles` POLICY）に新表と `v1_devices` INSERT を追加済み（`db_roles check` で確認）
- [ ] §1 の curl 確認で 400 が返る
