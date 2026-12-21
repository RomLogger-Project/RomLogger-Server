# M3 追加スプリント台帳：遠隔計測プロファイル変更の契約完成

| 項目 | 内容 |
| --- | --- |
| 指示書 | [docs/instructions/2026-12-21_M3_remote_plan_integration.md](../instructions/2026-12-21_M3_remote_plan_integration.md)（branch `instructions/m3-remote-plan-integration`） |
| 基準 | main `dc829377dd62128c97cd7b3305bbbddaad40e320`（#142 W6 マージ後） |
| 統合branch | `sprint/m3-remote-plan-integration`（統括が所有） |
| 対象 Issue | #145（R1 複数センサー照合）、#146（R2 claim の版分離）、#144（R3 unknown 終結）。親 #71 / #128 |
| Android 側 | Issue #60、指示書 `instructions/s5-remote-plan-integration`、S4-A3 証跡（PR #59 @ `aa64999`） |
| 範囲 | CI・クラウド・Ubuntu Lab の隔離 PG16／使い捨て DB・合成端末のみ。実車・実端末・本番 VPS/DB・本番フラグは触らない |

## 1. 担当と PR

| 版 | 担当 | branch | PR | 状態 |
| --- | --- | --- | --- | --- |
| 契約案 v0.1 | 統括 | `sprint/m3-remote-plan-integration` | — | 2026-12-21 Android #60 に共有（**案**） |
| 契約 v1.0（確定） | 統括 | 同上 | #147 | 2026-12-21 確定。§2 の内容で実装（差分は §2.3 の同状態遅延 report の扱いのみ明確化）。契約に関わるコードは `7531e7e` 以降不変 |
| R2 #146 | 統括（同スレッド） | 統合branchに直接コミット | #147 | 実装・試験済み |
| R1 #145 | 統括（同スレッド） | 統合branchに直接コミット | #147 | 実装・試験済み |
| R3 #144 | 統括（同スレッド） | 統合branchに直接コミット | #147 | 実装・試験済み |
| R4 統合 | 統括 | `sprint/m3-remote-plan-integration` → main | [#147](https://github.com/zawa356/RomRaiderServer/pull/147) Draft | CI・Lab PASS、ChatGPT レビュー待ち |

指示書の更新方針（2026-12-21、ブランチ乱立を避け既存の統合ブランチ/Draft PR に集約）に従い、Issue 単位の子ブランチ・子 PR は作らず、Issue ごとのコミットに分けて統合ブランチへ直接積む。独立レビューは統合 Draft PR に対して行う。共有ファイル（`product_v1/api.py`、`product_v1/commands.py`、OpenAPI、`docs/interfaces/*`、migration）は R2→R1→R3 の順に直列で編集する。

## 2. 契約 v1.0（2026-12-21 確定。v0.1 案から意味の変更なし）

すべて wire v1 の**任意追加**。既存キーの意味・必須性・エラーコードは変えない。旧クライアント（新キーを送らない）は従来と同じ挙動になる。
注意：Server の要求モデルは未知キーを 422 で拒否するため、新キーは**確定 SHA 以降の Server にだけ**送る（旧 Server には送らない）。

### 2.1 R2 #146：claim の `applied_plan_revision_id`

```json
POST /api/agent/v1/commands/claim
{
  "protocol_version": 1,
  "device_id": "…", "vehicle_id": "…",
  "current_plan_revision_id": "<承認範囲の照合用。従来の意味>",
  "applied_plan_revision_id": "<端末が実際に適用した計測計画>" ,
  "client_state_revision": "…"
}
```

| `applied_plan_revision_id` | apply（`apply_measurement_plan`）の重複判定 | apply 以外（`suspend_ai_changes` 等） |
| --- | --- | --- |
| キーなし（旧クライアント） | 従来どおり `plan_revision_id IS DISTINCT FROM current_plan_revision_id` | 従来どおり `current_plan_revision_id` と一致 |
| `null`（明示） | 端末は計測計画を未適用。`current_plan_revision_id` に関係なく、他の全ゲートを満たせば配送 | `current_plan_revision_id` と一致（従来どおり） |
| UUID | `plan_revision_id = applied_plan_revision_id` の apply は配送しない（適用済み） | `current_plan_revision_id` と一致（従来どおり） |

- 推奨：Android は `current_plan_revision_id` に直近 reconcile の `server_expected_plan_revision_id`（承認済み計画）、`applied_plan_revision_id` に `CommandJournal.appliedPlanRevisionId` を送る。これで新しく承認された計画の task に対する `suspend_ai_changes` が、端末の適用前でも配送される（BLOCKED-2 の解消）。
- Server は `applied_plan_revision_id` を**重複配送の抑止にだけ**使い、適用成功・品質の証拠にしない。claim が来ないこと・来ることを適用成功とみなさない。未知・他車両の値は「適用済み計画と異なる」扱い（422 にしない）で、承認・期限・失効・模擬端末の各ゲートは変わらない。
- 既存の lease 再取得（同じ command_id を返す）と、未解決コマンドがある間は新規配送しない規則は不変。

### 2.2 R1 #145：apply report の `observed_profile_revision_ids`

```json
POST /api/agent/v1/commands/{command_id}/report
{
  "protocol_version": 1, "device_id": "…", "vehicle_id": "…",
  "command_id": "…", "report_id": "…", "state": "applied_unverified",
  "observed_profile_revision_id": "<ECU revision（従来キー、任意に）>",
  "observed_profile_revision_ids": ["<ECU revision>", "<GNSS revision>", "<IMU revision>"],
  "reported_at": "2026-12-21T09:00:00+09:00"
}
```

- `apply_measurement_plan` の `applied_unverified`／`verified` は、`observed_profile_revision_id` か `observed_profile_revision_ids` の**少なくとも一方**が必須（どちらも無ければ従来どおり 422 `OBSERVED_PROFILE_REQUIRED`）。
- `observed_profile_revision_ids`：1〜3 件、重複なし、各要素はこの端末**かつ**この車両に登録済み（無ければ 422 `UNKNOWN_PROFILE_REVISION`）、`sensor_kind`（省略は ecu）ごとに 1 件まで（422 `OBSERVED_PROFILE_SENSOR_DUPLICATE`）。両方送る場合、単数キーは配列に含まれること（422 `OBSERVED_PROFILE_MISMATCH`）。照合対象は両キーの和集合。
- quality（Server 判定、端末の主張とは独立）は**最初の適用報告**の profile 集合と時刻で判定：
  1. 計画の各項目が集合内のちょうど 1 つの profile に、同じ `sensor_kind`・同じ `unit` で含まれること。含まれない → `unverifiable`（`observed_profile_lacks_planned_parameters`）、kind/単位不一致 → `unverifiable`（`observed_profile_parameter_mismatch`）。
  2. 数える観測は従来条件（同車両・同端末・その項目の profile の観測・報告受信以降に受信・端末時刻で `reported_at` 以降に取得）を満たし、さらに**同一 run 内で計画の全項目がそろった**ときだけ `observed`。そろわなければ `awaiting_observations`。別 run・旧 segment・適用前取得の後着は数えない。
  3. 追加キー：`observed_profile_revision_ids`（照合に使った集合）、`run_id`（observed の根拠 run）、`per_sensor[{sensor_kind, profile_revision_id, parameter_ids, observed_parameter_ids, source_kinds}]`。既存キー（`observed_profile_revision_id`、`source_kinds`、`synthetic`、`time_basis` など）は維持。合成は `synthetic=true`。
- 単一 revision の旧クライアントは従来どおり（ECU のみ計画は observed、GNSS/IMU を含む計画は unverifiable のまま）。

### 2.3 R3 #144：unknown の管理者終結（CLI、wire 変更なし）

```
python -m product_v1.measurement.cli --operator NAME resolve-unknown \
    --command-id C --as failed|cancelled --reason "端末で未適用を確認" --device-state-checked
```

- 対象は `status='unknown'` のコマンドだけ（他は `conflict`）。`verified`／`applied_unverified` には変えられない。自動再実行しない。`--device-state-checked`（端末実状態を確認した旨の明示）と理由 1〜500 文字が必須。
- 終結は追記専用の新表 `v1_command_resolutions`（migration `0010`、down=`0009`）に記録し、同一トランザクションで状態を更新。車両行ロックで端末 report と直列化。
- 終結後に届いた端末の遅延 report は、異なる状態なら 409 `COMMAND_STATE_CONFLICT`（Android は再送しない）、同じ状態なら状態不変のまま監査 report として 200。同じ `report_id` の再送は従来どおり `already_recorded`。
- 終結により同端末の claim 停止が解け、**新しく明示承認・発行された**コマンドだけが配送される（終結したコマンドの再配送はない）。`get_plan_status.commands[]` に任意 `resolution{by:"operator", previous_status, resolved_status, resolved_at}` を追加（理由本文は返さない）。
- Android は終結を知らないため、端末側の unknown は従来どおり利用者確認（`acknowledgeUnknownByUser`）でローカルに解消する。

## 2.4 後続（P2/P3、別 Issue 候補）

- resolve-unknown を管理 API／Web から使う場合、admin ロールに `v1_command_resolutions` の INSERT が必要（現状は CLI＝owner 接続のみ、admin は SELECT）。
- （解消済み）`received`／`applying`／`applied_unverified` で沈黙した場合の終結は #147 レビュー P1 で追加（期限後のみ）。

## 3. 受入

| 項目 | 結果 |
| --- | --- |
| ローカル PG16（クラウド） | PASS @ d9beb1e：product_v1 287、acceptance 56（skip 0）、product_mcp 60、webconsole 235。7531e7e で M3＋wire 43 を再実行して PASS |
| 独立レビュー（pr-review-toolkit） | P0/P1 なし。P2/P3 は 7531e7e で対応、残りは §2.4 |
| CI（#147） | 91682de：13 ジョブすべて成功 |
| Ubuntu Lab 隔離 PG16（使い捨てコンテナ、loopback） | PASS @ 7531e7e：migrate upgrade×2・check（0010）、product_v1 288、acceptance 56（skip 0。初回は pg_dump/age/curl 不足の環境起因で失敗→導入後全件 PASS）、M3 合成端末試験 28。後片付け済み。Lab ホストに python3-venv が無いため python:3.12-slim コンテナ内で実行 |
| Android 合成 E2E 照合 | Android 側担当（確定 SHA 共有済み） |

### Android との照合表（S4-A3 BLOCKED → M3）

| S4-A3 | Server M3 | Android 側で必要な対応 |
| --- | --- | --- |
| BLOCKED-1 混在計画が unverifiable | report の `observed_profile_revision_ids` で sensor_kind 別に照合 | applied_unverified に ECU/GNSS/IMU の全 revision を入れる（登録後）。同一 run で全項目を送る |
| BLOCKED-2 suspend が適用前に届かない | claim の `applied_plan_revision_id` | current＝reconcile の `server_expected_plan_revision_id`、applied＝ジャーナルの適用済み計画（未適用は null） |
| BLOCKED-3 unknown を解消できない | CLI `resolve-unknown` | 端末側は利用者確認でローカル解消。終結後の遅延 report の 409 は再送しない |
| 旧 Server 互換 | 新キーは未知キーとして 422 | 1.3.0（本 PR）以降の Server にだけ新キーを送る |

### 受入残（Android 結合で測定）

- 指示書の「claim 2 秒周期」「正常時、承認から記録開始まで 10 秒以内」は Server 単体では**未測定**。Android 結合 E2E で測定・共有してもらう（Server に新しい基盤は追加しない）。

## 4. 記録

- 2026-12-21：統合branch作成（main `dc82937`＋指示書）。契約案 v0.1 を作成し Android #60 に共有（cdf60ee）。
- 2026-12-21：R2/R1/R3 実装、独立レビュー対応、#147 作成、CI・Lab PASS。停車受入の Server 手順 `docs/ops/m3_field_acceptance_remote_plan.md` と `compose.field-acceptance.yaml` を準備（既定無効、本番未実施）。
- 2026-12-21：ChatGPT レビュー（f52c471）P1：沈黙した received/applying/applied_unverified を期限後に終結可能にした（0010 の CHECK を拡張、未マージの新規 migration のため編集）。本番更新・ロールバック手順を ops 文書 §5 に追記。
- 2026-12-21：指示書更新（`2a75e37`、アジャイル優先・統合ブランチ集約・同一停車受入の準備）を取り込み、子ブランチ方式をやめた。
