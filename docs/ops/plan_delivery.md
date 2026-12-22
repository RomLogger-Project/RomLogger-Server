# 計測計画の常設配送：日常の運用手順（#151）

承認した計測計画（**読み取る項目と周期だけ**）を、許可した端末が自分で取りに来る運用です。ECU への書込み・リセット・制御・FW 更新は存在しません。停車受入のための一時手順は [m3_field_acceptance_remote_plan.md](m3_field_acceptance_remote_plan.md) で、これとは別です。

## 1. 普段の操作（SSH 不要）

1. ChatGPT／Claude に「この項目をこの周期で」と頼み、下書きを作る（MCP `submit_plan_draft`）。Web Console の「計測計画 → 下書きを作成」でもよい。
2. Web Console の「計測計画」で内容・変更前後・未確認項目を見て、表示された12桁を入力して承認する（承認の期限は15分〜24時間）。
3. 同じ画面で、許可した端末へ「配送待ちに登録する」。端末は15分以内に取りに来る必要がある（承認の期限が先ならそこまで）。期限切れになったら、承認中ならもう一度登録できる。
4. 結果を同じ画面か MCP `get_plan_status` で見る。次の3つは別の段階：**配送**（端末が受け取った）、**端末の報告**（端末が適用したと言っている）、**観測確認**（Server が新しい観測で全項目を確認した）。「計画どおりの観測を確認」になるまでは未確認。

やめたいときは、端末側の停止が最優先。Server 側は Web の「承認を取り消す」。

## 2. 配送される条件（すべて必要）

| 条件 | 変更する場所 | 頻度 |
| --- | --- | --- |
| `.env.production` の `ROMLOGGER_PLAN_DELIVERY=true` | 本番ホスト | 最初の1回 |
| 端末ごとの配送許可 | 本番ホストの CLI（§3） | 端末の登録ごとに1回（再ペアリングで端末 ID が変われば再度） |
| 内容ハッシュを復唱した承認（期限内・取消なし・最新） | Web Console | 計画ごと |
| その端末への発行（期限内） | Web Console | 計画ごと |
| 端末側の遠隔許可・安全ゲート | 端末 | 端末の仕様による |

設定を `true` にすると、同じ仕組みの `suspend_ai_changes`（AI による変更を止める指示）も配送対象になる。これを作る画面・API・CLI は現在ない。それ以外の命令は配送されない。

内部の名前 `simulated`（端末の `plan_delivery_mode`、CLI `simulated-device`、環境変数 `ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY`）は歴史的なもので、意味は「計画配送を許可」。データの合成・実測の区別には影響しない（各記録の `source_kind` だけで決まる）。

## 3. 本番ホストでの設定

```bash
C="docker compose -f compose.production.yaml -f compose.webconsole.yaml --env-file .env.production"
CLI="$C --profile ops run --rm --no-deps ops python -m product_v1.measurement.cli --operator OWNER"

# 前提：配備した版（#151 以降）のイメージを先に作る。古いイメージのまま有効にすると取消しの再確認が働かない
$C --profile ops --profile admin build
# Web の表示も更新する初回だけ：$C up -d --no-deps web product-mcp

# 有効化：.env.production に ROMLOGGER_PLAN_DELIVERY=true を書いてから（以後の再作成でも保持）
$C --profile admin up -d --no-deps api-v1 admin-api
$C exec -T api-v1 python -c 'import os;print(os.environ["ROMLOGGER_ENABLE_COMMAND_CLAIM"], os.environ["ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"])'   # true true

# 端末1台の許可・解除（ID は Web Console の「端末」画面。「計画配送」列で確認）
$CLI simulated-device --device-id <DEVICE> --on
$CLI simulated-device --device-id <DEVICE> --off
```

全端末を一括で許可する操作は用意していない。

## 4. 止め方と異常時

| 状況 | 操作 | 影響 |
| --- | --- | --- |
| 1つの計画を止める | Web で承認取消 | 未取得は取消。取得済みで受領報告の前なら、受領を 409 で断る |
| 1台だけ止める | `simulated-device --off` | その端末へは配送しない。許可を戻すと、期限内で承認中の配送待ちは配送される |
| 配送だけ全部止める | `ROMLOGGER_PLAN_DELIVERY=false` にして §3 の `up -d` | ログ受信・MCP・Web は続く。DB は戻さない |
| 状態が「不明」で、その端末へ次が届かない | 端末の実状態を見て `$CLI resolve-unknown --command-id <C> --as failed\|cancelled --reason "<確認内容>" --device-state-checked` | 自動再実行はしない。Web からはできない。完全な ID は `$CLI status --plan-revision-id <P>` か MCP `get_plan_status` で見る（計画の ID は Web の URL） |
| 端末が取得後に通信を絶ち、「端末が取得中」のまま | 端末が次に取りに来れば「不明」になるので、上の行の手順で終結する | 配送設定が有効なときだけ「不明」へ変わる。端末が戻らない間は、その計画を同じ端末へ再発行できない |

**どの止め方も、端末が既に適用した設定は元に戻しません。** 戻すには端末で操作するか、元の項目の計画を新しく承認・発行します。

### 取消しが間に合う範囲（#150）

端末は「取得 → 受領報告 → 適用」の順に進む。Server は受領報告のとき、承認・最新の計画か・端末許可・配送設定を確かめ直し、無効なら `409 COMMAND_STATE_CONFLICT` を返して状態を「不明」にする。

- 発行の期限切れは端末が適用直前に自分で判定し、`expired` を報告して終わる（Server は受領を断らない）。端末の時計が遅れていると期限後に適用されうる。
- Windows 版（RomRaider_agent PR #121 時点）は 409 で適用をやめる。ただし「やめた」ことを報告しないため、「不明」の終結（上の表）が要る。
- **Android 版（main `27e8a42` 時点）は受領報告の応答にかかわらず適用へ進む（端末自身の期限・安全ゲートの確認は行う）。** 取得後の取消しは Server だけでは止められない。後から届く適用報告は受け付け、実際の結果を記録する。
- 受領報告が受理された後の取消しは、どの端末でも適用を止めない。受理の応答だけが失われ、端末が同じ報告を再送した場合も同じ（`already_recorded`）。
