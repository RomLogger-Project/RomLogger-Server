# S3-A — 製品版MCP認証方式の先行検証

発行: 2026-12-19 / 対象: [#70](https://github.com/zawa356/RomRaiderServer/issues/70)（先行技術検証のみ）
S1（#6/#68）と並行実行。最新 main を取得し基準SHAを記録する。S1の作業ブランチや未マージコードには依存しない。

## 目的と制約
MCP通信・認証を自作せず、既存OSSを用いてChatGPT通常チャットから認証された製品MCPへの接続を成立させる最小構成を選ぶ。Entra ID（OAuth/OIDC）を第一候補とし、Basic認証/固定Bearer Tokenも対応クライアントでの比較候補とする。Traefik、Authentik、ContextForge、Redis等を必須にしない。車載APIは既存端末別Bearer Tokenのまま。公開する実データは一切使わない。

## 調査・試作
1. AGENTS.md、docs/server_mvp_roadmap.md、Issue #70/#74、docs/interfaces/mcp.md、既存 app/mcp_server.py、requirements.txt を読む。既存Python MCP SDKのFastMCPと独立FastMCPパッケージを混同しない。
2. 最新の公式資料（MCP仕様、OpenAI、Microsoft Entra ID、候補OSS）を確認し、実際の対応バージョンと参照URLを記録する。Context7は補助に利用可。必要な機能: Streamable HTTP、OAuthリソース/認可サーバー情報、PKCE、クライアント登録方式、redirect URI、access token検証・audience/issuer/期限/スコープ。ChatGPTの現在の接続条件に対して静的登録と動的登録の互換性を確認する。Entra ID連携が直接可能か、OSS OAuth Proxyが必要か比較する。認証フローを推定だけでPASSにしない。
3. 最小の使い捨てMCP試作を作る。ツールは固定の合成データを返す1つで十分。製品DBへの接続、製品ツール6種、権限管理基盤全体の実装はしない。既存OSSの機能を優先して、認可サーバーを独自実装しない。
4. クラウドのテスト環境でMCP初期化・tools/list・tools/call、認証なし/誤ったトークン/期限切れ/スコープ外の拒否を検証する。テスト鍵・ダミーIdP等を利用できる場合は利用し、実Entra IDやChatGPT実接続とは結果を区別する。Basic認証・固定BearerのChatGPTカスタムMCPでの直接利用可否を確認し、非対応なら代替候補に留める。
5. 実Entra IDまたはChatGPTのログイン・公開HTTPSエンドポイントが必要な場合は、人間が行う設定・試験手順を最小限にまとめてNOT RUN/BLOCKEDとする。実テナントのアプリ登録、実際のVPS配備、外部公開、既存コネクタ設定変更を無断で行わない。匿名MCPへのダウングレードや認証回避を代替にしない。
6. 候補比較（既存SDK、独立FastMCP、Entra直接/OSS Proxy、対応クライアント向けBasic/固定Bearer）、追加依存、実装量、運用負荷、ChatGPT互換性、検証根拠を整理し、1案を推奨する。既存SDKのみで満たせない部分が確認できた場合に限り依存追加を提案する。

## 作業境界・成果物
- 独立ブランチ（例 research/s3a-mcp-auth）。S1のAPI/DB/migrations/契約/CIを変更しない。製品依存・PoC本体・Docker本番配備設定も変更しない。必要な試作は隔離ディレクトリで実施し、秘密や実データを保管しない。
- 調査報告を docs/research/2026-12-19_mcp_auth_spike.md に保存する。再現に必要な最小試作・テストのみ必要に応じて同PRに含め、実験用依存は製品 requirements.txt に追加しない。
- Draft PRを作成し #70 に関連付けるが、#70は閉じない。main直接push・無断merge禁止。
- 結果には公式情報の参照URL、検証バージョン、実行コマンド、結果（PASS/FAIL/NOT RUN/BLOCKED）、再現手順、未検証事項、推奨構成、S3で必要な実装・人間の操作を記載する。実認証の接続が未検証なら推奨は条件付き。
- 設定・実装方針が決まる程度の成果で終了する。完全なOAuth製品を作らない。VPS CloudPCコネクタの障害は本作業の対象外。
