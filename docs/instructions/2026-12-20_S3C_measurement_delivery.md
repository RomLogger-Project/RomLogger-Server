# S3-C — Server主導の計測設定・配送 (#71)
前提: #78統合済み、既存commands/claim/report/reconcileおよびTask/Plan/Approvalを流用。S2/S3-Bと並行でserver側業務とfixtureを実装可能。
- #71/#10、wire v1/Agent OpenAPI、既存product_v1のcommand・能力・DB実装とテストを読む。既存契約の変更は必要最小の後方互換追加に限り、合意版/証跡を更新。既存migration変更禁止。
- 能力から選択可能なECU/GNSS/IMU項目・定義/単位・周波数/項目上限を提示。未検証能力はそのように表示。計測計画を不変revisionとして作成、旧設定維持、認可対象/版/期限/項目/過大設定を検証。管理CLIまたは既存APIでユーザーの明示承認を永続化。自然言語やAIの提案のみで承認しない。
- 既存claim/report/reconcileから承認済み計画payloadを取得できる最小拡張を設計、期限/lease/対象車両/端末/版/scope/重複・失効・状態不明を検証。操作受付/配送/適用/品質確認を別状態として扱う。模擬端末でのみapply_measurement_planを試験可能にする。本番での実車動的適用は既定無効のまま。
- #71のMCP提案（draftの作成・結果照会）に必要な関数を独立して公開契約化し、S3-B担当へadapterを依頼。承認・実行権限は別、readerから書込みを禁止、plannerの車両認可を確認。承認の自動化・ECU書込み・任意コマンド・常駐LLMは禁止。
- Androidの計測/表示profileは独立設定。まず計測設定のpayloadを確定。表示preset遠隔変更を既存契約で扱えない場合は差分とIssue候補を記録し、今回の#71に無断で大規模追加しない。Android repoは参照のみ。
- 実PG16＋模擬clientで能力→draft→承認→claim→設定→観測→ACK→参照、未承認/期限/別端末/過大/未知ID/再配送/再起動/失敗・旧版の回帰。参照はS2の接口が統合後に接続。それまでは診断/fixture。Agent/OpenAPIテスト・必要CIを追加。
## 完了
#71のMVP範囲、模擬配送・結果管理、契約文書・CI、未解禁フラグ、独立PR。実車・Androidに触れない。S3-Bとの接続は統括が担当。
