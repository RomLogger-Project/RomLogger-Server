"""Web Console authentication (shared contract docs/interfaces/web_auth_v1.md).

Local username/password login with server-side sessions (W6-A) and optional generic
OIDC SSO with the auth modes local / hybrid / sso_only (W6-B). Everything is stored
in a small Web-only SQLite auth store; the product DB is never written.
"""
