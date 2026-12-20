# 本番VPS構築 追補 — ChatGPT / Claude 共通MCP接続

作成: 2026-12-20 JST  
対象: #70 / #72（本番接続準備）  
実行者: 既存の本番VPS構築・検証スレッド。新しいスレッドや開発スプリントは不要。  
親指示書: [専用本番VPSの構築・受入](2026-12-20_PROD_vps_deployment.md)。安全・公開承認境界はそのまま。

## 方針

- RomLoggerのRemote MCPをChatGPT専用にせず、Claude MaxのカスタムRemote MCPコネクタにも接続できる設定にする。製品API/DB/Entra認証と既存FastMCP OAuthプロキシの共用、同じ本番MCP URLを維持。別MCPサーバー、別Entraアプリ、AI API契約、新たな認証方式は今回不要。
- 現行main（確認時 `a1733b2`）の `product_mcp/config.py` は ChatGPT の2つのredirectのみを既定とする。設定値は既定を**置換**するため両方を残すこと。 `compose.production.yaml` は `MCP_ALLOWED_REDIRECTS` を既に product-mcp へ渡している。コード修正は不要。
- Claude公式の[カスタムRemote MCP接続手順](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)（2026-12-20確認）はOAuth/DCR/CIMDの選択肢と `https://claude.ai/api/mcp/auth_callback` を案内している。このURLを候補として許可リストに明示追加し、実際のDCRで用いられるredirectが一致することは受入で確認する。
- 本番VPSに恒久的なstagingを別建てしない。本番用URL・本番構成で最初は合成データのみの隔離DBを使用し、承認後に実認証受入。合格後、別の実用DBへ切替（試験DBの削除/切替はオーナー承認）。実データの混在や既存公開ゲートの省略はしない。

## 設定

VM上のGit管理外 `.env.production` に以下を設定する。既存ファイルがある場合は他の設定/秘密を変更せず、この項目のみ追記または更新。未配備なら雛型/構築手順に記載。起動済みなら安全に計画した再作成で反映し、他の実行中の作業を中断しない。

```dotenv
MCP_ALLOWED_REDIRECTS=https://chatgpt.com/connector_platform_oauth_redirect,https://chatgpt.com/connector/oauth/*,https://claude.ai/api/mcp/auth_callback
MCP_ENABLE_CIMD=false
```

- OAuth redirectを全許可にしない。ClaudeのURLは完全一致。追加の正式なcallbackが必要と判明した場合は公式文書/実クライアントで確認し、最小限追加する。既存ChatGPT向け許可リストを緩めない。
- **この設定はFastMCP→下流MCPクライアントのredirect。** EntraのWeb redirect URIは引き続き `https://<本番MCPホスト>/auth/callback` のみ。ChatGPTやClaudeのcallbackをEntraへ直接登録しない。scope、subject/grant、JWT/PKCE、DCR rate limit、入口ログ秘匿、認証を維持。
- ClaudeコネクタはOAuthの Automatic registration (DCR) を選ぶ。実接続でCIMDが必要と判明するまでは既定off。失敗した場合は認証を無効化したりワイルドカードで回避しない。CLI等で別のcallbackが必要なら別検討。

## 最小確認・終了条件

1. 非公開環境で、3候補が既存設定ローダ/Composeの許可リストとして反映され、第三者の無関係なredirectは拒否されることを模擬DCR/既存試験で確認する（実認証情報不要）。設定の確認で.env全体・秘密・ログを出力しない。
2. オーナーが公開/Entra/コネクタ接続を別途許可した後、既存 [実Entra・ChatGPT受入シート](../ops/entra_chatgpt_acceptance_s5.md) をそのまま実施する。Claudeは同じホストの `/mcp` へ別クライアントとして登録し、合成データで認証・未付与拒否・付与後の参照・期限/取消（必要十分な正常・異常系）を確認。両方の接続で既存の認可境界が維持されること。声による呼出しは停車中/非運転時に別途確認。
3. Claudeの実接続未検証はNOT RUNとし、既存ChatGPT側のMVP公開ゲートを緩めない。Claude固有の制約だけで既存MVPを不必要に遅らせない。実座標のAI提供は#91、Androidの実機登録/データ受入は#101のゲートを守る。
4. 変更した設定名（秘密値不要）、実行SHA、結果、残作業を親スレッドに報告。製品コード変更/新規PRは今回不要。GitHubに記録する場合は匿名化した結果のみ。実公開、Entra管理、ChatGPT/Claudeコネクタのユーザー操作、秘密入力はオーナーの承認・操作まで待つ。
