# 能力情報（IF-004）の送信と選択 v1

- 対象：`PUT /api/agent/v1/capability-snapshots/{snapshot_id}`（S11、#71 / #154、FR-CAP-001〜005）
- 位置づけ：[wire v1 IF-004](server_agent_wire_v1.md) の詳細。**API・JSON の形・DB は変えていない。** 決めたのは、Server がどの一覧を「いま計測できる項目」とみなすか（§3）。
- 合成例：[examples/capability_snapshot_v1.json](examples/capability_snapshot_v1.json)（OpenAPI の schema との一致を試験で確認）
- 使われ方：一覧 `list_plannable_parameters` → 要求 `apply_measurement_plan` → 結果 `get_plan_status`（[計測計画 v1](measurement_plan_v1.md)）

## 1. 送る内容

認証は端末トークン（`Authorization: Bearer`）。表にないキーを含むと 422 で全体を拒否する。

| キー | 必須 | 許容値 |
| --- | --- | --- |
| `snapshot_id`（URL） | ○ | UUID。内容ごとに新しい値 |
| `protocol_version` | ○ | `1` |
| `device_id`・`vehicle_id` | ○ | 登録時に受け取った自分の値。違えば 403 `DEVICE_SCOPE` |
| `logger_version` | ○ | 1〜120文字 |
| `definition_fingerprint` | ○ | 1〜256文字。定義ファイルのハッシュなど。Server に登録した定義XMLを使う端末は、そのファイルの SHA-256（小文字16進64桁）を送る（[定義XMLの配送 §3](logger_definition_delivery_v1.md)。反映状況の照合に使う） |
| `ecu_identity` | — | 256文字まで。分からなければキーごと省く |
| `observed_at` | ○ | 時差付きの日時。その一覧を確かめた時刻（送信時刻ではない） |
| `parameters` | ○ | 0〜1000件。`parameter_id` の重複は 422 `DUPLICATE_PARAMETER` |

`parameters[]`：

| キー | 必須 | 許容値 |
| --- | --- | --- |
| `parameter_id` | ○ | 1〜120文字。計測計画で受け取って適用でき、profile と観測でも使う同じ ID |
| `name` | ○ | 1〜256文字 |
| `unit` | ○ | 64文字まで、空文字可。ただし profile の上限が32文字なので**32文字以内**にする。**profile に登録する単位と1文字も違わないこと** |
| `availability` | ○ | §2 の5値 |
| `evidence` | — | 512文字まで。`verified_readable` では必ず付ける |

- **ID の付け方（2026-12-23）**：英数字と `_` `.` `:` `-` だけを使い、64文字以内にする。受信時には検査しないが、これ以外の文字を含む ID は MCP で、64文字を超える ID は Web の分析で読み出せない。標準の12項目は従来の ID（`ecu.engine_speed` など）、ほかは `ecu.`＋定義 ID（`ecu.P104`、`ecu.E12`、`ecu.S20`）。同じ項目を2つの ID で送らない。
- **1つの ID に1つの単位**。定義に換算が複数あっても固定する。`name` は定義の名前のまま送る（Web の分析が名前でも照合する）。
- 送るのは ECU 項目だけ。`gnss.*`・`imu.*` は固定表から Server が一覧に加えるので、送っても無視する。
- 単位の食い違いは PUT では検出できない。計画の単位は一覧から取るため、端末の変換表と違えば端末が `unit_mismatch` で断り、違う単位の profile で適用を報告しても `observed` にはならず `unverifiable` になる。

## 2. 対応可否の決め方

| 値 | 意味 | 一覧 | 要求したとき |
| --- | --- | --- | --- |
| `verified_readable` | **接続中の実 ECU から実際に値を読めた** | `verified: true` | 受付 |
| `possibly_supported` | 定義とアドレスがあり、対応ビットが立っているか不明。まだ読んでいない | `verified: false` | 警告付きで受付 |
| `defined` | 定義にあるだけ（ECU 未接続など） | `verified: false` | 警告付きで受付 |
| `unknown` | 読取りに失敗したなど、判断できない | `verified: false` | 警告付きで受付 |
| `unsupported` | ECU が非対応と答えた、またはこの ECU では使えない | 表示する | 拒否 |

- 定義だけ、対応ビットだけ、**合成・模擬の読取りだけ**では `verified_readable` にしない。Server は申告を検証できないため、守るのは端末側の責任。
- Server は観測を受けても一覧を書き換えない。確認できたら端末が新しい一覧を送る。
- ECU や定義が変わったら、前の ECU で得た `verified_readable` を引き継がない。

Android の `EcuParameterSupport`（main `8d4a494`）との対応案。Server の値にない3つは変換が要る。

