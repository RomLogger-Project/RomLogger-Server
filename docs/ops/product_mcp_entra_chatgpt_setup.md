# 製品MCP：実Entra／ChatGPT／Claude 接続のための人間操作手順（#70 ゲート）

| 項目 | 内容 |
| --- | --- |
| 版 | 2026-12-20（S3-B）。[S3-A報告 §6](../research/2026-12-19_mcp_auth_spike.md) を製品実装向けに更新。2026-12-20 S5-C で公式資料との差異（管理者同意・ChatGPT画面・合成車両の登録ほか）を反映 |
| 一括依頼 | 実施時は [S5-C 受入シート](entra_chatgpt_acceptance_s5.md)（U0〜U4、D1〜D6 判定表）を使う。差異の根拠は [S5-C 調査](../research/2026-12-20_s5c_entra_chatgpt_official_diff.md) |
| 状態 | S3-B 時点はすべて NOT RUN。2026-12-20 に専用本番VPSで合成データ限定の公開入口まで PASS（PR #118）。C・D の実施結果はリポジトリ内の証跡待ちで、現況は [Server MVP 現況 §4](../server_mvp_status.md) を正とする。AIは実テナント設定・公開配備・コネクタ追加を行わない |
| 追補 | 2026-12-20 S6：client secret の扱い、callback と許可 redirect の区別、Claude コネクタ、失効、よくある失敗（AADSTS7000215、env 変更後の再作成）を **F** に追加 |
| 前提 | 合成データだけを入れた新しい DB で実施し、実車データで初回接続しない（本番 compose は `MCP_BACKEND=product` 固定。S5-B 以降 `MCP_BACKEND=mock` は使わない） |

実施順に並べる。各手順の結果（秘密を除く）を #70 に記録すると、S3-B の残ゲート判定と S4 最終受入に使える。

## A. Entra ID アプリ登録（テナント管理者）

1. Entra 管理センター → アプリの登録 → 新規登録
   - 名前：任意（例 `RomLogger MCP`）。**この組織ディレクトリのみ（単一テナント）**。
   - リダイレクトURI：プラットフォーム「Web」、`https://<公開ホスト>/auth/callback`（ChatGPT の URL ではない。プロキシの固定コールバック1個）。
2. 証明書とシークレット → 新しいクライアントシークレット（期限を控える）。表示される「**値**」（Value）を `.env.production` の `MCP_ENTRA_CLIENT_SECRET` にのみ保存する。隣の「シークレット ID」（GUID）ではない。値は作成直後にしか表示されない（F.1）。
3. API の公開 → アプリケーションID URI を `api://<client_id>` に設定 → スコープ追加
   - `telemetry.read`（同意：管理者とユーザー、表示名「RomLogger テレメトリ参照」）
   - `plan.draft`（同意：管理者とユーザー、表示名「RomLogger 計測計画の下書き作成」）
4. マニフェスト：`"requestedAccessTokenVersion": 2`（旧表記 `accessTokenAcceptedVersion: 2`）。
5. エンタープライズアプリケーション → 該当アプリ → プロパティ「割り当てが必要」= はい → ユーザーとグループで本人のみ割り当て。
6. 控える値：テナントID（GUID）→ `MCP_ENTRA_TENANT_ID`、アプリケーション（クライアント）ID → `MCP_ENTRA_CLIENT_ID`。
7. **管理者の同意（S5-C 追加）**：割り当て必須のアプリはユーザー同意ポリシーにかかわらず管理者同意が必要（Microsoft 公式）。API のアクセス許可 → アクセス許可の追加 → 自分の API → このアプリ → 委任 `telemetry.read`・`plan.draft` → 「管理者の同意を与えます」。代替は初回サインイン時の「組織の代理として同意する」。

## B. 公開HTTPSホスト（VPS管理者）

