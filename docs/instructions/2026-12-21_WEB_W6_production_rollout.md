# W6 本番 Web Console 更新・統合（#139 継続）

発行: 2026-12-21 JST。対象: 既設本番 VPS 上の RomRaiderServer。W6 製品コードの追加開発ではない。
正本: PR #142（レビュー済み HEAD `ddd50799c4504edf93b2faf945935b82bd8512e0`、前回 P1 2件解消、CI 13/13）、その main 統合後の `webconsole/docs/ops/operations.md` §6.6/§7、`webconsole/docs/ops/cloudflare-access.md` §B、`docs/ops/production_readiness.md`。関連 #139、#140。旧 #139 の Access JWT 必須手順は W6 で置き換える。

## 0. 目的・許可境界

- 既存の 0009 DB/API/MCP と本番データを維持しつつ、未公開の Web Console を W6 のアプリ内ローカル ID/パスワード認証付き構成へ更新。管理APIを内部限定で有効にし、Webから車両/端末の参照・ペアリング管理ができる状態へ。
- 本指示書は準備用。**現時点で許可されている作業は読み取り専用 P0（事前確認・配備計画）まで**。PR #142 の main 統合はオーナー/ChatGPTの判断。P1（本番変更）は main 統合後の新HEADのCI成功とオーナーの本番更新承認を待つ。P2（公開）は別途承認・オーナー自身のCloudflare操作が必要。P3（実SSO）は任意の後続。Cloudflare/Entra は勝手に変更しない。
- 既存本番 API/MCP は止めず、既存 tunnel route・nginx・証明書・認証/署名鍵・端末トークン・MCP grant・DB schema を保持。新規 staging・別DB・IdPは作らない。ECU書込み、実端末計画配送、実位置データの試験投入は禁止。
- 実環境の秘密、IP、ホスト名、ユーザー名、車両/端末ID、位置、ログを公開GitHub・チャット・CIに出さない。秘密を表示する `docker compose config` 等の生出力を共有しない。パスワードは端末で非表示入力、新規内部乱数のみ非表示で生成。既存の実秘密を回転しない。無断で main push/merge しない。

## P0: 読み取り専用 preflight（今実施可）

1. #142 のレビュー・mainへのマージ状況・CIを確認し、確定配備SHAを取得（未マージなら P1 待ち）。文書上、#139 時点の稼働基準は旧 Web loopback 18091、0009_admin_audit、管理API未稼働、外部Web route無し。**現況は読み取りで再確認し、想定を事実扱いしない**。
2. 既設 deployment checkout/Compose project/稼働サービス・イメージ ID、既存 Web/DB/MCPのvolume、health、既存 API/MCPの実経路（health、未認証拒否）を確認。DBに実データがあるか件数のみ、空き容量、バックアップ運用・復号鍵の管理を確認。App/DB/MCPの秘密は出力しない。現状 0009 以外なら本手順を中止・報告。
3. #139 では一時 age 鍵での退避だった。オーナー管理の age recipient が設定済みか、復元鍵がVPS外で保全されているか再確認。未設定ならオーナーへ公開鍵のみの準備と復号鍵保全を依頼。暗号化バックアップの復元可能性が確認できない場合は P1 を止める。
4. 既存 `.env.production` の設定項目の存在・未設定/placeholder の有無を値の出力なしで確認。従来の Web DBパスワード、管理内部トークンを維持できるか。管理用 DB ロールの有無、管理の新署名鍵・未設定パスワードなど今回必要な追加項目のみ一覧化。Web public origin/OIDC/Access は初回loopback受入では未設定でよい。実 Web公開の専用ホスト名はオーナー確認（候補：既存ドメインの `romlogger-web` サブドメイン）。
5. P0結果、想定変更・作業時間・保全方法・P1/P2の判断事項を報告。未承認なら終了。P0中は checkoutのpull、build、設定変更、バックアップ作成、サービス操作を行わない。

## P1: 非公開更新（別途承認後のみ）

### P1-1 保全・事前build
- 最新 main の承認SHAとCIを再確認、旧 checkout SHA・イメージタグ/IDを保全、必要な既存イメージをrollback用に残す。設定ファイルを600でバックアップし、暗号化DBバックアップ（`scripts/ops/romlogger_backup.sh`）、MCP永続ストアの整合性を保つ既存退避手順、既存 auth volume があれば §7 の SQLite 整合バックアップを実施。復元可能性を確認する。MCP停止を伴うなら今回勝手に停止せず既存有効バックアップの確認または別承認。ボリューム・既存認証情報の削除/上書き不可。
- 承認済み main に配備 checkout を更新。作業ツリーがdirtyなら既存秘密・設定を尊重して停止/判断を求める。本番 project 名と既存の compose ファイル・env-file を用いる。`compose.production.yaml`＋`compose.webconsole.yaml`（以降 $C）。既存入口は変更しない。
- `$C --profile admin build web admin-api` を事前実施。DB/API/MCP の稼働コンテナは再作成しない。

