# S3-B — 認証付き製品MCP (#70)
前提: #80の研究・試作をmainから利用。S2とは先行並列可。実DB接続はS2契約確定後。
## 構成と境界
- docs/research/2026-12-19_mcp_auth_spike.md、research/s3a_mcp_auth、#70、docs/interfaces/mcp.mdを読む。FastMCP 4.x AzureProvider＋Entra IDを条件付き第一候補。既存PoC/製品APIのmcp<2を変更せず、MCPは別プロセス/独立依存・同じPGの参照層を利用。独自OAuth認可サーバーやbroker、Traefik/Authentik/ContextForge/Redisを必須にしない。新しいプロキシを追加するなら理由明記。既存TLS入口を選択可能とし、アプリ自身が特定proxyに依存しない。
- FastMCP/SDKをpin、既存PoCの匿名合成エンドポイントと製品MCPを分離。秘密は環境変数/保護ストアで注入、HTTPS・issuer/audience/期限/署名/スコープ検証、永続署名鍵と認可データの再起動耐性。テナント/ユーザーの固定許可と車両スコープをFail closed。認証と認可を区別し、端末BearerをMCP認証に流用しない。ユーザーID/rolesは検証済みtokenから導出、本文自己申告不可。
- Step A: 認証、MCP起動、Mock read interface・合成データ1件、Docker/CI、単体試験をS2と並行。実EntraがなくてもOSS模擬IdPでOAuth発見/PKCE/token/MCPを通す。研究のNOT RUNだった候補B 403、scope/ユーザー/車両拒否・refresh・再起動永続性を試験。証明書検証を無効化しない。
- Step B: S2の合意済み参照層と接続し、#70の6ツールを実装。最新複数項目・短時間統計、履歴とページングをサポート。必要な情報のみ構造化応答、単位/時刻/鮮度/欠測/合成を必ず保持、レスポンス上限。MCPテストでは実PG16、ツール個別スコープ、他車両/無認証/期限/失効/過大query。S3-Cの提案ツールはその契約後に小さなadapterのみ追加、権限・承認は迂回しない。
- 実Entraアプリ登録・公開HTTPS・ChatGPTカスタムコネクタ追加は別途ユーザー承認。#80 §6手順を更新して早めに必要操作を提示し、待機で他工程を止めない。実認証のGOは模擬データで通常ChatGPT呼出しと認証拒否確認後。Live/音声は可能な範囲で検証、非対応なら制約明記し通常チャットMVPを阻害しない。Basic/固定Bearerは互換クライアント向け候補のみでChatGPTの認証迂回に使用しない。
## 終了条件
実装＋模擬OAuth＋実PG/CI成功、実Entra/ChatGPTは実施時のみPASS。未実施なら #70 の最終Closeを保留、S4へのBLOCKED条件を記載。別依存・Compose・安全な設定例・運用文書、独立PR。公開配備やコネクタ設定は無断で行わない。