1. 入口は [deploy/ingress の README](../../deploy/ingress/README.md) を正本とする。API ホストと MCP ホストの2つを、Cloudflare の named tunnel の published application route から `127.0.0.1:18080`（nginx）へ向け、nginx がホストとパスを限定して `127.0.0.1:18083`（api-v1）と `127.0.0.1:18090`（product-mcp）へ振り分ける。**DNS を VPS の IP に直接向けたり、18083／18090 を直接公開したり、別の入口からホストの全パスを 18090 へ転送したりしない**（nginx のパス制限、`/register` のレート制限、path-only ログ、未知ホストの拒否を迂回してしまう）。
2. 既存PoCの `/mcp` 経路や既存VPSの入口とは混ぜない（S5 以降は製品専用の入口だけを使う）。
   （2026-12-20 S6 修正：旧版の「DNS を VPS に向ける」「全パスを 18090 へ転送」は S3-B 時点の案内で、現行の入口構成と合わないため置き換えた）
3. `.env.production.example` を `.env.production`（chmod 600）にコピーし、A の3値と `MCP_BASE_URL=https://mcp-dev.<ドメイン>` ほかを設定（[本番運用の最小準備 §2・§3](production_readiness.md)）。`MCP_AUTH_PROVIDER=entra`／`MCP_BACKEND=product`／`MCP_GRANTS=db` は `compose.production.yaml` が固定する。
4. `docker compose -f compose.production.yaml --env-file .env.production up -d --build`（db-setup が migrate→check→DBロール適用を行う。PoC の `compose.poc.yaml` とは重ねない）。
5. 外部から確認：`curl https://<host>/.well-known/oauth-authorization-server` の `issuer` が https で `S256` を含む、`POST https://<host>/mcp`（トークンなし）が 401（詳細は受入シート P1〜P5）。
6. **合成車両と合成データ（S5-C 追加）**：`grant-vehicle` は DB に存在する車両しか受け付けない。owner 権限の `ops` プロファイルで、付与する車両A（`product_v1.admin` で登録→`scripts/acceptance/synthetic_client.py` で合成データ送信→端末トークン失効）と、付与しない車両B（車両行のみ INSERT）を用意する。コマンドは [受入シート U2-4](entra_chatgpt_acceptance_s5.md)。

## C. ChatGPT カスタムコネクタ（利用者）

1. ChatGPT（Web のみ）Plugins →「＋」→「Add custom MCP server」（2026-12 時点の画面。旧画面は 設定 → Apps → Create）。公式ヘルプの対象は Business・Enterprise/Edu で、個人 Plus/Pro では Settings → Security の Developer mode が必要／表示されない報告がある（受入シート U0）。
2. URL：`https://<host>/mcp`、認証：OAuth。クライアント情報は空欄（DCR でプロキシに自動登録。CIMD は既定 off）。
3. 画面に表示された redirect URI を確認（この URI は MCP 側の許可リスト `MCP_ALLOWED_REDIRECTS` の対象で、Entra には登録しない。F.2）。プロキシは RFC 9207 の `iss` 応答を広告するため `https://chatgpt.com/connector_platform_oauth_redirect` になる見込み。`https://chatgpt.com/connector/oauth/...` も既定で許可済み（違えば既定の2種も含めて `MCP_ALLOWED_REDIRECTS` を設定し（F.3）、`up -d product-mcp` でコンテナを作り直す（F.5））。
4. 接続 → プロキシの同意画面で承認 → Entra サインイン（本人アカウント）。

## D. 付与と動作確認（利用者＋VPS管理者）

1. ChatGPT 通常チャットで「get_my_access を呼んで」→ `subject` を控える（この時点では `granted: false`、他ツールは `forbidden`）。
2. VPS で owner 接続の `mcp-admin`（`docker compose -f compose.production.yaml --env-file .env.production --profile ops run --rm mcp-admin …`、[production_readiness §2.1](production_readiness.md)）で reader（必要なら planner）と合成車両Aを付与。
3. 確認項目（結果を記録）：

