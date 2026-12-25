# AGENTS.md — RomLogger Web Console

AI エージェント（Claude / Codex など）が最初に読む作業ルールです。人間向けの概要は [README.md](README.md)。

## 読む順番

1. [README.md](README.md)
2. [docs/architecture.md](docs/architecture.md)、[docs/db-read-contract.md](docs/db-read-contract.md)、[docs/api.md](docs/api.md)
3. 認証（W6）：[Web 認証 共有契約 v1](../docs/interfaces/web_auth_v1.md)、[docs/admin-boundary.md](docs/admin-boundary.md)、[docs/ops/operations.md](docs/ops/operations.md) §7、台帳 [docs/progress/WEB_W6.md](docs/progress/WEB_W6.md)。指示書 `docs/instructions/2026-12-21_WEB_W6_auth_portability.md`（#140）
4. [docs/progress/WEB_W1-W4.md](docs/progress/WEB_W1-W4.md)、[docs/progress/W1-overnight.md](docs/progress/W1-overnight.md)（仮定・結果・後続候補）
5. 親要件：RomRaiderServer #126、指示書 `docs/instructions/2026-12-20_W1-W2_web_console_overnight.md`（Server の `instructions/web-console-overnight` ブランチ）

## 絶対に守ること

- **読み取り専用**。製品 DB に書き込まない。DB ロールは `romlogger_web`（列単位 SELECT）だけ。owner / app / mcp の資格情報を使わない。
- 契約外の列を読む変更をするときは、`contract.py`、`contract/romlogger_web_role.sql`、`docs/db-read-contract.md` を同じコミットで更新する。fail closed の検査を弱めない。
- 実測と合成を混ぜない。合成データは画面に出さない（取得は `shared/api.ts` の `REAL` だけを使う）。欠測を 0 や直前値で埋めない。間引きを原本として見せない。IMU を車両の G として扱わない。
- 緯度経度は CSV で明示選択したときだけ出力。外部 CDN・解析サービス・逆ジオコーディングを使わない。地図タイルは同意したときだけ。
- **アプリのログインは常に必須**（W6、契約 [web_auth_v1.md](../docs/interfaces/web_auth_v1.md)）。既定は `local`（ユーザー名・パスワードのフォームとサーバー側セッション）、汎用 OIDC SSO は任意（`hybrid`／`sso_only`）。Cloudflare Access 等は任意の外側の層で、アプリの認証の代わりにしない。
- 認証データ（利用者・セッション・SSO 紐付け・モード）は Web 専用の SQLite auth store（volume）だけに置く。製品 DB に認証用の表・権限・migration を足さない。
- 認証バイパス、試験モード、固定・既定の資格情報、公開の setup endpoint を製品コードに入れない。最初の owner はサーバー上の CLI（`python -m romlogger_web.auth.cli create-owner`）だけで作る。認証の変更は契約と `docs/api.md` を同時に更新する。
- 本番の入口（Tunnel／nginx／DNS）・DB ロールの変更・公開・外部 IdP の登録はオーナーの別承認。
- 管理操作（ペアリング、失効、計画承認）は Server の正式 API 経由だけ（[docs/admin-boundary.md](docs/admin-boundary.md)）。架空の操作ボタンを置かない。
- リポジトリには架空データだけ。実ホスト名・秘密・実位置履歴・実車 ID をコミットしない。
- 試験用 DB は `rlweb_*` だけ（`tools/synthdb.py` が他の名前を拒否）。`romlogger_web` はクラスター共通のロールなので、試験は隔離クラスターで。

## 変更したら

- `backend`：`python -m pytest -q backend/tests`（DB を使う既存の試験は `WEB_TEST_PG_ADMIN_URL` 必須。未設定の skip を PASS と報告しない。認証の試験 `test_auth_*` は DB なしで動く）
- 画面の文言は `frontend/src/locales/<言語>.ts` に置き、`tx('機能.キー')` で読む。`ja.ts` のキーが基準で、ほかの言語に抜けがあると型検査で失敗する。直書きは単体試験で失敗する。
- `frontend`：`npm run typecheck && npm test`、画面を変えたら E2E（`npx playwright test --trace off`）。E2E はログインが要るので、CLI で作った owner の `E2E_USERNAME`／`E2E_PASSWORD` を渡す。平文 HTTP の loopback で試すときだけ Web に `WEB_COOKIE_SECURE=false`（本番・外部到達できる環境では使わない）。実バックエンド E2E の一部（flow・analysis・plans の管理API無効ケース）は `tools/synthdb.py create` の合成データと管理API未設定を前提にする（W5 Lab の seed-existing スタックでは 4 spec がデータ差で失敗する）
- API を変えたら `frontend/src/lib/api.ts` と `docs/api.md` を同時に更新
- PR は Draft、本文に基準 SHA・試験 HEAD・PASS/FAIL/NOT RUN を書く
