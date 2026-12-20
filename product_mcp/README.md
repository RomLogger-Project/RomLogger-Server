# product_mcp — 認証付き製品MCP（#70, S3-B）

別プロセス・別依存（`requirements.txt` は fastmcp 4.2.10 / mcp 2.x を pin。リポジトリ直下の `requirements.txt` は `mcp<2` のまま）。

- 運用・環境変数・付与CLI・既知の挙動：[docs/ops/product_mcp.md](../docs/ops/product_mcp.md)
- 実Entra／ChatGPT接続の人間操作：[docs/ops/product_mcp_entra_chatgpt_setup.md](../docs/ops/product_mcp_entra_chatgpt_setup.md)
- 契約：[docs/interfaces/server_s2_s4_shared_contracts.md](../docs/interfaces/server_s2_s4_shared_contracts.md)

| ファイル | 役割 |
| --- | --- |
| `config.py` | 環境変数の読込（https・秘密・単一テナントを強制、不足なら起動拒否） |
| `auth.py` | FastMCP OAuthプロキシ（Entra=AzureProvider／汎用OIDC）、暗号化永続ストア |
| `authz.py` | 検証済み `iss|sub` → 付与表（0007）→ `Principal` |
| `server.py` | ツール（契約の薄いadapter）、安全なエラー、応答上限、`/healthz` |
| `backends.py` / `mock_backend.py` | 参照層・計画サービスの選択。`mock_backend` は S2/S3-C 統合までの合成代替 |
| `admin.py` | 付与管理CLI（追記式監査） |
