# Server S5 進捗台帳（統括所有）

指示書: [docs/instructions/2026-12-20_S5_production_readiness.md](../instructions/2026-12-20_S5_production_readiness.md)
main: `40058fd`（#88 統合後。当初 `a38ec19`）
統合ブランチ: `sprint/server-s5-readiness`（暫定基準 = PR #88 HEAD `84ae580` → 2026-12-20 `e21d459`（#88 レビュー修正、共有契約 v0.4）を取り込み済み。#88 の main マージ後に main を取り込み、固定SHAで要点を再確認する）
統合ゲート: PR #88（`sprint/server-s2-s4` → main）レビュー待ち。S5での重複実装・別統合PRは作らない。

状態の語: PASS（対象HEADで実行し成功）/ FAIL / NOT RUN / BLOCKED（外部要因・承認待ち）/ WIP / 暫定（#88 HEADで実施、最終main未確認）

## タスク

| ID | 担当 | 実行場所 | branch | base | HEAD | PR | 受入 | 状態 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| INT | 統括スレッド | Cloud | `sprint/server-s5-readiness` | #88 `84ae580` | （本コミット） | — | 台帳・統合・最終Draft PR | WIP |
| S5-A | 子スレッド | Lab（Remote Control） | `task/server-s5-lab-smoke` | `sprint/server-s5-readiness` | — | — | 隔離smoke・backup/restore・再起動保持・容量実測・Android wire照合 | WIP |
| S5-B | 子スレッド | Cloud | `task/server-s5-ops` | `96601fe` | `d9dbd27` | #98 | 製品専用起動手順・env許可リスト・公開前チェック・DBロール・バックアップ/監視手順 | PASS（統合済み、ローカルPG16 204 passed、CI 10 check 成功 incl. production-compose）。P2 追補 #100 統合済み。オーナーレビュー P1 2件＋P2 1件を #105 で修正・統合済み |
| S5-C | 子スレッド | Cloud | `task/server-s5-entra` | `96601fe` | `0689115` | #97 | Entra/ChatGPT A〜D のユーザー操作整理・公式手順との差異・D1〜D6 | PASS（統合済み、tests/product_mcp 50 passed・CI 4 job 成功）。実Entra/ChatGPT は NOT RUN（公開承認待ち）。U0 回答済み（ChatGPT Plus、PoCでカスタムMCP登録成功） |
| S5-D | 子スレッド | Cloud | `task/server-s5-data-design` | `96601fe` | `c6732dc` | #90 | データ活用の次期設計・Issue案のみ | PASS（統合済み、文書のみ・試験 NOT RUN）。起票 #91〜#95、Android#23（#96 で追記） |

所有範囲: 共有 compose / env 例 / README は S5-B が所有し、他タスクが変更する場合は統括経由で調整する。本台帳と指示書は統括のみ更新する。

## 統合履歴

| 日時 (UTC) | 内容 | 統合後HEAD | 試験 |
| --- | --- | --- | --- |
| 2026-12-20 | 統合ブランチ作成（#88 HEAD 起点、暫定）、本台帳追加 | `96601fe` | 文書のみ。#88 CI 全11 job 成功（#88 側記録） |
| 2026-12-20 | #96 S5-D Issue番号追記 | `9f6d845` | NOT RUN（文書のみ） |
| 2026-12-20 | #97 S5-C 統合（受入シート U0〜U4/D1〜D6、差異 G1〜G14、setup.md 管理者同意・mock車両登録、preflight試験） | `6644fa1` | tests/product_mcp 50 passed（S5-C、PG16）、CI 4 job 成功 @0689115 |
| 2026-12-20 | #105 S5-B 公開前P1（MCPホストのアクセスログ path-only 要件＋check_ingress_log.sh、backup 暗号化必須で鍵未設定は fail closed）＋P2（db_roles check を全表・全列の実効権限へ） | — | CI 10 job 成功 @defabd2、ローカル受入 43 passed（S5-B） |
| 2026-12-20 | main `40058fd`（#88 統合、#101 指示書）を取り込み。以後の基準は最終 main | （本コミットの親） | push CI で確認 |
| 2026-12-20 | #104 S5-C P2 追補（オーナーレビュー：受入シート §8・D6・U2 を合成データの期間/項目へ、include_synthetic 明示） | — | CI 成功 @524b2d0（文書のみ） |
| 2026-12-20 | #100 S5-B P2 追補（healthcheck の .partial 除外、SCRAM 検証子送信、app ロール列単位 UPDATE、backup 名ナノ秒＋mv -n） | — | CI 10 check 成功 @433253a、ローカル受入 32 passed（S5-B） |
| 2026-12-20 | #99 S5-C 追補（受入シート U2・setup.md B を compose.production.yaml＋合成専用新DBへ） | — | CI 成功 @4ad71cc（文書のみ） |
| 2026-12-20 | sprint/server-s2-s4 `e21d459`（#88 レビュー P1/P2 修正、共有契約 v0.4）を取り込み | `02e96eb` | push CI 7 job 成功 @7e5a202 |
| 2026-12-20 | #98 S5-B 統合（compose.production.yaml、product-v1 env_file 廃止、db_roles owner/app/mcp、production_readiness.md、backup/healthcheck、CI production-compose）。独立レビュー P0/P1 なし、P2 4件（healthcheck の .partial 誤検知、ALTER ROLE PASSWORD のログ露出、command_requests 全列UPDATE、同秒backup上書き） | — | CI 10 check 成功 @d9dbd27 |
| 2026-12-20 | #90 S5-D 統合（設計メモ・Issue案 D-1〜D-6、文書のみ） | `343e1d4` | NOT RUN（文書のみ） |

