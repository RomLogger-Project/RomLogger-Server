# ロガー定義XMLの登録と配送の契約 v1

| 項目 | 内容 |
| --- | --- |
| 版 | **1.1**（2026-12-22。1.0 から §3 の端末の手順だけを明確化。API は同じ）。Android 案（`d4cb645`）と Server 案（`b241d50`）を統合した。以後は後方互換の追加だけにする |
| 対象 | Server（登録・保管・端末 API）と Android（取得・検証・保存） |
| 目的 | 所有者が PC で1回だけ登録し、車載機はペアリング後に自動で取り込む |

定義XMLは RomRaider 形式のロガー定義（`<logger>`、2〜3 MB）で、第三者の著作物。**公開しない。** 実物をリポジトリ・試験データ・CI・ログに入れず、試験は自作の合成定義で行う。

## 1. 原則

- 登録・置き換え・削除は、認証済みの所有者だけが行う。**MCP（AI）からは登録も取得もできない。** 公開URL・共有リンクは作らない。
- 取得できるのは、有効な端末トークンを持つ端末だけ。返すのは、その端末の車両に登録した現在の1件だけ。**登録は車両ごと**で、端末を登録し直しても同じ車両なら再登録は要らない。
- Server は受け取ったバイト列を**変更せずに**保存し、そのまま返す（改行・文字コード・DOCTYPE・BOM も変えない）。版は内容の SHA-256 で識別する。
- 端末は必ず自分でも検証し、合格したものだけを保存する。取得や検証に失敗しても、手元の定義と計測に影響させない。
- 既存 API・既存の応答は変えない。`commands/*`・`reconcile`・`display/*` とは独立する。遠隔変更の許可（計測・表示の変更）は不要。

## 2. 端末 API

認証は既存の端末トークン（`Authorization: Bearer`）。エラーは wire v1 の共通形式。

### 2.1 確認 `POST /api/agent/v1/logger-definition/check`

要求（本文上限 16 KiB）：

```json
{"protocol_version": 1, "device_id": "<UUID>", "vehicle_id": "<UUID>"}
```

応答 200（未登録）：

```json
{"status": "none", "definition": null}
```

応答 200（登録あり）：

```json
{"status": "available",
 "definition": {
   "sha256": "<小文字16進64桁>",
   "size_bytes": 2345678,
   "file_label": "logger_example.xml",
   "registered_at": "2026-12-22T13:00:00Z"}}
```

| キー | 内容 |
| --- | --- |
| `sha256` | **元のバイト列**の SHA-256。版の識別子と破損検査を兼ねる |
| `size_bytes` | 元のバイト数。1〜8,388,608（8 MiB） |
| `file_label` | 表示用のファイル名。1〜128文字、制御文字なし。パスとして使わない |
| `registered_at` | 現在の内容になった時刻（RFC 3339）。表示用で、判定には使わない |

応答に知らないキーがあっても端末は無視する。読み取りだけで状態を変えない。何度呼んでも同じ。`none` は「登録がない」だけを表し、**端末は手元の定義を消さない**。

### 2.2 取得 `GET /api/agent/v1/logger-definition/{sha256}/content`

応答 200：本文は元のバイト列。`Content-Type: application/xml`、`Cache-Control: private, no-store`。`Content-Length` を付けることを推奨。JSON や base64 で包まない。

- `Accept-Encoding: gzip` があれば gzip で返してよい（任意、通信量の削減）。`sha256` と `size_bytes` は常に展開後の値。
- Range・分割・再開は設けない。途中で切れたら最初から取り直す。リダイレクトしない（端末は追わない）。
- `{sha256}` が、その端末に割り当てた現在の版と違えば 404 `DEFINITION_NOT_FOUND`。過去の版や別車両の版の有無は区別して伝えない。

### 2.3 応答と端末の動作

| 応答 | 意味 | 端末の動作 |
| --- | --- | --- |
| 確認が 404（コードを問わない） | この機能のない Server（現行 main は `{"detail":"Not Found"}` を返す） | 確認を止め、手動の読み込みを案内。アプリ再起動か接続先の変更後に再び試す |
| 200 `none` | 未登録 | 「Serverに未登録」と表示。後で再確認 |
| 取得が 404 `DEFINITION_NOT_FOUND` | 確認の後に置き換わった | 確認からやり直す |
| 401 | トークン無効・失効 | 再送を止め、再ペアリングを案内 |
| 403 `DEVICE_SCOPE` | 端末・車両の不一致 | 再送を止める |
| 422／426 | 要求の誤り／版が違う | 同じ要求を繰り返さない |
| 429・5xx・通信断・途中切断 | 一時的 | 間隔を延ばして再試行。`Retry-After` に従う |
| 長さか SHA-256 が不一致 | 破損 | 採用せず破棄し、間隔を延ばして再試行 |

## 3. 端末の動作（Android）

