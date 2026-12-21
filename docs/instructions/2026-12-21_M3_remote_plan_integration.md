# M3 追加スプリント: Android遠隔計測プロファイル変更の契約完成

発行 2026-12-21 JST。対象 RomRaiderServer。MVPの中核である音声/LLM経由の**読み取り専用計測項目・周期の変更**をAndroidへ届けるため、S4-Aで発見された契約不足を解消する。本番Serverの構築やW6認証・Webの配備準備は別作業。新たな基盤を増設しない。
対応: #145（複数センサー照合）、#146（claim版の分離）、#144（unknown終結）。親 #71/#128。Android側 #60、PR #59 / docs/progress/S4-A3-server-e2e.md。Android側の独立指示書は https://github.com/zawa356/RomLogger_AndroidApp/blob/instructions/s5-remote-plan-integration/docs/instructions/2026-12-21_S5_remote_plan_integration.md 。

## 更新方針（2026-12-21・優先）
- 最初から完成形を作り込まず、まず動く縦断経路（記録→送信→遠隔計測変更→継続記録）を作り、小さな動作確認・修正・リファクタリングを重ねる。P0/P1・安全/認可/データ保全は必須、P2/P3や将来の拡張は後続Issueへ。不要な抽象化・新基盤・新規ブランチ乱立・形式的な承認待ちを避ける。
- ユーザーが18:00〜19:00 JST頃に離席する間も、既存タスクを止めず、実機不要の実装・隔離試験・CI・レビュー・修正を自律的に進める。契約待ちは既存契約またはfixtureで先行し、他のタスクを進める。作業は既存の統合ブランチ/Draft PRに集約する。物理端末・本番更新・mainマージは今回の離席中の許可範囲外。戻った時に必要な判断だけをまとめて提示する。
- 実車受入は後日の別スプリントや別ビルドを前提としない。固定プロファイル読取、ローカル切替、MCP/Server経由の変更を、同じ統合Field Test APK・同じ停車中の受入セッションで順番に確認できるよう準備する。受入開始時に対象APK・車両・試験範囲を所有者が確認し、遠隔計測変更を含む範囲で明示許可する。基本読取に失敗した場合は遠隔試験を実施しない。遠隔計測変更はECUへの読み取り項目・周期の範囲のみ。既存のコマンド承認、ローカル停止・安全ゲート・対象/期限・allowlistを維持。初期状態は無効、所有者の明示操作で当該試験セッションのみ有効にできること（Serverだけで有効化不可）。追加のビルドや再承認待ちを機械的に要求しない。
- S4-BとS5-Aは並行作業のままでよいが、成果物を別々に終わらせない。S4-B統括がS5-Aのレビュー済み成果と契約確定版を取り込んだ統合候補APKをActionsで生成する。先に完成した固定プロファイル候補も有効な成果物として保持し、未完成の遠隔機能のせいで基礎試験用APKを遅らせない。契約未対応・安全条件不足の場合は対象機能を無効のまま明示し、準備できた範囲で進める。

## 1. 基準・作業境界
- 指示書branch: instructions/m3-remote-plan-integration（基準 main dc829377dd62128c97cd7b3305bbbddaad40e320、#142 W6マージ後）。最新mainと既存作業の状態を確認して独立統合branch sprint/m3-remote-plan-integration を作り本指示書を取り込む。作業前に AGENTS.md、docs/server_mvp_status.md、roadmap、各Issue、docs/interfaces/server_agent_wire_v1.md、measurement_plan_v1.md、admin_api_v1_plans.md、OpenAPI、対応実装・テスト、Android S4-A3証跡を読む。
- CI、クラウド、Ubuntu Labの隔離PG16/使い捨てDB・合成端末のみ。実車、物理ADB/USB、実位置、実車両、Contabo本番VPS/DB/Cloudflare/Entra、本番フラグ、実端末配送は禁止。ECU制御/書込み、FW/ROM、任意raw命令を追加しない。既存の認可・スコープ・明示承認・有効期限・revoke・lease・監査を維持。MCPは下書きと状態確認、承認は既存の独立した操作のまま。
- Serverの本番公開とread-only APIは維持する方針。本PRで本番を操作しない。今回の開発中はclaim/apply既定OFFと隔離模擬端末限定を維持する。契約確定後は、同じ停車受入の中で所有者が明示許可した試験端末に限定して配送できるよう、既存設定・運用手順を準備する（本番変更自体は行わない）。固定プロファイル実車試験の準備を本作業で遅らせない。
- 統括は docs/progress/M3-remote-plan-integration.md に版/担当/PR/契約案/受入を記録。独立worktreeで R1〜R3を並行。最初に共有する契約の変更点を文書で合意し、Android #60 に早期コメントで具体的なJSON/OpenAPI/互換規則・基準SHAを共有（案と確定を区別）。各タスクの共有wire/DB/commands.pyの編集は統括が調整。Context7、GitHub、Serena、pr-review-toolkit、Superpowers等を必要に応じ活用。余計な新機能なし。

