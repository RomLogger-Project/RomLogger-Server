# Server S2〜S4 進捗台帳（統括所有）

指示書: [docs/instructions/2026-12-20_S2-S4_parallel.md](../instructions/2026-12-20_S2-S4_parallel.md)
共有契約: [docs/interfaces/server_s2_s4_shared_contracts.md](../interfaces/server_s2_s4_shared_contracts.md)
基準SHA（main）: `acbdbf6`（#78/#80/#81 統合後）／統合ブランチ: `sprint/server-s2-s4`
基準試験: 2026-12-20 ローカル PG16 で `tests/test_product_v1*.py` 81 passed（基準SHA＋本台帳コミット）

状態の語: PASS（対象HEADで実行し成功）/ FAIL / NOT RUN / BLOCKED（外部要因）/ WIP

| ID | Issue | 指示書 | branch | base | HEAD | PR | 依存 | 受入 | 状態 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| INT | #74 | 統括 | `sprint/server-s2-s4` | main `acbdbf6` | — | — | — | 共有契約v0.1、CI glob化 | WIP |
| S2 | #69 | S2 | `claude/project-thread-lichvj` | `sprint/server-s2-s4` | `1177c16` | #82 | 契約§3 | #69 MVP、PG16/CI | PASS（統合済み） |
| S3-B | #70 | S3-B | — | `sprint/server-s2-s4` | — | — | Step A 独立／Step B は S2 | 模擬OAuth＋PG16/CI。実Entra/ChatGPTは別承認 | NOT RUN |
| S3-C | #71 | S3-C | （#84 head） | `sprint/server-s2-s4` | `199bc49` | #84 | 契約§4 | 模擬配送・結果管理、PG16/CI | PASS（統合済み） |
| S4-pre | #72 | S4 | （#83 head） | `sprint/server-s2-s4` | `a05a9aa` | #83 | なし | fixture・使い捨て環境・runbook | PASS（統合済み） |
| S4-final | #72 | S4 | — | `sprint/server-s2-s4` | — | — | S2＋S3-B＋S3-C 統合 | 合成E2E・認証ゲート・統合CI | NOT RUN |

## 統合履歴

| 日時 (UTC) | 内容 | 統合後HEAD | 試験 |
| --- | --- | --- | --- |
| 2026-12-20 | 統合ブランチ作成、共有契約v0.1、`product_v1/principal.py`、product-v1 CI を `tests/test_product_v1*.py` glob ＋ `sprint/**` push に変更 | （本コミット） | ローカルPG16 81 passed |

| 2026-12-20 | #83 S4-pre 統合（独立レビュー省略：新規ファイルのみ、CI PASS） | `6f969e6` | 受入 19 PASS / 4 NOT RUN（S4-final待ち） |
| 2026-12-20 | #82 S2 統合（独立レビュー P0/P1なし、P2修正5点後） | `43941ef` | 製品v1 109 PASS、受入 20 PASS |
| 2026-12-20 | #84 S3-C 統合（独立レビュー P1＝承認で suspend 配送不能 → 199bc49 で修正） | `f72553e` | 新規DBで migrate→check 0006、製品v1 128 PASS、受入 21 PASS / 2 NOT RUN |

## 人間の操作待ち（判明次第追記）

- #70: 実Entraアプリ登録、公開HTTPS、ChatGPTカスタムコネクタ追加（S3-Bが手順を提示）。未実施の間 #70/#72 は OPEN。
