# Web Console W1〜W4 台帳（2026-12-21〜、正本）

W1/W2 夜間作業の履歴は [W1-overnight.md](W1-overnight.md)（PR #127 レビュー対応表を含む）。以降はこの台帳に記録する。

## 基準

| 項目 | 値 |
| --- | --- |
| 指示書 | `instructions/web-console-w3-w4` の `docs/instructions/2026-12-21_WEB_W1-W4_parallel.md`（統合ブランチにも取り込み済み） |
| 基準 Server main | `d20e08572d8e20893ba53e2a975e875c1d07b07f`（alembic `0008_device_enrollment`） |
| 移送元 | PR #127 `experiment/web-console-transfer`（レビュー基準 `b8566de`、レビュー修正 `98cc2f0`） |
| 統合ブランチ | `sprint/web-console-w1-w4`（`98cc2f0` を `--no-ff` merge、`webconsole-standalone/` → `webconsole/` に rename） |
| 共有契約 | [docs/interfaces/web_w1_w4_shared_contracts.md](../../../docs/interfaces/web_w1_w4_shared_contracts.md) |

## タスクと担当

| タスク | branch / PR | 状態 |
| --- | --- | --- |
| W0/W1 統合・骨格・CI・P1/P2 | 統括（このブランチ） | 進行中 |
| W2-A 解析 | — | 未着手 |
| W2-B CSV 整合・性能 | — | 未着手 |
| W3-A 管理 API（車両・端末・ペアリング）・認証境界 | — | 未着手 |
| W3-B 車両・端末 UI | — | 未着手 |
| W4-A 計測計画 管理 API | — | 未着手 |
| W4-B 計測計画 UI | — | 未着手 |
| W5 結合・Lab・独立レビュー | 統括 | 未着手 |

## 仮定

| # | 判断 | 理由 |
| --- | --- | --- |
| B1 | 監査は Server 側の追記専用表（W3-A の migration 0009）に記録 | 指示書 §3 の最小監査。Web 側に書き込み DB を持たせない |
| B2 | Web→管理 API は Web backend が `/api/admin/*` を許可リスト転送（汎用プロキシ）。JWT を転送し、内部トークンを付与 | 機能追加時に Web backend を変更せずに済む。認可は Server 側で一元化 |

## 結果（PASS / FAIL / NOT RUN）

（統合時に記入）