## 公開前 readiness（指示書 §3）

| 項目 | 担当 | 状態 |
| --- | --- | --- |
| PR #88 レビュー・main統合 | オーナー/ChatGPT | PASS（2026-12-20 main `40058fd` に統合） |
| OAuth 情報が入口ログに残らない（#105、production_readiness §5 #16） | S5-B（手順・検査スクリプト） | スクリプト PASS／入口 NOT RUN → 公開 BLOCKED 要因 |
| HTTPS・未認証401・別車両拒否・OAuth redirect/scope・DCR rate limit・実バインド・PoC非公開 | S5-B（手順）/S5-A（Lab再現） | NOT RUN |
| backup→別DB restore・再起動保持 | S5-B（CI production-compose で PASS）/S5-A（Lab） | CI PASS、Lab NOT RUN |
| 容量目安（1日/1か月概算） | S5-A | NOT RUN |
| MCP位置情報の既定（S5-D D-1）：実GNSSを ChatGPT 接続へ付与する前に方針決定・実装 | オーナー判断→#91 | 未決（合成データ受入の阻害ではない） |
| 本番候補VMの選定・公開許可 | ユーザー | 未依頼（A/B完了後に依頼） |
| 実Entra/ChatGPT A〜D（D1〜D6） | S5-C＋ユーザー操作 | BLOCKED（公開承認待ち）。#70/#72 OPEN |

## 後続候補（非ブロッキング）

- #88 最終再レビュー残余：read_model `_WINDOW` が `captured_at >= since` のみで上限が無く、未来時刻が短期統計に残り得る。運転中音声受入の前に now＋許容差で除外するか不確かさを明示（最終PR時に Issue 化）。

## 他タスクとの調整

- #101 端末ペアリング（PR #103、base=main）：migration 0008_device_enrollment（down=0007）。統合順は #88 → S5 → #103。db_roles POLICY（v1_enrollment_codes / v1_enrollment_attempts、app の v1_devices INSERT）と本番 compose の ROMLOGGER_ENROLLMENT_SECRET / ROMLOGGER_TRUSTED_PROXIES は #103 側で追加（#103 が先に main へ入った場合は S5 統括が取り込み時に追加）。

## オーナー確認点

- DBロール（S5-B）：`romlogger_app` に `v1_vehicles.created_at` の列単位 UPDATE を許可（行ロック用）。owner ロールはスーパーユーザーのまま（初期化ユーザー）。残余リスクは docs/ops/production_readiness.md。
- `/register` のレート制限は入口未構築のため未確認 → 入口構築まで公開 BLOCKED。

## 人間の操作待ち

- PR #88 のレビューとマージ。
- 本番候補VM/VPSの選定と公開許可（S5-A/B 完了後にまとめて依頼）。
- Entra 管理センター・ChatGPT コネクタ操作：[受入シート](../ops/entra_chatgpt_acceptance_s5.md) U1〜U4（公開承認後）。U2 は製品専用起動へ揃え済み（#99）。
