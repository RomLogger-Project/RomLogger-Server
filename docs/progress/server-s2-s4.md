# Server S2〜S4 進捗台帳（統括所有）

> **歴史台帳（2026-12-20 S6 注記）**：このスプリントは完了し、成果は main に統合済みです（S2〜S4：#88 `40058fd`、S5：#106 `3442dc2`）。以下は当時の記録で、状態欄は更新していません。現況は [Server MVP 現況と引継ぎ](../server_mvp_status.md) を参照してください。

指示書: [docs/instructions/2026-12-20_S2-S4_parallel.md](../instructions/2026-12-20_S2-S4_parallel.md)
共有契約: [docs/interfaces/server_s2_s4_shared_contracts.md](../interfaces/server_s2_s4_shared_contracts.md)
基準SHA（main）: `acbdbf6`（#78/#80/#81 統合後）／統合ブランチ: `sprint/server-s2-s4`
基準試験: 2026-12-20 ローカル PG16 で `tests/test_product_v1*.py` 81 passed（基準SHA＋本台帳コミット）

状態の語: PASS（対象HEADで実行し成功）/ FAIL / NOT RUN / BLOCKED（外部要因）/ WIP

| ID | Issue | 指示書 | branch | base | HEAD | PR | 依存 | 受入 | 状態 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| INT | #74 | 統括 | `sprint/server-s2-s4` | main `acbdbf6` | （main向けDraft PR参照） | — | 全子PR | 共有契約v0.3、CI glob化、統合 | コード完成候補 |
| S2 | #69 | S2 | `claude/project-thread-lichvj` | `sprint/server-s2-s4` | `1177c16` | #82 | 契約§3 | #69 MVP、PG16/CI | PASS（統合済み） |
| S3-B | #70 | S3-B | （#85 head） | `sprint/server-s2-s4` | `ddbf6a6` | #85 | Step A 独立／Step B は S2 | 模擬OAuth＋PG16/CI PASS。実Entra/ChatGPT は BLOCKED（人間操作待ち） | PASS（統合済み、実接続 BLOCKED） |
| S3-C | #71 | S3-C | （#84 head） | `sprint/server-s2-s4` | `199bc49` | #84 | 契約§4 | 模擬配送・結果管理、PG16/CI | PASS（統合済み） |
| S4-pre | #72 | S4 | （#83 head） | `sprint/server-s2-s4` | `a05a9aa` | #83 | なし | fixture・使い捨て環境・runbook | PASS（統合済み） |
| S4-final | #72 | S4 | （#87 head） | `sprint/server-s2-s4` | `257da50` | #87 | S2＋S3-B＋S3-C 統合（済） | 合成E2E・認証ゲート（模擬OAuth）・統合CI PASS。実Entra/ChatGPT/Live BLOCKED | PASS（統合済み、実接続 BLOCKED） |

## 統合履歴

| 日時 (UTC) | 内容 | 統合後HEAD | 試験 |
| --- | --- | --- | --- |
| 2026-12-20 | 統合ブランチ作成、共有契約v0.1、`product_v1/principal.py`、product-v1 CI を `tests/test_product_v1*.py` glob ＋ `sprint/**` push に変更 | （本コミット） | ローカルPG16 81 passed |

| 2026-12-20 | #83 S4-pre 統合（独立レビュー省略：新規ファイルのみ、CI PASS） | `6f969e6` | 受入 19 PASS / 4 NOT RUN（S4-final待ち） |
| 2026-12-20 | #82 S2 統合（独立レビュー P0/P1なし、P2修正5点後） | `43941ef` | 製品v1 109 PASS、受入 20 PASS |
| 2026-12-20 | #84 S3-C 統合（独立レビュー P1＝承認で suspend 配送不能 → 199bc49 で修正） | `f72553e` | 新規DBで migrate→check 0006、製品v1 128 PASS、受入 21 PASS / 2 NOT RUN |
| 2026-12-20 | #86 S4 承認CLI→模擬配送受入 統合（試験・runbookのみ、CI PASS） | — | 受入 22 PASS / 1 NOT RUN |
| 2026-12-20 | #85 S3-B 製品MCP 統合（独立レビュー P0/P1なし、公開前提P2の3点を ddbf6a6 で修正） | `cd760f8` | 新規DBで 0007 まで migrate→check、製品v1 128／MCP 45／受入 22 PASS・1 NOT RUN（MCP E2E、S4-final） |
| 2026-12-20 | #87 S4-final 統合（試験・CI・文書、skip 0 を強制） | `a8023ab` | 新規DBで migrate×2→check（0007）、製品v1 128／MCP 45／受入 25 PASS（skip 0） |

## 残課題（P2、後続候補。完了扱いしない）

- 参照層: list_parameters の件数/bytes上限、safe_status の値型検査、runs cursor の後着試験（#82本文）
- 計測計画: lease content_hash の意味、CLI `--operator` の自己申告、simulated ラベルの信頼、reconcile の expected 表示（#84本文、measurement_plan_v1.md）
- 製品MCP: insufficient scope が 403 でなく 401（fastmcp 4.2.10）、応答実バイトが上限検査の約2.1倍・上限を下げると既定ページが limit_exceeded（runbook §8）、MCP専用DBロール、/healthz、tenant GUID 検査、planner単独で reader ツール不可（#85本文）
- #6: 割当変更監査・429・観測性の不足は未完（#69/#72 で最低限の運用確認のみ）

## 人間の操作待ち（判明次第追記）

- #70: 実Entraアプリ登録、公開HTTPS、ChatGPTカスタムコネクタ追加。手順は [docs/ops/product_mcp_entra_chatgpt_setup.md](../ops/product_mcp_entra_chatgpt_setup.md) A〜D。未実施の間 #70/#72 は OPEN。
