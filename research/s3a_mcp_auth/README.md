# S3-A MCP認証 使い捨て試作（製品コードではない）

報告書: [docs/research/2026-12-19_mcp_auth_spike.md](../../docs/research/2026-12-19_mcp_auth_spike.md)

- 製品の `requirements.txt`、`app/`、`product_v1/`、CI、Docker設定には一切組み込まない。
- 合成データを返すツール1個のみ。秘密・実データ・実テナント情報は含まない（鍵・トークンは試験ごとに生成）。
- 2候補は依存が衝突する（候補Bは mcp 2.x 必須）ため、venv を分ける。

```bash
# 候補A: 公式 MCP Python SDK 1.x（リソースサーバーのみ）
python3 -m venv /tmp/s3a-a && /tmp/s3a-a/bin/pip install -r requirements-sdk.txt
/tmp/s3a-a/bin/python -m pytest -v -p no:cacheprovider test_sdk_rs.py

# 候補B: 独立 FastMCP OAuthProxy / AzureProvider + ダミーOIDC IdP
python3 -m venv /tmp/s3a-b && /tmp/s3a-b/bin/pip install -r requirements-fastmcp.txt
/tmp/s3a-b/bin/python -m pytest -v -p no:cacheprovider test_fastmcp_proxy.py
```
