# RomLogger Server — 開発エージェント向け

作業前に [Server先行MVPロードマップ](docs/server_mvp_roadmap.md) と [Issue #74](https://github.com/RomLogger-Project/RomLogger-Server/issues/74)、対象Issueの受入条件を読む。既存の要件・基本設計・通信契約・試験計画は docs/README.md から参照する。Server MVP の現況・残課題は [docs/server_mvp_status.md](docs/server_mvp_status.md)（2026-12-20 以降の正本）、2026-10 までの実装履歴は docs/implementation_progress.md で確認する。

- Server MVP優先。Windows Agent、Androidアプリ、実車制御の実装を自動で開始しない。
- P0/P1の阻害問題を優先。P2/P3は別Issueへ記録し、現行PRに混ぜない。新たな基盤一般化を受入条件に追加しない。
- 原則1 Issue単位のPR。Issueとの関連、変更範囲、受入条件、実試験の結果（PASS/FAIL/NOT RUN）、残課題をPR本文へ記載する。対象HEADと試験証跡を明記し、mainへの直接pushをしない。
- 既存製品DB/PoCを保護する。既存Alembic migrationを編集せず、必要な新規migration・互換性試験を作る。
- GPS/IMUの受信は #68 の範囲。実測・合成を区別し、位置情報と端末トークンを公開しない。
- 実車接続・ECU操作・本番DB操作・配備は開発CIとは分離する。実車動的操作は独立安全条件と受入が成立するまで無効。
- 既存IssueとMVPロードマップの進捗を更新する。レビュー指摘を理由に無制限にスコープを拡大しない。

- 実装・研究の個別指示書は [docs/instructions/README.md](docs/instructions/README.md) で管理する。明示された指示書だけを実行し、他スレッドの作業と混ぜない。
