# features/vehicles — 車両・端末・ペアリング（W3-B）

管理 API 契約 [admin_api_v1.md](../../../../../docs/interfaces/admin_api_v1.md)（v0.1）の UI。呼び出しは `shared/adminClient.ts`（Web backend の `/api/admin/*` 転送）経由だけで、管理 API へ直接は接続しません。

| ファイル | 役割 |
| --- | --- |
| `index.ts` | FeatureDef（`requiresAdmin: true`、メニュー「車両・端末」、ルート 3 件） |
| `api.ts` | 契約の型と呼び出し。ID は UUID 検査してからパスに入れる。TTL 60〜900 秒を事前検査 |
| `rules.ts` | 表示名の入力規則、状態ラベル、エラーコード→案内文（Vue 非依存、単体試験あり） |
| `useAdminMe.ts` | `/admin/v1/me`（`features.enrollment` で発行ボタンを無効化） |
| `pages/` | 車両一覧 `/vehicles`、端末一覧 `/vehicles/devices`、車両詳細 `/vehicles/:vehicleId` |
| `components/LoggerDefinitionCard.vue` | ロガー定義XMLの登録・置き換え・削除と端末への反映状況（[契約](../../../../../docs/interfaces/logger_definition_delivery_v1.md) §4）。元のバイト列を base64 で送り、文字として読まない |
| `components/` | 登録・改名、コード発行、端末失効の各ダイアログ、表、`AdminGate`（管理 API が `ok` 以外なら操作を出さない） |
| `mock/adminMock.ts` | 契約どおりに振る舞うメモリ内の模擬 API（単体試験と Playwright 用。アプリからは import しないので配布物に入らない） |

## 守っていること

- ペアリングコード平文は `IssueCodeDialog` のローカル状態にだけ置き、閉じる・期限切れ・アンマウントで消去する。URL・store・localStorage・console に出さない。E2E のスクリーンショットではマスクする。
- 車両 ID・端末 ID はユーザーに入力させない（一覧から選ぶ）。端末の手動登録・トークン表示・削除の操作は置かない。
- 端末失効は確認チェック必須。サーバー側でも `confirm_device_id` で同じ ID を確認する。
- 業務ルール（期限・単回使用・自動取消）は Server 側。UI は入力上限を早めに知らせるだけ。

## 試験

- `npm test`：`rules.test.ts`、`api.test.ts`（実 `adminClient` ＋ fetch を模擬 API に差し替え）
- `npx playwright test e2e/vehicles.spec.ts`：実 Web backend の閲覧 API はそのまま、`/api/status.admin` と `/api/admin/*` だけを模擬 API に差し替える。実管理 API との結合は W5。

## 実 API に切り替えるとき

コードの切替は不要（常に `/api/admin/*` を呼ぶ）。契約が v0.1 から変わったら `api.ts` の型、`mock/adminMock.ts`、試験を同じ PR で揃える。
