# 車両ごとの権限 契約 v1（vehicle_access_v1）

| 項目 | 内容 |
| --- | --- |
| 契約版 | 1.0（2026-12-25、[#192](https://github.com/RomLogger-Project/RomLogger-Server/issues/192)） |
| 目的 | 1台のサーバーに友人の車両も集め、利用者ごとに見える車両とできることを分ける |
| 実装 | `product_v1/vehicle_access.py`（変更できること）、`webconsole/backend/romlogger_web/vehicle_access.py`（見えるもの）、`product_mcp/authz.py`（AI）、migration `0019_vehicle_access` |
| 対象外 | 誰でも登録できる公開サービス、役割の自作、グループ、本人による利用者登録 |

例の値はすべて合成です。

## 1. 考え方

- 権限は「誰が・どの車両に・どの役割で」の1行で表す。データは車両に付いていき、車両を使える人はその車両の過去の記録もすべて見られる。
- **行が無ければ何も見えない。** 期限切れも行が無いのと同じ。
- オーナーは行を持たず、すべての車両とサーバー設定を扱う。
- 端末は車両に属する。人の権限と端末のトークンは別で、人の共有をやめても端末は止まらない（§6）。

## 2. 役割

| できること | オーナー | 車両の管理者 `manager` | 車両の閲覧者 `viewer` |
| --- | --- | --- | --- |
| 記録の閲覧、解析、CSV・ZIP | すべての車両 | 共有された車両 | 共有された車両 |
| 位置情報（§3） | ○ | ○ | 「見せる」のときだけ（既定は見せない） |
| 端末の登録・名前・失効、遠隔変更の許可、表示名、ロガー定義XML | ○ | ○ | × |
| 計測計画、車載表示 | ○ | ○ | × |
| 車両の追加 | ○ | ○（追加した車両の管理者になる） | × |
| 閲覧者への共有 | ○ | ○ | × |
| 管理者への共有とその変更 | ○ | × | × |
| 車両の削除・復元 | ○ | × | × |
| 利用者、ログイン方法、サーバー設定、AI 接続の設定 | ○ | × | × |
| AI からの閲覧（§5） | AI 接続の画面で許可した車両 | 「AI」を許可したとき | 「AI」を許可したとき |
| AI からの計測変更・車載表示・記録開始 | 同上 | 「AI」を許可したとき | × |

- 整備工場などに記録だけ渡すときは、閲覧者にして期限を付ける。
- 役割は3つに固定する。操作ごとの可否は `ROLE_ALLOWS` と管理 API の `require_manager`／`require_owner` で決め、画面からは編集できない。
- 追加の権限（位置情報、AI、期限）は役割ではなく、共有1件ごとの値にする。

## 3. 位置情報

`show_position` が false の閲覧者には、緯度・経度（`gnss.latitude`、`gnss.longitude`）の値を渡さない。

| 場所 | 動き |
| --- | --- |
| 走行履歴 `/api/vehicles/{vid}/trips…` | 走行の一覧は返し、地図の線と始点・終点は空にする。`show_position: false` |
| 現在値・グラフ・比較・分布・相関 | 緯度・経度は、もともと誰にも返さない |
| CSV・ZIP | 緯度・経度を含まない。`include_position` を付けると 403 `position_not_shared` |
| MCP | 緯度・経度の値を返さず、名指しすると `position_not_shared` |

項目の一覧には、緯度・経度という**項目名**だけが残る。速度、方位、高度は対象外なので、走り方から場所を推測できる可能性は残る。

## 4. API

### 4.1 一覧（Web、読み取り）

`GET /api/vehicles/{vid}/access`：オーナーとその車両の管理者だけ。

```json
{"items": [{"user_id": "u-0001", "username": "garage", "disabled": false, "role": "viewer",
  "show_position": false, "allow_ai": false, "expires_at": "2027-01-31T14:59:59Z",
  "expired": false, "active_devices": 0}]}
```

- `username` は、Web の利用者から削除された人なら null。`active_devices` はその人が登録した、失効していない端末の数。

`GET /api/vehicles/{vid}/access/user?username=`：完全に一致する利用者の `{"user_id","username"}`。無い・無効は 404 `user_not_found`、オーナーは 409 `user_is_owner`。管理者に利用者の一覧は見せない。

`GET /api/vehicles` の各車両には `access: {"role","show_position"}` が付く。共有されていない車両は、一覧に出さず、どの読み取りでも 404（存在しない車両と同じ応答）。

### 4.2 変更（管理 API）

| API | 本文 |
| --- | --- |
| `POST /admin/v1/vehicles/{vid}/access` | `{"user_id","role","show_position"?,"allow_ai"?,"expires_at"?}`。同じ人の行は置き換える |
| `POST /admin/v1/vehicles/{vid}/access/remove` | `{"user_id"}`。行が無くても 200 |

- 200 `{"status":"ok"}`。管理者が管理者の行を作る・変える・消すと 403。過去の期限は 422 `expiry_in_past`。管理者の `show_position` は常に true。
- 監査 `vehicle.share`・`vehicle.unshare`。操作と同じトランザクションで記録し、相手のIDは残さない。
- 変更と期限切れは、次の要求から効く（権限を cache しない）。

### 4.3 管理 API の呼び出し主体

Web は、オーナー以外の管理操作も `role: "viewer"` の assertion で転送する。管理 API は `sub`（`web:<user_id>`）から管理している車両を引き、1台も無ければ 403、管理していない車両は 404 にする。Web の画面表示は案内で、判定は管理 API が行う。

## 5. AI（MCP）

- このサーバーの利用者でログインする構成（`MCP_AUTH_PROVIDER=local`）で、オーナー以外は `v1_vehicle_access` の `allow_ai` の行だけを使う。閲覧者は読み取り、管理者は加えて計測変更・車載表示・記録開始。
- オーナーかどうかは、Web のトークン検査が返す `web_role` で毎回判定する。`owner` 以外の値や欠落はオーナーとして扱わない。
- オーナーと外部 IdP の利用者は従来どおり `v1_mcp_*` の付与を使う。
- **0019 より前にオーナー以外の利用者へ付けた `v1_mcp_*` の付与は使われなくなる。** 車両の共有で「AI」を許可し直す。

## 6. 端末と、共有をやめるとき

- ペアリングコードを発行した利用者を、端末の `registered_by` に残す（CLI での発行と、それ以前の端末は null）。
- 共有をやめても、その人が登録した端末は送信を続けられる。画面はその台数を表示し、端末の一覧から失効できるようにする。記録を失わないため、自動では失効しない。
- 車両を削除しても行は残り、復元すると元の共有に戻る。削除中は誰からも見えない。

## 7. 1台のスマホで複数の車両を使う場合

Android と BLE アダプターの組み合わせでは、1台のスマホで複数の車両を記録することがある。

**結論：Server の契約は変えない。スマホが車両ごとの登録を複数持ち、使い分ける。**

- 端末の登録は「スマホ×車両」で1件。同じスマホでも車両ごとにペアリングし、別の `device_id` とトークンを受け取る。
- 記録は始めた時点の車両に結び付け、送信時もその車両の登録を使う。Server は、トークンの車両と違う `vehicle_id` を 403 で拒否する。
- 1つの登録で複数の車両に送れるようにはしない。友人の車両だけを失効できなくなり、登録と車両の組み合わせの誤りを Server で拒否できなくなるため。

Android は [RomLogger-Android#103](https://github.com/RomLogger-Project/RomLogger-Android/pull/103)（2026-12-25 に main へ統合）で、この形に対応した。車両ごとに登録を持ち、記録する車両は手で切り替える。使っていない車両の未送信の記録も、その車両の登録で送る。計測の変更、車載表示、記録開始の指示は、使用中の車両だけが受け取る。

同じアダプターを別の車両に付け替えて切替を忘れると、前の車両の記録になる。登録と車両IDの組は正しいため、Server では検出できない。取り違えの防止と2台での結合確認は [RomLogger-Android#105](https://github.com/RomLogger-Project/RomLogger-Android/issues/105) で扱う。

## 8. DB（0019）

`v1_vehicle_access`：`user_id`（Web の利用者ID）、`vehicle_id`、`role`、`show_position`、`allow_ai`、`expires_at`、`created_at`、`updated_at`。主キーは `(user_id, vehicle_id)`。ほかに `v1_enrollment_codes.issued_by` と `v1_devices.registered_by` を追加する。

| ロール | 権限 |
| --- | --- |
| `romlogger_admin` | 読み取り、追加、変更、削除 |
| `romlogger_mcp`、`romlogger_web` | 読み取りだけ |

利用者の名前とパスワードは Web の auth store にあり、PostgreSQL には ID だけを置く。利用者を削除しても行は残るが、ID は再利用しないので誰の権限にもならない。

## 9. 導入時の注意

- 更新前からいる「閲覧者」は「利用者」と表示され、**共有するまでどの車両も見えない**。更新したら、オーナーが車両の詳細画面で共有する。オーナーの使い方は変わらない。
- 手順は [Web の運用手順 §6.5.6](../../webconsole/docs/ops/operations.md)。
