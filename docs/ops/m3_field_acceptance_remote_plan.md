# 停車受入での遠隔計測変更：Server 側手順（M3、準備のみ）

| 項目 | 内容 |
| --- | --- |
| 状態 | 2026-12-21 作成。**手順の準備だけで、本番では未実施・未承認**。本番 Server の更新（M3 の migration 0010 と新イメージ）と、この手順の実施には、それぞれ所有者の明示承認が必要 |
| 前提 | Android 側の統合 Field Test APK（S4-B／S5-A）。固定プロファイルの読取確認に合格した同じ停車セッションの中で行う。基本読取に失敗したら、この手順は実施しない |
| 範囲 | ECU の**読み取り項目と周期の変更だけ**。ECU 書込み・制御・任意 raw 命令は存在しない |
| 契約 | [measurement_plan_v1.md](../interfaces/measurement_plan_v1.md)、wire v1 1.3.0（`applied_plan_revision_id`／`observed_profile_revision_ids`） |

> 日常の常設配送は [plan_delivery.md](plan_delivery.md)（#151）。常設配送を有効にした環境では、§2.1 の override と §3 の「override を外す」は使わない。

## 0. 有効化の条件（Server だけでは有効にならない）

配送には次のすべてが必要です。どれか1つでも欠ければ配送されません。

1. api-v1 で `ROMLOGGER_ENABLE_COMMAND_CLAIM=true` と `ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY=true`。この一時手順では `compose.field-acceptance.yaml` を**明示的に重ねて**有効にします（2026-12-22 の #151 より前は、これが本番で有効にする唯一の方法でした）。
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
- 適用中に通信断・再起動があった場合：lease の期限前なら次の claim で `unknown`、端末が `received`／`applying`／`applied_unverified` を報告した後に沈黙した場合はその状態のままになり、どちらでも同じ端末への以後の配送は止まります（自動再配送しない）。所有者が端末の実際の状態（適用済みか、旧設定のままか）を確認してから、`resolve-unknown --command-id <C> --as failed|cancelled --reason "<確認内容>" --device-state-checked` で終結します。`received`／`applying`／`applied_unverified` はコマンドの期限（`issue --expires-in`、既定 900 秒、受入では 300 秒）を過ぎてからでないと終結できません。成功扱いにはなりません。続ける場合は、新しい計画を承認して改めて `issue` します。
- 停止したいとき：Android 側でのローカル停止が最優先です。Server 側は §3 を実施します。

## 5. 本番更新（M3 を入れる更新窓。所有者の承認後）

M3 は migration `0010_command_resolutions`（表の追加のみ）を含み、`store.SCHEMA_VERSION` の完全一致検査により、DB 0010 と api-v1／product-mcp の新イメージは同じ更新窓で入れ替えます。Web は 0010 を許可済みの版にします。

1. **書込み停止**：外部入口（TLS 入口／Cloudflare 等）で api-v1・product-mcp・Web 管理 API への到達を一時遮断し、Web 管理操作（車両・端末・ペアリング・計画承認）も行わない。続けて api-v1・product-mcp・admin-api を止める。Android は送信できず端末内に保持し、再開後に再送する（ACK されないので欠損しない）。
2. **バックアップ**：`scripts/ops/romlogger_backup.sh` を実行し、`pg_restore --list` で読めることを確認。停止時点の各表の件数を控える（`v1_records`／`v1_values`／`v1_devices`／`v1_mcp_subjects` など）。
3. **migration と新イメージ**：db-setup（`migrate upgrade`／`check`／`db_roles apply`）→ api-v1／product-mcp の新イメージで起動。**外部入口は遮断したまま**。配送フラグは `false` のまま（override は使わない）。
4. **内部の非破壊 smoke と 0009 からの移行確認**（外部入口は遮断したまま、ホスト内から）：`migrate check` が `0010_command_resolutions`、`db_roles check` が通る、api-v1／product-mcp の health と認証失敗時の 401、控えた件数が不変、Web（閲覧）が起動する。テレメトリの書込みや管理操作はしない。
5. **再開判断と再開境界**：4 がすべて通ったら外部入口を開けて書込みを再開する。**最初の実 ACK（Android からのバッチ受理）またはWeb 管理操作の最初の変更を再開境界**とし、その時点で既存端末トークンでの ACK と MCP 接続（既存 subject・権限）を確認する。4 が通らなければ、**再開境界の前に限り** 2 のバックアップへ復元し旧イメージで再開する（この時点では新しいデータがないので失うものがない）。
6. **再開後のロールバック方針**：再開境界を過ぎた後は、旧バックアップを復元しない（再開後に受け取ったテレメトリ・登録・監査が失われる）。不具合時は配送フラグ・端末の配送許可を外す、または修正版で前進する。どうしても 0009 へ戻す場合は、再開後のデータを退避・再投入する計画を所有者と決めてから行う。0010 には自動 downgrade がない。
