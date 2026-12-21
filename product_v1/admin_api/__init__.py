"""Internal management API for the Web Console (W3/W4, #129/#128).

Contract: docs/interfaces/web_w1_w4_shared_contracts.md §3 and admin_api_v1*.md.
Separate optional service (``uvicorn --factory product_v1.admin_api.app:create_app``),
reachable only on the internal network. It never changes the agent API, MCP or ingest.
"""
