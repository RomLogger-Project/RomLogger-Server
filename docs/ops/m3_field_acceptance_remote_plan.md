# 停車受入での遠隔計測変更：Server 側手順（M3、準備のみ）

| 項目 | 内容 |
| --- | --- |
| 状態 | 2026-12-21 作成。**手順の準備だけで、本番では未実施・未承認**。本番 Server の更新（M3 の migration 0010 と新イメージ）と、この手順の実施には、それぞれ所有者の明示承認が必要 |
| 前提 | Android 側の統合 Field Test APK（S4-B／S5-A）。固定プロファイルの読取確認に合格した同じ停車セッションの中で行う。基本読取に失敗したら、この手順は実施しない |
| 範囲 | ECU の**読み取り項目と周期の変更だけ**。ECU 書込み・制御・任意 raw 命令は存在しない |
| 契約 | [measurement_plan_v1.md](../interfaces/measurement_plan_v1.md)、wire v1 1.3.0（`applied_plan_revision_id`／`observed_profile_revision_ids`） |

## 0. 有効化の条件（Server だけでは有効にならない）

配送には次のすべてが必要です。どれか1つでも欠ければ配送されません。

1. api-v1 で `ROMLOGGER_ENABLE_COMMAND_CLAIM=true` と `ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true`。本番 compose では `"false"` に固定されていて `.env.production` では変えられないため、`compose.field-acceptance.yaml` を**明示的に重ねたときだけ**有効になります。
2. 対象の端末1台に、操作者が CLI で `plan_delivery_mode='simulated'` を付けていること。名前は「模擬」のままですが、ここでは「計画配送を許可した端末」という意味です。付けるのは所有者が許可した試験端末だけです。
3. 計画が明示承認されていること（内容ハッシュ先頭12桁の復唱、期限付き）。そのうえで、その端末に `issue` されていること（短い `--expires-in`）。
4. Android 側で、所有者がその試験セッションだけ遠隔適用を有効にしていること。LocalSafetyGate、ユーザー停止の優先、項目数・周期の上限は Android 側で独立に効きます。

## 1. 受入の開始前（所有者が確認）

- [ ] 対象 APK（Actions の SHA）、車両、端末 ID、試験範囲（遠隔計測変更を含む）を所有者が確認し、明示的に許可した
- [ ] 固定プロファイルの読取が合格している
- [ ] 本番 Server が M3 対応版である（DB 0010、api-v1／product-mcp の新イメージ、同じ更新窓で入れ替え済み）
- [ ] 停車中であること

## 2. 手順（本番ホスト、ops プロファイル）

```bash
# 2.1 配送を有効化（このセッションのあいだだけ）
docker compose -f compose.production.yaml -f compose.field-acceptance.yaml --env-file .env.production up -d api-v1

# 2.2 試験端末1台だけに配送を許可
docker compose -f compose.production.yaml --env-file .env.production --profile ops run --rm ops \
  python -m product_v1.measurement.cli --operator OWNER simulated-device --device-id <DEVICE> --on

# 2.3 下書き：音声／LLM から MCP submit_plan_draft（または CLI draft）。plan_revision_id を控える
# 2.4 承認：内容とハッシュを確認して復唱
... cli --operator OWNER show    --plan-revision-id <P>
... cli --operator OWNER approve --plan-revision-id <P> --confirm-hash <12桁> [--accept-unverified] --approval-seconds 1800
# 2.5 配送指示（短い期限）
... cli --operator OWNER issue --plan-revision-id <P> --device-id <DEVICE> --expires-in 300
# 2.6 状態確認：MCP get_plan_status（または cli status）で accepted / delivery / application / quality を個別に確認
```

`quality=observed` は、Server が適用報告の後に受け取った観測で、計画の全項目が同一 run 内にそろった場合だけです。実車データでは `synthetic=false` になります。

## 3. 終了（必ず実施）

```bash
... cli --operator OWNER revoke --plan-revision-id <P> --reason "field acceptance end"
... cli --operator OWNER simulated-device --device-id <DEVICE> --off
docker compose -f compose.production.yaml --env-file .env.production up -d api-v1   # override を外して false に戻す
docker compose -f compose.production.yaml --env-file .env.production exec -T api-v1 \
  python -c 'import os;print(os.environ["ROMLOGGER_ENABLE_COMMAND_CLAIM"], os.environ["ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"])'   # false false
```

Android 側も遠隔適用を無効に戻します（所有者の操作）。

## 4. 異常時

- 端末がユーザー停止・安全ゲートで拒否した場合：`rejected`／`failed` が報告されます。Server から再送はしません。
- 適用中に通信断・再起動があった場合：`unknown` になり、同じ端末への以後の配送は止まります。所有者が端末の実際の状態（適用済みか、旧設定のままか）を確認してから、`resolve-unknown --command-id <C> --as failed|cancelled --reason "<確認内容>" --device-state-checked` で終結します。成功扱いにはなりません。続ける場合は、新しい計画を承認して改めて `issue` します。
- 停止したいとき：Android 側でのローカル停止が最優先です。Server 側は §3 を実施します。
