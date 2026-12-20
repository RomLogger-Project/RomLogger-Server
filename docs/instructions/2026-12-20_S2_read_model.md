# S2 — 製品DB参照・検索 MVP
対象: #69（#6の製品検索残件）。開始: #78統合済みmain、統括指示書の基準SHA。#70認証／#71配送と並行可。
## 実装
- AGENTS、roadmap、#69、docs/interfaces/mcp.md、docs/mcp_detailed_design.md、telemetry_query_v1.schema.json、product_v1 schema/DB/store、#78 wire §4.5を読む。
- PostgreSQL v1_* を正本とする単一の参照層を作る。PoC、受信契約、既存migrationは保持。新broker/cache/時系列DB不要。SQLは固定・parameter binding、車両スコープは認証主体の許可集合から必ず照合し任意SQL不可。
- 6ツールの参照境界を先に文書化しS3-Bへ共有: list_vehicles/get_vehicle_status/list_parameters/list_measurement_runs/query_telemetry/get_telemetry_stats。型、引数、結果、エラー、スコープ、fixtureを固定。車載端末BearerとMCP主体は分離。参照層はMCP依存なし。MCP統合担当と共有契約に変更が必要なら統括経由。
- リアルタイム用途: 一回で複数項目の最新実測値（合成は明示選択）、取得時刻、受信時刻/最新性、車両/端末/run/segment/profile/単位/source_kind/sensor_kind、欠測とstale、接続/計測状態。短い時間範囲のcount/min/max/meanを取得。最新値は到着順でなく取得時刻＋安定tie-breakで、古い後着に最新を上書きさせない。観測間を同時測定と誤認させない。
- 帰宅後用途: 時刻範囲、車両、run/segment、parameter IDs、source/sensor絞込み、ページングで生データ全量へ到達。複数profileで異単位を混ぜて集計しない。欠測を0や補間で埋めない。位置も認可内のみ、エラーやログに値を出さない。実測・合成分離、旧sensor_kind NULLはecuとして扱う。
- 行/列/応答bytes/時間範囲・DB query timeoutの上限を明記。cursorを認可主体・車両・フィルター・排序・取り込み境界に束縛し、改ざん/異条件/他車両を拒否。後着含む一貫したページ。高度DSL/anchor・地図・監視・保存分析は後続。
- 実PG16で後着、重複、複数車両、混在profile/異単位、欠測、cursor境界、上限、最新＋短期統計、旧ECU・任意GNSS/IMUを試験。取得/再送側の回帰とCI追加。小規模合成データで取得時間・件数を記録し、不必要な性能最適化をしない。
## 完成条件
#69のMVP受入、共有参照契約、PG16/CI成功、S3-B接続可能。独立PR（baseは統括指示書）。#6の検索残件は結果を注記し、P2残件は完了扱いしない。実車不要。
