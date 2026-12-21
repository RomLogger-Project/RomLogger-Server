# AGENTS.md — RomLogger Web Console

AI エージェント（Claude / Codex など）が最初に読む作業ルールです。人間向けの概要は [README.md](README.md)。

## 読む順番

1. [README.md](README.md)
2. [docs/architecture.md](docs/architecture.md)、[docs/db-read-contract.md](docs/db-read-contract.md)、[docs/api.md](docs/api.md)
3. [docs/progress/W1-overnight.md](docs/progress/W1-overnight.md)（仮定・結果・後続候補）
4. 親要件：RomRaiderServer #126、指示書 `docs/instructions/2026-12-20_W1-W2_web_console_overnight.md`（Server の `instructions/web-console-overnight` ブランチ）

## 絶対に守ること

- **読み取り専用**。製品 DB に書き込まない。DB ロールは `romlogger_web`（列単位 SELECT）だけ。owner / app / mcp の資格情報を使わない。
- 契約外の列を読む変更をするときは、`contract.py`、`contract/romlogger_web_role.sql`、`docs/db-read-contract.md` を同じコミットで更新する。fail closed の検査を弱めない。
- 実測と合成を混ぜない。欠測を 0 や直前値で埋めない。間引きを原本として見せない。IMU を車両の G として扱わない。
- 緯度経度は CSV で明示選択したときだけ出力。外部 CDN・解析サービス・逆ジオコーディングを使わない。地図タイルは同意したときだけ。
- アプリにログイン機能を作らない（Cloudflare Access に委任）。本番の Access／Tunnel／DNS／DB ロールの変更・公開はオーナーの別承認。
- 管理操作（ペアリング、失効、計画承認）は Server の正式 API 経由だけ（[docs/admin-boundary.md](docs/admin-boundary.md)）。架空の操作ボタンを置かない。
- リポジトリには架空データだけ。実ホスト名・秘密・実位置履歴・実車 ID をコミットしない。
- 試験用 DB は `rlweb_*` だけ（`tools/synthdb.py` が他の名前を拒否）。`romlogger_web` はクラスター共通のロールなので、試験は隔離クラスターで。

## 変更したら

- `backend`：`python -m pytest -q backend/tests`（`WEB_TEST_PG_ADMIN_URL` 必須。未設定の skip を PASS と報告しない）
- `frontend`：`npm run typecheck && npm test`、画面を変えたら E2E（`npx playwright test --trace off`）
- API を変えたら `frontend/src/lib/api.ts` と `docs/api.md` を同時に更新
- PR は Draft、本文に基準 SHA・試験 HEAD・PASS/FAIL/NOT RUN を書く