| Android | 送る値 |
| --- | --- |
| `verified_readable`（MEASURED の観測だけ） | `verified_readable` |
| `possibly_supported` | `possibly_supported` |
| `not_supported` | `unsupported` |
| `communication_error` | `unknown` |
| `definition_mismatch` | `unsupported` |
| `not_in_definition` | 送らない |

## 3. Server が使う一覧

1. **端末ごとに独立。** 要求の検証には、それを適用する端末自身の最新の一覧だけを使う。ほかの端末の一覧で補わない。
2. 端末を指定しない場面（`list_plannable_parameters`、下書き、手動承認）では、配送を許可した端末が車両に1台だけならその端末の一覧。0台または複数なら、失効していない端末の中で最新の一覧。
3. 「最新」は `observed_at` の順。遅れて届いた古い一覧は保存するが選ばない。端末の時計が進んでいて `observed_at` が受信時刻より後なら、受信時刻とみなす（誤った時計で送った1件が、以後の一覧を隠し続けないため）。
4. **差分ではなく全体の置き換え。** 新しい一覧にない項目は使えなくなる。空の `parameters` は「使える項目がない」。
5. 時間だけでは失効しない。端末の失効で使われなくなる。再登録した端末は新しい `device_id` になるので、必ず送り直す。

一覧がない間、ECU 項目は `list_plannable_parameters` に出ず（`capability_snapshot_id: null`）、要求は `UNKNOWN_PARAMETER` で拒否され、`suggestions` に端末からの報告待ちであることを示す。

## 4. 送る時機と再送

- 送る：端末登録の直後（定義があれば ECU 未接続でもよい）、定義の変更時、ECU の接続・変更時、対応可否が変わったとき（新しく読めた項目はまとめてよい）、サーバーや車両の設定を切り替えたとき。変化がなければ送らない。
- 遠隔変更の許可が OFF でも受け付ける。一覧の送信は計測の変更を許可しない。

| 応答 | 端末の動作 |
| --- | --- |
| 201 `registered`／200 `already_registered` | 完了 |
| 通信断・5xx | **同じ `snapshot_id` と同じ本文**で再送。待ち時間を延ばす |
| 401 | 認証失効。再送を止め、再登録を案内 |
| 403 `DEVICE_SCOPE` | 端末・車両の取り違え。別の宛先へ流用しない |
| 409 `CAPABILITY_SNAPSHOT_CONFLICT` | 同じ ID で内容が違う。最新の内容を新しい ID で送る |
| 422／426 | 内容の誤り／版が違う。同じ本文を再送しない |

一覧の送信に失敗しても、記録と観測の送信は止めない。再送待ちは最新の1件だけでよい。

## 5. 受入試験

| 対象 | 場所 |
| --- | --- |
| ペアリング登録から HTTP 登録・一覧・要求・適用・観測まで、再送・更新・後着・時計ずれ・複数端末・失効・別車両・不正値・単位・容量 | `tests/test_product_v1_capability_acceptance.py` |
| 認証付き MCP での一覧→要求→結果 | `tests/acceptance/test_acceptance_s4_mcp.py` |

```bash
createdb rl_ci && export DATABASE_URL=postgresql://USER:PW@127.0.0.1/rl_ci   # 使い捨て DB
python -m product_v1.migrate upgrade
python -m pytest -q tests/test_product_v1_capability_acceptance.py
```

Android との結合（Android 側の clone で実行。Server は上記を含むコミットを指定）：

```bash
LIVE_SERVER_REPO=<RomRaiderServer の clone> LIVE_SIMULATED_PLAN_DELIVERY=1 \
  bash docs/testing/scripts/live-server-up.sh <Server の SHA>
source <state>/env.sh; export ROMLOGGER_LIVE_CONTRACT=m3
./gradlew :core:test --tests '*e2e.Live*'
bash docs/testing/scripts/live-server-down.sh <state>
```

`LiveCapabilitySyncE2ETest` は、試験コードからは一覧を登録せず、アプリ本体の `CapabilitySync` が送った一覧だけで、一覧に出る → 要求 → 適用 → 全項目の観測（合成なので `observed_synthetic`）まで通ることを確かめる。2026-12-22、Server `b1c781a` と Android `047db36`（`sprint/s11-android-capability`）で PASS。

## 6. 制限

- 配送を許可した端末が複数ある場合、`list_plannable_parameters` はどの端末の一覧かを選べない。要求時の `device_id` 指定では正しい端末の一覧で検証する。1台だけ許可する使い方では起きない。
- Web Console の項目表の「対応状況」は車両内で最新の一覧を表示する（計測計画の画面は本書の選び方に従う）。