| # | 確認 | 期待 |
| --- | --- | --- |
| D1 | `list_vehicles`、`get_vehicle_status`（合成） | 付与車両のみ、unit・時刻・stale・synthetic付き |
| D2 | 付与のない別Entraアカウント（割り当て外） | Entraでサインイン拒否、または `forbidden` |
| D3 | `disable` 後に再度呼ぶ | `forbidden`（トークン期限を待たない） |
| D4 | 1時間以上後（MCPトークン期限後）に再度呼ぶ | 再認可なしで継続（refresh） |
| D5 | product-mcp コンテナ再起動後に呼ぶ | 再認可なしで継続（永続ストア） |
| D6 | planner なし（管理者同意済みでは `plan.draft` だけを拒否する画面が無いため、スコープ欠落は模擬IdP試験を証跡とする。S5-C G2） | `submit_plan_draft` が `forbidden` |
| D7 | ChatGPT Live（音声）で同じ質問 | 可否と制約を記録（非対応でもMVPは阻害しない） |

D1〜D6 が PASS した後に限り、`MCP_BACKEND=product` と実データ車両の付与へ進む（別途ユーザー判断）。

> **2026-12-20 オーナー判断（個人利用のための簡素化）**：本番受入では D2 を省略し、D3 は既存の自動試験で代替する。どちらも本番では未実施で、PASS としては数えない。上の条件と下の E は S3-B／S5-C 時点の受入条件として残す。今回の判定は D1・D4・D5・D6 と証跡化で行い、現況は [Server MVP 現況 §4](../server_mvp_status.md) を正とする。

## C2. Claude カスタムコネクタ（利用者、任意。C の代わりまたは追加。付与と確認は D）

1. Claude の設定 → コネクタ → カスタムコネクタを追加。URL は `https://<host>/mcp`。クライアント ID・シークレットは空欄（本サーバーは CIMD を広告しないため、Claude は DCR で自動登録する）。
2. 事前に VPS 側で `MCP_ALLOWED_REDIRECTS` に Claude の callback を追加しておく（F.3）。
3. 接続 → プロキシの同意画面 → Entra サインイン。以後の付与と確認は D と同じ（`get_my_access` の `subject` は ChatGPT と同じ Entra アカウントなら同じ値）。
4. Claude Code は `http://localhost:<port>/callback` 形式の loopback redirect を使う。本番 Compose は `MCP_ALLOW_INSECURE_LOOPBACK` を渡さず https の redirect だけを許可するため、本番では接続できない。対象は claude.ai（Web・Desktop・モバイル）。

## E. 判定

- （S3-B 時点の条件。2026-12-20 のオーナー判断による簡素化は D の注記を参照）#70 の「ChatGPT対応OAuthを実接続で確認」は D1〜D6 の実施結果でのみ PASS とする。未実施なら #70 は OPEN のまま、S4 最終受入の実認証項目は **BLOCKED（人間操作待ち）** と記載する。
- FAIL 時は失敗点（例：CIMD 取得失敗、Entra の scope 形式、redirect 不一致）を記録し、S3-A 報告の代替（`enable_cimd=False` で DCR 限定等）を検討する。

## F. 運用上の注意（S6 追補）

### F.1 client secret の「値」と保管

- Entra の「証明書とシークレット」には、シークレットごとに「説明」「有効期限」「値」「シークレット ID」が並ぶ。`MCP_ENTRA_CLIENT_SECRET` に入れるのは**値**。シークレット ID（GUID）を入れると、トークン交換で `AADSTS7000215: Invalid client secret provided` になる（Microsoft Q&A でも同じ原因が多数報告されている）。
- 値は作成直後の画面でしか表示されない。控え損ねたら新しいシークレットを作り直す。
- 保管先は VPS 上の `.env.production`（chmod 600、Git 管理外）だけにする。チャット・Issue・PR・スクリーンショット・AI に渡さない。端末で直接入力する。
- 有効期限の前に新しいシークレットを作成し、F.5 の手順で入れ替えてから古いシークレットを削除する。

### F.2 Entra の callback と MCP 側の許可 redirect の違い

| 種類 | 登録先 | 値 | 役割 |
| --- | --- | --- | --- |
| Entra の Web redirect URI | Entra アプリ登録 | `https://<MCPホスト>/auth/callback` の1つだけ | Entra → product-mcp（OAuth プロキシ）への戻り先 |
| MCP クライアントの redirect | product-mcp の `MCP_ALLOWED_REDIRECTS` | ChatGPT・Claude の callback | product-mcp → ChatGPT／Claude への戻り先 |

