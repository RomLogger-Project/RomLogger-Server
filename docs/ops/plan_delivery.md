# 計測変更の常設配送：日常の運用手順（#151・#154）

変えられるのは**読み取る項目と周期だけ**です。ECU への書込み・リセット・制御・FW 更新は存在しません。停車受入のための一時手順は [m3_field_acceptance_remote_plan.md](m3_field_acceptance_remote_plan.md) で、これとは別です。

## 1. 普段の操作

1. ChatGPT／Claude に「過給圧と IAM を計測して」と頼む（MCP `apply_measurement_plan`）。Web Console の「計測計画 → 計測を変更する」でもよい。**承認・ハッシュ入力・配送登録の操作は要らない。**
2. Server が項目・周期・通信容量を検証し、合格なら許可済みの端末への配送待ちにする。不合格なら理由と直し方を返し、いまの計測は変えない。
3. 端末が15分以内に取りに来て、自分の安全条件を確かめて適用する。来なければ期限切れになるので、もう一度頼む。
4. 結果は「どうなった？」と聞くか、Web の同じ画面で見る。**配送待ち／端末の適用／Server が観測を確認**は別の段階で、「計画どおりの観測を確認」になるまでは未確認。

選んだ項目は、いまの項目を**すべて置き換える**。やめたいときは端末側の停止が最優先。Server 側は Web の「配送を取り消す」。

**表示だけを変える**ときは「表示をエンジンの画面にして」「過給圧を大きく出して」と頼む（MCP `apply_display_preset`）か、Web の「車載表示」を使う。計測は変わらず、計測していない項目は「未取得」と出る。「過給圧を計測して、できたら表示も変えて」のように計測の成功に連動させてもよい。端末は停車を確認できたときだけ切り替え、それまでは「保留」になる。計測の変更は待たせない。

AI アプリが変更の前に確認を求めることがある。アプリ側の動作で、Server からは省略できない。音声だけで完結するかは未確認。

## 2. 配送される条件（すべて必要）

| 条件 | 変更する場所 | 頻度 |
| --- | --- | --- |
| `.env.production` の `ROMLOGGER_PLAN_DELIVERY=true` | 本番ホスト | 最初の1回 |
| 端末ごとの配送許可 | 本番ホストの CLI（§3） | 端末の登録ごとに1回。期限なし（再ペアリングで端末 ID が変われば再度） |
| MCP 利用者の `planner` 役割と車両の付与 | 本番ホストの `mcp-admin` | 最初の1回 |
| 技術検証に合格した要求（期限内・最新） | AI または Web | 変更ごと（自動） |
| 端末側の遠隔許可・安全条件 | 端末 | 端末の仕様による |

下書きを保存して内容ハッシュで承認し、発行する従来の経路も残してある（Web の下書き画面、CLI）。通常は使わない。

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
$C --profile admin up -d --no-deps api-v1 admin-api product-mcp
$C exec -T api-v1 python -c 'import os;print(os.environ["ROMLOGGER_ENABLE_COMMAND_CLAIM"], os.environ["ROMLOGGER_ENABLE_SIMULATED_PLAN_DELIVERY"])'   # true true

# 端末1台の許可・解除（ID は Web Console の「端末」画面。「計画配送」列で確認）
$CLI simulated-device --device-id <DEVICE> --on
$CLI simulated-device --device-id <DEVICE> --off
```

全端末を一括で許可する操作は用意していない。

**この設定と許可は表示の変更にも使う（S12）。** 表示専用のスイッチはなく、すでに計測の配送を許可した端末は、Server と Android を更新すると表示の変更も受け取れるようになる。対応していない版の端末は表示を取りに来ないので、要求は「端末の取得待ち」のまま期限切れになり、計測には影響しない。

### 表示対応版（DB 0011）への更新

`0011_display_requests` は表の追加だけ。Server は DB の版が完全一致しないと起動しないので、`api-v1`・`product-mcp`・`admin-api`・`web` のイメージと DB を同じ更新窓で入れ替える（[web の運用 §6](../../webconsole/docs/ops/operations.md) の更新窓の手順を 0010→0011 に読み替える）。配置後は自動の down がない。旧イメージへ戻すには更新前のバックアップを復元する必要があり、更新後に受け取ったデータは失われるため、受信を再開した後は前進修正を選ぶ。

## 4. 止め方と異常時

| 状況 | 操作 | 影響 |
| --- | --- | --- |
| 1つの計画を止める | Web で「配送を取り消す」 | 未取得は取消。取得済みで受領報告の前なら、受領を 409 で断る |
| 表示の変更を取りやめる | Web の「車載表示」で「取り消す」、または別の表示を頼む | 端末は旧表示を続ける。行き違いで反映済みなら、その報告を結果として記録する |
| 1台だけ止める | `simulated-device --off` | その端末へは配送しない。許可を戻すと、期限内で承認中の配送待ちは配送される |
| 配送だけ全部止める | `ROMLOGGER_PLAN_DELIVERY=false` にして §3 の `up -d` | ログ受信・MCP・Web は続く。DB は戻さない |
| 状態が「不明」で、その端末へ次が届かない | 端末の実状態を見て `$CLI resolve-unknown --command-id <C> --as failed\|cancelled --reason "<確認内容>" --device-state-checked` | 自動再実行はしない。Web からはできない。完全な ID は `$CLI status --plan-revision-id <P>` か MCP `get_plan_status` で見る（計画の ID は Web の URL） |
| AI や Web で頼むと「前の変更の結果が不明」と断られ続ける | 端末が取得した応答だけが通信断で失われ、30秒以内に取り直せなかった可能性がある。端末はその変更を知らないため報告も来ない。30秒を過ぎて端末が次に問い合わせると（遠隔変更の許可が ON のときだけ。計測値の送信では変わらない）「不明」になるので、上の行の手順で終結する | 終結するまで、その端末の計測は変えられない（いまの計測は続く） |
| 端末が取得後に通信を絶ち、「端末が取得中」のまま | 端末が次に問い合わせれば「不明」になるので、上の行の手順で終結する | 端末が戻らない間は、その計画を同じ端末へ再発行できない |

「適用済み・観測未確認」のまま次の変更が配送されないときは、端末の確認報告が届いていない。期限（通常15分）を過ぎても届かなければ、同じ手順で終結できる。端末の報告と状態の対応は [復旧 v1](../interfaces/measurement_plan_recovery_v1.md)。

**どの止め方も、端末が既に適用した設定は元に戻しません。** 戻すには端末で操作するか、元の項目への変更をもう一度頼みます。

### 取消しが間に合う範囲（#150）

端末は「取得 → 受領報告 → 適用」の順に進む。Server は受領報告のとき、取消の有無・最新の計画か・端末許可・配送設定を確かめ直し、無効なら `409 COMMAND_STATE_CONFLICT` を返して状態を「不明」にする。

- 発行の期限切れは端末が適用直前に自分で判定し、`expired` を報告して終わる（Server は受領を断らない）。端末の時計が遅れていると期限後に適用されうる。
- Windows 版（RomRaider_agent PR #121 時点）は 409 で適用をやめる。ただし「やめた」ことを報告しないため、「不明」の終結（上の表）が要る。
- **Android 版（main `27e8a42` 時点）は受領報告の応答にかかわらず適用へ進む（端末自身の期限・安全ゲートの確認は行う）。** 取得後の取消しは Server だけでは止められない。後から届く適用報告は受け付け、実際の結果を記録する。
- 受領報告が受理された後の取消しは、どの端末でも適用を止めない。受理の応答だけが失われ、端末が同じ報告を再送した場合も同じ（`already_recorded`）。