1. 記録中は確認も取得もしない（適用できず、計測値の送信を遅らせるため）。取得中に記録が始まったら中断し、後でやり直す。確認が終わっていなくても記録の開始は待たせず、手元の定義で始める。
2. ペアリング直後、アプリ起動後、設定画面の「Serverから取り込む」で確認する。ほかに自動で確認するときは、使える定義が手元にない間は15分以上、ある間は1時間以上あける。
3. 手元の使える定義、または最後に処理した版と `sha256` が同じなら取得しない。ただし、使える定義が手元にない場合（保存ファイルの破損など）は、最後に処理した版でも取得し直す。6 で不採用にした版はこの例外に含めない。
4. 違えば取得し、長さ・SHA-256・定義の形式を検査して、合格したら置き換える。保存は原子的に行い、失敗したら前の定義を使い続ける。以後は圏外でも使える。
5. 自動適用は、最後に処理した版と違う版が来たときだけ行う（A→B→A と戻された場合の A は適用する）。利用者が端末で別のXMLを手動で選んだ場合、Server の版が変わるまで手動の選択を優先する。
6. 形式の検査で不採用にした版は、Server の版かアプリの版が変わるまで取り直さない。理由は端末に表示する。
7. 適用の報告 API は設けない。適用後の能力情報（[IF-004](capability_snapshot_v1.md)）の `definition_fingerprint` が、使っている定義の SHA-256（小文字16進64桁）になる。Server はこれを現在の `sha256` と比べれば、端末に届いたかを画面に表示できる。

## 4. 登録（所有者）

### 4.1 管理 API（Web Console が使う）

認証・CSRF 対策・エラー形式は[管理 API v1](admin_api_v1.md)のまま。変更は POST と JSON だけ。

| 操作 | 本文 | 結果 |
| --- | --- | --- |
| `POST /admin/v1/vehicles/{vehicle_id}/logger-definition` | `{"file_label": "…", "content_base64": "…"}` | 登録・置き換え。新しい内容は 201 `registered`、現在と同じ内容は 200 `already_registered`（版も登録時刻も変えない） |
| `GET /admin/v1/vehicles/{vehicle_id}/logger-definition` | — | 現在の定義（本文なし）と、有効な端末ごとの反映状況 |
| `POST /admin/v1/vehicles/{vehicle_id}/logger-definition/remove` | `{"confirm_sha256": "…"}` | 削除。以後の確認は `none`。現在の版と違えば 409 |

- 登録の経路だけ本文上限を 12 MiB に広げる（8 MiB の base64 が入る大きさ）。ほかの管理 API は 64 KiB のまま。
- 反映状況は §3 の 7 の照合による。`current`（一致）、`different`（不一致）、`unknown`（能力情報が未受信）。
- 監査は `logger_definition.register`・`logger_definition.remove`。対象は登録の ID で、ファイル名と内容は記録しない。SHA-256・サイズ・時刻は登録の行に残る。

### 4.2 CLI（ブラウザなし。結合試験と保守用）

Server と同じ環境変数 `DATABASE_URL`（所有者ロール）で実行する。結果は JSON で標準出力に出す。

```
python -m product_v1.logger_definition register --vehicle-id <UUID> --file <path> [--label <名前>]
python -m product_v1.logger_definition show     --vehicle-id <UUID>
python -m product_v1.logger_definition remove   --vehicle-id <UUID> --confirm-sha256 <sha256>
```

`register` は `status`・`definition_id`・`sha256`・`size_bytes`・`file_label`・`registered_at` を含む JSON を返す。拒否は終了コード 1 と `{"error": {"code": …, "message": …}}`。CLI の操作は管理 API の監査表には残らない。

### 4.3 受付時の検査

保存するのは常に元のバイト列。検査に合格しても、端末が独自の検査で不採用にすることはある。

| 拒否する条件 | `code` |
| --- | --- |
| 空、8 MiB 超 | `definition_size` |
| UTF-8 でない（UTF-16、NUL を含む、別の文字コードの宣言） | `definition_encoding` |
| `ENTITY` 宣言を含む | `definition_entity` |
| 整形式の XML でない | `definition_malformed` |
| 根が `<logger>` でない（ECU 定義など） | `definition_root` |

**DOCTYPE は受け付ける**（外部参照の形、内部サブセット付きの形とも）。外部 DTD・外部実体は読み込まない。

### 4.4 保管

- DB の表 `v1_logger_definitions` に置く。DB のバックアップにも含まれるため、バックアップを第三者に渡さない。
- 置き換え・削除をすると、前の版の**本文は消す**。SHA-256・サイズ・時刻の履歴だけを残す。前の版へ戻すときは、ファイルを登録し直す。
- DB ロール：端末 API は読取りだけ、管理 API は登録・削除と本文以外の読取り、MCP と Web の読取りロールは権限なし。

## 5. 導入順と受入試験

1. Server を先に反映する。未対応の Server では、アプリは従来どおり手動の読み込みで動く。
2. Android の CI は、固定した SHA の本物の Server を隔離環境に起動し、§4.2 の CLI で合成定義を登録して取り込みまで通す。
3. 試験項目：未登録、登録→取得の一致（SHA-256・長さ・DOCTYPE 付き・BOM・CRLF、gzip の有無）、置き換え、同一内容の再登録、削除後の `none`、確認と取得の間の置き換え、失効端末 401、別車両の版を取得できない、上限ちょうどと超過、ENTITY・XML 以外の登録拒否、MCP から見えないこと。
4. Android 側の前提：内部サブセット付き DOCTYPE の受理（Android PR #83。main `ccd9319` は拒否する）と、本文取得用に 8 MiB まで読める経路（現行 `OkHttpAgentApi` の応答上限は 256 KiB）。
