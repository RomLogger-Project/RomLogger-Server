# Web Console W6 台帳 — ローカル認証標準化と汎用 OIDC SSO（2026-12-21〜、正本）

指示書 `docs/instructions/2026-12-21_WEB_W6_auth_portability.md`、Issue [#140](https://github.com/zawa356/RomRaiderServer/issues/140)、本番準備 [#139](https://github.com/zawa356/RomRaiderServer/issues/139)。W1〜W4 の Cloudflare Access 必須・アプリログインなしという認証方針だけを置き換える（W1〜W4 の台帳は [WEB_W1-W4.md](WEB_W1-W4.md)）。

## 基準

| 項目 | 値 |
| --- | --- |
| 基準 Server main | `b2c46fc7f0fce3cb2a286a531617123c95b991cb`（alembic `0009_admin_audit`） |
| 指示書 | `instructions/web-console-w6-auth` の `ff3f2f3`（統合ブランチに取り込み済み） |
| 統合ブランチ | `claude/project-thread-r918k8` |
| 最終 PR | Draft PR #142（base `main`） |
| 共通契約 | [docs/interfaces/web_auth_v1.md](../../../docs/interfaces/web_auth_v1.md)、管理 API [admin_api_v1](../../../docs/interfaces/admin_api_v1.md) 0.2 §1.2 |

## タスクと担当

| タスク | 内容 | branch／commit | 状態 |
| --- | --- | --- | --- |
| W6-0 統括 | 基準確認、共通契約（`9c06683`）、統合、Compose（auth store volume）・CI（E2E を owner ログイン経由に）、台帳・文書 | 統合ブランチ | 統合済み |
| W6-A/B | local 認証・セッション・試行制限・owner CLI、汎用 OIDC（Authlib＋PyJWT）・3 モード・復旧 CLI・模擬 IdP | `task/w6ab` `e71615b` | 統合ブランチへ `--no-ff` merge |
| W6-C | admin-api の認証を Web 署名 assertion へ、Web 側 `admin_client.py`、admin-api 試験 | `task/w6c` `d5c29b1` | 統合ブランチへ `--no-ff` merge |
| W6-D | ログイン画面、ユーザーメニュー・パスワード変更、route guard、アクセス設定画面、フロント試験・E2E | `task/w6d` `f2f16cf` | 統合ブランチへ `--no-ff` merge |
| W6-E | 独立レビュー、Docker/CI/Ubuntu Lab 統合（`web_w5_lab.sh`・`web_w6_auth_flow.py`・`web_w6_upgrade.sh`）、文書・受入 | 統合ブランチ | 完了（レビュー修正 `ba3f289`、Lab 指摘修正 `cd4783f`） |

## 判断

| ID | 判断 | 理由・影響 |
| --- | --- | --- |
| D1 | auth store は Web 専用 SQLite（volume `web-auth`）。製品 DB の schema・権限は変更しない（migration なし） | 製品 DB への書き込み権限拡大と 0010・API/MCP 再配備を避ける。#139 の 0009 環境へ Web だけの入替で適用できる |
| D2 | OIDC の issuer 等は環境変数で設定し、Web UI では表示のみ | 利用者指定の discovery URL による SSRF を避け、client secret と同じ管理下に置く |
| D3 | admin-api の Access 専用構成（0.1）は互換モードとして残さない。Access は Web の外側の任意の層として残す | 0.1 は未公開。認証経路を 1 本にして検証対象を減らす |
| D4 | Web→admin-api は HS256 の短寿命 assertion（60 秒、`htm`/`htu` 束縛、`jti` 再利用拒否）＋内部トークン。鍵は内部トークンと別 | 内部トークンだけ・偽装ヘッダーでは管理操作できない。Web 侵害時は管理も可能という残余を脅威モデルに明記 |
| D5 | 役割は `owner`／`viewer` だけ | 要件に必要な最小。MCP の reader/planner/grants とは分離 |
| D6 | SSO 紐付けは、IdP での検証（link フローのコード交換＋ID トークン検証の完了、または SSO ログイン成功）で `sso_verified`。CLI の紐付けだけでは未検証。`sso_only` への画面切替は操作者本人の確認済みが条件 | 誤った紐付けのまま local を閉じて締め出されることを防ぐ |
| D7 | 接続元ごとの試行制限はソケットの接続元アドレス。逆プロキシの背後では全員が 1 つの枠を共有する | `X-Forwarded-For` を信用すると偽装できるため。影響は P2 として記録（ロック時は `unlock --all`） |
| D8 | discovery はキャッシュする。IdP 停止中も起動済みの Web は認可 URL を返しうるが、ログインは完了しない | トークン交換・JWKS で失敗し fail closed。local へ自動では戻さない |
| D9 | パスワード変更で現在のパスワードが誤りなら 403 `invalid_credentials` | ログイン中のセッションを 401（＝セッション切れ）と誤認させない |

## 試験

| 種類 | 環境・HEAD | 結果 |
| --- | --- | --- |
| Web backend pytest | クラウド（PG16）、`ba3f289` | 232 passed（レビュー修正の試験を含む） |
| Server `tests/test_product_v1*`（admin-api を含む） | クラウド（PG16） | 260 passed |
| フロント vitest | クラウド | 115 passed |
| Playwright（実 backend） | クラウド（ローカル uvicorn＋PG16） | 62 passed |
| 認証フロー予行（`web_w6_auth_flow.py`） | クラウド（ローカルプロセス、主要フェーズ） | 68/68 PASS |
| GitHub Actions（Server CI・Web Console CI） | `ba3f289` | 13/13 success（`9004b49` の 1 件失敗は runner の apt リポジトリ 403 で、後続 HEAD では成功） |
| Ubuntu Lab `web_w5_lab.sh`（W5/W6 受入） | Ubuntu 24.04.5・Docker 29.10.2・Compose 5.8.1・4 vCPU/15 GiB、`cd4783f` | PASS：判定 28/28、authflow 68/68、IdP 停止 5/5、永続化 4/4、W3/W4 フロー 41/41、ログ・結果に秘密なし（`b53cb79` でも同数 PASS） |
| Ubuntu Lab `web_w6_upgrade.sh`（E1） | 同上、`cd4783f` | 37/37 PASS（`b53cb79` ではスクリプト不備で 3 FAIL：`WEB_ADMIN_API_URL` 未設定、`pipefail`＋`grep -q`。`cd4783f` で修正） |
| Ubuntu Lab Playwright（PC・モバイル） | 同上、`b53cb79`、W5 Lab スタック（seed-existing） | 54 passed / 8 failed：4 spec×2 が synthdb create 前提のデータ差（車両名・値・日付）と管理API無効前提。ログイン起因の失敗なし。synthdb 前提の CI では 62/62 |
| 実 Entra／外部 DNS／Tunnel／本番 VPS／実ユーザー | — | NOT RUN（範囲外） |

## 受入

| ID | 内容 | クラウド | Ubuntu Lab | 判定 |
| --- | --- | --- | --- | --- |
| A1 | owner 作成→local ログイン→閲覧→logout／期限／失効、未認証の拒否 | 確認済み（pytest・Playwright・予行） | PASS（authflow・W3/W4 フロー） | PASS |
| A2 | 誤パスワード・試行制限・CSRF/Origin・固定化・改ざん・ロール不足・assertion 欠落/偽造/期限切れの拒否 | 確認済み（pytest・予行） | PASS（authflow：ロック・CSRF・固定化・改ざん・assertion 偽造/期限切れ/再送/役割） | PASS |
| B1 | 模擬 IdP で OIDC、hybrid、sso_only、CLI 復旧、主要異常 | 確認済み（pytest・予行） | PASS（authflow：hybrid・link・SSO・sso_only・未登録・state 改ざん・再送・CLI 復旧） | PASS |
| B2 | 設定不備・IdP 障害の fail closed、設定変更の owner/CSRF 検査 | 確認済み（pytest） | PASS（IdP 停止＋再起動で SSO 不可・local へ自動で戻らない、viewer/CSRF なしのモード変更拒否） | PASS |
| C1 | local/OIDC の owner で管理操作、viewer の変更拒否、admin 停止中も閲覧 | 一部（pytest・予行） | PASS（SSO owner で車両作成、local owner で W3/W4 41 件、viewer 403、admin 停止中も閲覧） | PASS |
| C2 | Server/MCP/ingest・ペアリング・MCP grant/計画の回帰、既存ロールの秘密列/DML 禁止 | 確認済み（Server pytest 260） | PASS（E1：端末トークン・ingest・MCP subject 維持、MCP 未認証 401） | PASS |
| D1 | PC/スマホのログイン・SSO・設定と主要画面の E2E | 確認済み（Playwright 62） | PC/モバイル 54/62。残り 8 件は seed データ差（synthdb 前提・管理無効構成）で **FAIL のまま扱い、PASS とはしない** | PASS（判定根拠は CI 62/62 とクラウド 62/62。Lab の 8 件はデータ差の既知事項） |
| D2 | 外部 IdP/Cloudflare なしで local 起動、loopback bind、管理 API 非公開 | 確認済み（CI e2e：コンテナを local のみで起動） | PASS（外部 IdP/Cloudflare なしで local 起動、loopback のみ、admin ポート非公開） | PASS |
| E1 | 既存 0009 環境の引継ぎ、端末トークン・MCP grant 維持、auth store 永続化・バックアップ、Web だけ rollback、migration なし | — | PASS 37/37 | PASS |

## 残件（P0〜P3）

| 区分 | 内容 | 扱い |
| --- | --- | --- |
| P0 | 独立レビュー（W6-E、pr-review-toolkit:code-reviewer、統合 HEAD `b53cb79`）で該当なし | — |
| P1-1 | 未認証のログイン同時多数で Argon2（既定 64 MiB×最大 40 並列）がコンテナ 512 MiB を超え OOM | 修正済み：Argon2id m=19 MiB・t=2・p=1 を明示、同時 2 件まで（超過は 503 `busy`）、試験追加 |
| P1-2 | 入口の後ろでは全員が同一アドレスのため、接続元ロック 30 回で owner を含む全員が締め出される | 修正済み：信頼プロキシ設定（`WEB_TRUSTED_PROXIES`＋`WEB_CLIENT_IP_HEADER`）時だけ実クライアント単位で完全ロック。未設定時は失敗を 429 にするだけで正しいパスワードは通す。試験追加 |
| P2-1 | `root_path` 設定時に guard が `request.url.path` を見て素通りする潜在的バイパス（配布構成では未使用） | 修正済み：ルーティングと同じパス（root_path を除去）で判定、試験追加 |
| P2-2 | chunked 送信で `/api/auth/*` の本文サイズ検査を迂回 | 修正済み：`Content-Length` 必須（411） |
| P2-3 | `oidc/start` の未認証連打で保留中の SSO ログインが追い出される／IdP 停止中にワーカーを占有 | 修正済み：クライアント 10 回/分・全体 120 回/分、保留上限 5000、discovery 失敗を 15 秒キャッシュ |
| P2-4 | issuer 末尾 `/` を削るため、末尾 `/` の issuer を持つ IdP が使えない | 修正済み：issuer は完全一致で保持 |
| P2-5 | admin-api の jti 再送キャッシュはプロセス単位（`--workers` > 1 で弱まる） | 文書化（admin_api_v1.md §1.2）。現構成は 1 プロセス |
| P2-6 | ユーザー名ごとのロック（5 回/15 分）は、owner のユーザー名を知る第三者が owner を繰り返しロックできる | 後続 Issue 候補（ロック中も短い遅延で正しいパスワードを通す等）。現状は CLI `unlock` と信頼プロキシ設定で緩和 |
| P3 | HEAD /api/health の allowlist 不整合 → allowlist から削除。link 完了で sso_verified → 契約文言を実装に合わせて更新。CLI `set-mode sso_only` で検証済み owner が無ければ警告。本番 overlay に `WEB_OIDC_CLIENT_SECRET_FILE` を追加 | 修正済み |

## オーナー最終レビュー（PR #142、HEAD `d0b9264`）の対応

| 区分 | 内容 | 扱い |
| --- | --- | --- |
| P1-1 | SSO の再紐付け（Web・CLI）で `sub` が変わっても旧 `sub` の OIDC セッションが残る。callback の照合がセッション作成と別トランザクション | 修正済み：置き換えと同じトランザクションで当該利用者の OIDC セッションを失効（local は残す）、callback の照合をセッション作成と同じ BEGIN IMMEDIATE 内へ。回帰試験 3 件（Web 再紐付け・CLI 再紐付け・旧 `sub` の遅延 callback）。契約 v1.2 |
| P1-2 | ロールバック手順で、ログインの無い旧 Web を外部入口につながったまま戻しうる | 修正済み（文書）：operations.md §6.5/§6.6、cloudflare-access.md。Web 専用 route を先に無効化して外部不達を確認、旧 Web は loopback のみ、再公開は W6 に戻して未ログイン 401 を確認してから。HTTPS 転送・キャッシュ回避は route 追加より前に設定し実経路で確認 |
| 非ブロッカー | D6・§7.4 の文言を契約に合わせる、実 Entra では `sso_only` 前に hybrid でログアウト→SSO ログイン成功を確認、Lab E2E 54/62 は PASS 扱いにしない | 反映済み |

## 残るオーナー作業

- 実 Entra での Web 専用アプリ登録と SSO 試験（[operations.md](../ops/operations.md) §7.5 の確認項目）。
- 本番への適用（[operations.md](../ops/operations.md) §6.6 の手順、別承認）。
- 外部公開の入口（Tunnel／nginx 等、Access を足すか）の決定と設定（別承認）。
- P2 の後続対応の判断。

## 旧構成からの移行・rollback（要約）

#139 の本番（0009、W6 以前の Web 閲覧のみ loopback 18091、管理・公開なし）は、W6 で migration が増えないため **Web（と任意で admin-api）だけを入れ替える**：バックアップ → 新イメージ build → 設定（assertion 鍵、任意で `WEB_PUBLIC_ORIGIN`・OIDC）→ `up -d --no-deps web`（volume `web-auth` 作成）→ CLI で owner 作成 → SSH トンネル経由の loopback でログイン確認 → 任意で admin profile → 公開は別承認。rollback は `rm -sf web admin-api` のあと旧イメージで Web を起動（auth volume は残す）。詳細は [operations.md](../ops/operations.md) §6.6、Lab 予行は `scripts/acceptance/web_w6_upgrade.sh`。
