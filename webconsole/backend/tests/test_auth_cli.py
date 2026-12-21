"""W6-A/B: the server-side auth CLI (python -m romlogger_web.auth.cli)."""
from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from authutil import BASE, authenticate, login, make_settings, temp_auth_path
from romlogger_web.app import create_app
from romlogger_web.auth import cli

BACKEND = Path(__file__).resolve().parents[1]
PW = "correct-horse-battery-1"


@pytest.fixture
def env(monkeypatch):
    path = temp_auth_path()
    for k in list(os.environ):
        if k.startswith("WEB_OIDC_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("WEB_AUTH_DB_PATH", path)
    return path


def pwfile(tmp_path, value=PW, mode=0o600, name="pw"):
    f = tmp_path / name
    f.write_text(value + "\n")
    f.chmod(mode)
    return str(f)


def run(*args) -> int:
    return cli.main(list(args))


def db(path):
    c = sqlite3.connect(path, isolation_level=None)
    c.row_factory = sqlite3.Row
    return c


def test_create_owner_and_login(env, tmp_path, capsys):
    assert run("create-owner", "--username", "Owner1", "--password-file", pwfile(tmp_path)) == 0
    out = capsys.readouterr()
    assert PW not in out.out + out.err and "argon2" not in out.out
    row = db(env).execute("SELECT * FROM users").fetchone()
    assert row["role"] == "owner" and row["username"] == "owner1" and row["password_hash"].startswith("$argon2id$")
    assert stat.S_IMODE(os.stat(env).st_mode) == 0o600
    assert run("create-owner", "--username", "owner1", "--password-file", pwfile(tmp_path)) == 1   # exists
    app = create_app(make_settings(None, auth_db_path=env))
    with TestClient(app, base_url=BASE) as c:
        assert c.get("/api/auth/config").json()["setup_required"] is False
        assert login(c, "owner1", PW).status_code == 200


def test_password_file_rules(env, tmp_path, capsys):
    assert run("create-owner", "--username", "o", "--password-file", pwfile(tmp_path, mode=0o644)) == 1
    assert "chmod 600" in capsys.readouterr().err
    assert run("create-owner", "--username", "o", "--password-file", pwfile(tmp_path, "short", name="s")) == 1
    assert run("create-owner", "--username", "o", "--password-file", str(tmp_path / "missing")) == 1
    assert run("create-owner", "--username", "bad name!", "--password-file", pwfile(tmp_path, name="b")) == 1
    assert db(env).execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def test_no_tty_without_file_refuses(env):
    r = subprocess.run([sys.executable, "-m", "romlogger_web.auth.cli", "create-owner", "--username", "o"],
                       cwd=BACKEND, env={**os.environ}, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 1 and "--password-file" in r.stderr


def test_set_password_revokes_and_unlocks(env, tmp_path):
    run("create-owner", "--username", "o1", "--password-file", pwfile(tmp_path))
    app = create_app(make_settings(None, auth_db_path=env))
    with TestClient(app, base_url=BASE) as c:
        authenticate(c, "o1", PW)
        for _ in range(5):
            login(c, "o1", "wrong-password-x")
        assert login(c, "o1", PW).status_code == 429
        assert run("set-password", "--username", "o1", "--password-file", pwfile(tmp_path, "new-password-0001", name="n")) == 0
        assert c.get("/api/auth/session").status_code == 401
        assert login(c, "o1", "new-password-0001").status_code == 200


def test_unlock_and_revoke_and_disable(env, tmp_path):
    run("create-owner", "--username", "o1", "--password-file", pwfile(tmp_path))
    run("add-user", "--username", "v1", "--role", "viewer", "--password-file", pwfile(tmp_path, name="v"))
    run("add-user", "--username", "v2", "--role", "viewer", "--no-password")
    app = create_app(make_settings(None, auth_db_path=env))
    with TestClient(app, base_url=BASE) as c:
        for _ in range(5):
            login(c, "v1", "wrong-password-x")
        assert login(c, "v1", PW).status_code == 429
        assert run("unlock", "--username", "v1") == 0
        assert login(c, "v1", PW).status_code == 200
        assert login(c, "v2", "").status_code == 401                          # no password set
        assert run("revoke-sessions", "--username", "v1") == 0
        assert c.get("/api/auth/session").status_code == 401
        authenticate(c, "v1", PW)
        assert run("disable-user", "--username", "v1") == 0
        assert c.get("/api/auth/session").status_code == 401
        assert login(c, "v1", PW).status_code == 401
        assert run("enable-user", "--username", "v1") == 0
        authenticate(c, "v1", PW)
        assert run("revoke-sessions", "--all") == 0
        assert c.get("/api/auth/session").status_code == 401
        for i in range(30):
            login(c, f"x{i}", "wrong-password-x")
        assert run("unlock", "--all") == 0
        assert login(c, "v1", PW).status_code == 200
    assert run("disable-user", "--username", "ghost") == 1


def test_status_and_audit_have_no_secrets(env, tmp_path, capsys):
    run("create-owner", "--username", "o1", "--password-file", pwfile(tmp_path))
    capsys.readouterr()
    assert run("status") == 0
    out = capsys.readouterr().out
    assert "mode: local" in out and "o1" in out and "role=owner" in out
    assert PW not in out and "$argon2" not in out
    audit = [tuple(r) for r in db(env).execute("SELECT event, actor, result, detail FROM auth_audit")]
    assert ("cli_create_user", audit[0][1], "ok", "owner") == audit[0] and len(audit[0][1]) == 16
    assert "o1" not in str(audit)


def test_backup_restore(env, tmp_path):
    run("create-owner", "--username", "o1", "--password-file", pwfile(tmp_path))
    out = tmp_path / "backup.sqlite3"
    assert run("backup", "--out", str(out)) == 0
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o600
    assert run("backup", "--out", str(out)) == 1                              # never overwrites
    app = create_app(make_settings(None, auth_db_path=str(out)))               # restore = use the copy
    with TestClient(app, base_url=BASE) as c:
        assert login(c, "o1", PW).status_code == 200


def test_mode_and_links(env, tmp_path, monkeypatch, capsys):
    run("create-owner", "--username", "o1", "--password-file", pwfile(tmp_path))
    assert run("set-mode", "hybrid") == 1                                     # OIDC not configured
    monkeypatch.setenv("WEB_OIDC_ISSUER", "https://idp.example")
    monkeypatch.setenv("WEB_OIDC_CLIENT_ID", "web-client")
    monkeypatch.setenv("WEB_OIDC_REDIRECT_URI", "https://web.example/api/auth/oidc/callback")
    assert run("set-mode", "sso_only") == 1                                   # nobody linked: lock-out refused
    assert run("link-oidc", "--username", "o1", "--subject", "sub-1") == 0
    row = db(env).execute("SELECT * FROM oidc_identities").fetchone()
    assert row["issuer"] == "https://idp.example" and row["verified_at"] is None
    run("add-user", "--username", "v1", "--role", "viewer", "--no-password")
    assert run("link-oidc", "--username", "v1", "--subject", "sub-1") == 1    # taken
    assert run("set-mode", "sso_only") == 0
    assert "set-mode local" in capsys.readouterr().err
    assert run("unlink-oidc", "--username", "o1") == 1                        # last SSO owner in sso_only
    assert run("set-mode", "local") == 0
    assert run("unlink-oidc", "--username", "o1") == 0
    assert db(env).execute("SELECT COUNT(*) FROM oidc_identities").fetchone()[0] == 0
    monkeypatch.delenv("WEB_OIDC_ISSUER")
    monkeypatch.delenv("WEB_OIDC_CLIENT_ID")
    monkeypatch.delenv("WEB_OIDC_REDIRECT_URI")
    assert run("link-oidc", "--username", "o1", "--subject", "s") == 1        # no issuer
    assert run("link-oidc", "--username", "o1", "--subject", "s", "--issuer", "https://other.example") == 0


def test_cli_does_not_touch_oidc_fingerprint(env, tmp_path, monkeypatch):
    """Running the CLI with a different env must not revoke the app's OIDC sessions."""
    run("create-owner", "--username", "o1", "--password-file", pwfile(tmp_path))
    con = db(env)
    con.execute("INSERT INTO settings(key, value) VALUES ('oidc_fingerprint', 'abc')")
    run("status")
    assert con.execute("SELECT value FROM settings WHERE key = 'oidc_fingerprint'").fetchone()[0] == "abc"


def test_bad_store_path_exit_code(monkeypatch, tmp_path):
    f = tmp_path / "file"
    f.write_text("x")
    monkeypatch.setenv("WEB_AUTH_DB_PATH", str(f / "auth.sqlite3"))
    assert run("status") == 2