## 2. タスク
### R1 #145: 複数センサーの観測照合
- Androidは1 profile revision=1 sensor_kind、同一run内の独立segment。現行単一 observed_profile_revision_idを維持し、任意複数revision等の簡潔な後方互換契約でECU/GNSS/IMU混在計画の適用報告とqualityを照合する。
- 同一端末/車両、認可・登録済みrevision、実際の適用後の対象観測・項目・単位・出所を確認する。単なる定義存在、別run・旧segmentの後着、異なる実行のデータで observed を偽陽性にしない。合成は合成。欠測・不適合はunverifiable等で明示。
- 実装/テスト、必要最小限のmigration（既存migrationは変更しない）、既存0009からの移行/既存端末・MCP/W6回帰。旧単一revisionクライアントも正常。

### R2 #146: claim対象版と適用済み版の分離
- 既存 current_plan_revision_id（承認対象の照合）と、端末が実際に適用した版（例: applied_plan_revision_id）を意味的に分離する。null/未送信の扱いと旧client後方互換を明記。
- applyの重複配送防止、未適用時のsuspend/許可撤回・期限・対象/端末失効、unknown時の保守的挙動、応答前後競合を試験。ローカル停止が最優先。claimが来ないことを適用成功としない。

### R3 #144: unknownの安全な終結
- 管理者が実端末の状態を確認のうえ、理由付き failed/cancelled 等で終結できる最小CLI/必要であれば既存管理API。unknownをverifiedに変更しない、自動再実行しない。監査と割当・車両権限、遅延reportとの競合を検査。
- 終結後の新しい明示承認された指示の配送を合成試験。Web UI拡張はこのスプリントの必須条件にしない（既存API/CLIで達成可能なら後続）。

### R4 統合
- R1〜R3のIssue単位Draft PRを独立レビューし、P0/P1修正、統合branchだけに取り込み。docs/interfacesとOpenAPI、実際に動くJSON例・後方互換・解禁条件を確定。Android担当に確定SHAを共有し、Android合成E2Eの結果を確認（Androidコードの変更は担当側）。
- 既存MCPのsubmit_plan_draft/list_plannable_parameters/get_plan_status、Web W4の編集/承認、Android登録/同期を回帰検証。新規MCP基盤/IdP/外部依存追加は不要。
- Server #94 表示プリセットは重複起票しない。計測変更を優先し、契約がない表示配信は別スプリント（今回の非ブロッカー）。Androidで実際に取得する項目を表示することは別の配信契約を要しない。
- main向け統合Draft PR、CI/隔離Lab受入、API互換と移行/ロールバック説明、実車/本番未実施・未解決事項を記載しChatGPTレビューを依頼する。mainマージ・本番配備は未承認。

## 3. 完成条件
3件の契約/試験が完了（または理由付きBLOCKED）、Server既存機能回帰、隔離PG16と合成端末の承認→配送→複数センサー切替→報告→観測の関連付け、拒否/重複/unknown/suspend、Androidとの照合表、通常本番フラグOFF。P2/P3は別Issueに残す。実車試験はAndroid側統合Field Test APKでの一回の停車受入に読み取り確認・遠隔変更確認を含める。必要なServer更新は別途所有者が承認する。今回の開発は本番未変更で完了できる。

## 追補（2026-12-21）Androidの2秒ポーリング・10秒以内の適用目標への対応
- Androidは記録中に既存HTTPS `commands/claim` を2秒間隔で呼ぶ（1台あたり平常時おおむね0.5 claim/s、ほかにreconcile/report等）。停止中は低頻度。既存のコマンド認可、承認、期限、lease、revoke、監査、バックオフを維持。新規Push基盤等は不要。
- 正常通信時、Serverで承認が確定・配送可能になった時点からAndroidで新プロファイルによる記録開始まで10秒以内を目標とする。MCP生成/人の承認待ちと通信断等は対象外。現行claim/配送の周期・ボトルネックを確認し、不必要な固定待ちやレート制限競合があれば最小限修正する。失敗を成功と扱わない。
- 隔離Labで既存契約の繰り返しclaim・空claim・report・複数回の承認/適用フローを試し、Server側所要時間とAndroid E2Eの計測結果を共有する。1台規模で必要十分な検証とし、不要な性能基盤の導入や本番変更は行わない。