ChatGPT や Claude の callback を Entra に登録しない。Entra 側で `AADSTS50011` が出たら Entra の値と `MCP_BASE_URL` を、product-mcp の `/authorize` が 400 なら `MCP_ALLOWED_REDIRECTS` を確認する。DCR で登録したクライアントは、自分が登録した redirect 以外を使えない（#117）。

### F.3 Claude を使う場合の `MCP_ALLOWED_REDIRECTS`

`MCP_ALLOWED_REDIRECTS` を設定すると既定（ChatGPT の2種）を**置き換える**。ChatGPT も使い続けるなら3件を並べる（カンマ区切り、空白なし、https のみ）。

```
MCP_ALLOWED_REDIRECTS=https://chatgpt.com/connector_platform_oauth_redirect,https://chatgpt.com/connector/oauth/*,https://claude.ai/api/mcp/auth_callback
```

Claude の callback は Claude 公式の開発者資料（Authentication for connectors）に記載された固定値で、完全一致で許可する。`.env.production.example` にはこの行が無いので、`.env.production` に追記する。

### F.4 subject・役割・車両権限と失効

- 利用者は `get_my_access` で自分の `subject`（`<issuer>|<sub>`）を確認し、管理者に伝える。`subject` は Entra のテナントと利用者ごとに固定。
- 役割は MCP では `reader`（参照）と `planner`（計画の下書き）だけが効く。`approver`／`admin` は付与表に入れても MCP では無視される。車両は `grant-vehicle` で1台ずつ付与し、付与外の車両は `not_found`（存在しない車両と区別しない）。
- 付与・失効は owner 接続の `mcp-admin` で行う（`--profile ops run --rm mcp-admin …`）。即時停止は `disable`（次の呼び出しから拒否、トークン期限を待たない）、復帰は `enable`、個別の取り消しは `revoke-role`／`revoke-vehicle`。
- Entra 側でエンタープライズアプリケーションのユーザー割り当てを外すと、以後の新しいサインインは拒否される（A.5「割り当てが必要」= はい の場合。`AADSTS50105`）。即時に止めたいときは `disable` を併用する。

### F.5 よくある失敗の切り分け

| 症状 | 確認すること | 対処 |
| --- | --- | --- |
| `AADSTS7000215`（Invalid client secret） | `MCP_ENTRA_CLIENT_SECRET` がシークレット ID になっていないか、期限切れでないか、**コンテナが古い env のまま動いていないか** | 正しい「値」を入れ、下記の再作成を行う |
| `.env.production` を直したのに挙動が変わらない | `docker compose … restart` を使っていないか | `restart` は設定を読み直さない（Docker 公式）。`docker compose -f compose.production.yaml --env-file .env.production up -d product-mcp` で作り直し、`… ps` で作成時刻が新しいことを確認 |
| `AADSTS50011`（redirect 不一致） | F.2 の Entra 側の値 | `https://<MCPホスト>/auth/callback` に完全一致 |
| `AADSTS65001`、同意要求 | A.7 の管理者同意 | 管理者同意を付与して再接続 |
| `AADSTS50105`（割り当てなし） | A.5 の割り当て | 本人を割り当てる（試験ユーザーの拒否確認なら期待どおり） |
| `/authorize` が 400 | F.3 の許可 redirect、クライアントの登録 URI | 許可リストを直してコンテナを作り直し、コネクタを削除して追加し直す |
| ツールが `forbidden` | `get_my_access` の `granted`、役割、`disabled` | `mcp-admin show --subject …` で付与を確認 |
| 再起動後に再サインインを求められる | `MCP_JWT_SIGNING_KEY`／`MCP_STORAGE_ENCRYPTION_KEY` を変えていないか、volume `product_mcp_store` を消していないか | 鍵を変えた場合は再認可が必要（仕様） |

そのほかの失敗は [受入シート §9](entra_chatgpt_acceptance_s5.md) を参照。