### P1-2 設定・ローカル認証
- `.env.webconsole.example` と運用正本を照合。既存 `ROMLOGGER_WEB_DB_PASSWORD`・`ROMLOGGER_ADMIN_INTERNAL_TOKEN` を維持、ない項目だけ新規乱数を非表示で生成。 `ROMLOGGER_ADMIN_WEB_ASSERTION_KEY` は別の高エントロピー乱数32バイト以上を生成。必要な `ROMLOGGER_ADMIN_DB_PASSWORD` は未設定なら生成。管理APIをまだ起動しない段階では `WEB_ADMIN_API_URL` を空にする。既存 `ROMLOGGER_ENROLLMENT_SECRET` 等を勝手に変更しない。旧 Access 専用 admin 環境変数は適用不要。設定600、重複キーなし。
- 最初のループバック確認では `WEB_PUBLIC_ORIGIN` 空、`WEB_COOKIE_SECURE` は安全な既定値のまま、`WEB_OIDC_*` 未設定、任意 Access 外側認証も未設定。 `$C up -d --no-deps web` 。auth volume を作る・既存なら保持。health 200、未認証 /api/status とデータAPI 401。18091は127.0.0.1のみ。
- オーナー自身に SSH/CLI の `$C exec web python -m romlogger_web.auth.cli create-owner --username <name>` を案内（既存ownerがいれば再作成しない）。強いパスワードは端末上の非表示入力で利用者が決定。チャットへ出さない。SSH port forwardで loopback ブラウザへ。Secure Cookie がブラウザ都合で入らないなら http公開/セキュリティ低下を行わず、HTTPS入口の別承認時に検証する。
- owner ログイン、ログアウト、データ閲覧・グラフ・走行画面・軽いCSV出力を合成データ/既存データの参照だけで確認。未認証拒否、CSRF拒否の主要ケース。値や位置は外へ出さない。

### P1-3 管理API（Web内からペアリング管理）
- `ROMLOGGER_ADMIN_DB_PASSWORD` の専用ロールが必要。0009であることを再確認して運用正本 §6.4/6.6 の限定的 `$C run --rm --no-deps db-setup`（既存schemaなら migration増加なし、role適用）を行い、db_roles check。既存API/MCPを止めず、既存ロールのパスワードを変更しない。想定外 migration/role変更が必要なら停止。 `WEB_ADMIN_API_URL=http://admin-api:8095`、両サービス共有の内部トークン・assertion鍵を設定して `$C --profile admin up -d --no-deps web admin-api`。
- admin-api のポート公開なし、Webは専用read-only DBロールでアクセス。Web owner の車両・端末・ペアリングコード発行/管理画面、認証なし/権限なし拒否を確認。操作が必要なら別途合意した合成対象のみ、秘密コードをログに出さず後片付け。実車/実端末への変更・配送は不可。従来 API/MCP health/未認証拒否、既存MCP接続の読み取り（オーナー協力時）を再確認。
- P1完了後、Webはまだ外部非公開。P0/P1、稼働SHA、コンテナ再作成の範囲、未検証・残余とロールバック可否を #139 に秘密無しで記録。

## P2: Web専用ホスト公開（オーナー別承認後）

- 既存 API/MCPとは別ホストの HTTPS。オーナーが Cloudflare を操作。Accessは必須にしない（ローカルアプリ認証が必須）、追加外層は将来選択可。Cloudflareゾーン全体の変更はしない。
- Web専用 `WEB_PUBLIC_ORIGIN=https://<web host>` を設定し Webのみ再作成。まずホスト限定 HTTP→HTTPS 308 redirect と cache bypass を用意。既存 named tunnel へ Web専用 route（HTTP 127.0.0.1:18091）をオーナーが追加する。admin-apiのrouteは作らない。
- 公開直後、HTTP 308、HTTPS証明書、未認証 data/API 401、cache non-HIT（no-store）、18091直アクセス不可、ownerログイン/ログアウト・主要画面/管理確認。既存 API/MCP route と既存認証は維持、実際の読取スモークを本人の協力で実施。未実施はNOT RUN。異常なら Web専用ルートのみ閉じる。
- Web auth volumeのSQLiteバックアップを継続バックアップ計画に追加し、オーナーの復号鍵で復元可能な暗号化退避を確保。DB・MCP既存保全計画は維持。

## P3: OIDC SSO（別指示・任意）
- 初回は local モードのままで完了可。Entra を使う場合は Webアプリ用登録をMCPと分離し、redirect URI/issuer/secretを運用正本に従って設定。実ユーザーによる hybridで紐付け→ログアウト→SSOログイン成功→CLI復旧手順確認後に初めて sso_only を検討。MCP側設定は変更しない。

## ロールバック（優先：既存 API/MCP の維持）
- Web旧イメージは無認証なので、**旧 Web に戻す前に Web専用 route を無効化し、外部から画面・データに届かないと確認**。既存API/MCP routeは維持。Web/admin-apiだけ停止・再作成し、旧Webはloopbackに限定。新auth volumeを削除しない。既存DB migration/down -v/volume rm/prune/既存DBの復元を無断実行しない。W6の認証済みビルドに戻し未認証401を確認後、別承認で再公開。
- P0/P1がない段階で不要な追加実装を始めない。P2/P3の小さな課題は後続に回す。未承認作業は実施せず、PASS/FAIL/BLOCKED/NOT RUNを正直に記録する。
