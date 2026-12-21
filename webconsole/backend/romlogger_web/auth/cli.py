"""Server-side administration of the Web auth store.

    python -m romlogger_web.auth.cli <command> [...]

Runs on the server (e.g. ``docker compose exec web python -m romlogger_web.auth.cli``)
with the same ``WEB_AUTH_DB_PATH`` / ``WEB_OIDC_*`` environment as the app. This is the
only way to create the first owner and the explicit recovery path when SSO breaks
(``set-mode local``). Passwords are read with a hidden prompt (twice) or from a file
that is not group/world readable. Passwords, hashes and tokens are never printed.
"""
from __future__ import annotations

import argparse
import getpass
import os
import stat
import sys

from ..config import Settings, auth_env
from . import passwords
from .service import AuthError, AuthService, replace_identity
from .store import AuthStoreError


class CliError(Exception):
    pass


def _read_password(path: str | None) -> str:
    if path:
        try:
            st = os.stat(path)
        except OSError:
            raise CliError("password file not found") from None
        if stat.S_IMODE(st.st_mode) & 0o077:
            raise CliError("password file must not be readable by group/others (chmod 600)")
        with open(path, encoding="utf-8") as f:
            pw = f.read()
        if pw.endswith("\r\n"):
            pw = pw[:-2]
        elif pw.endswith("\n"):
            pw = pw[:-1]
    else:
        if not sys.stdin.isatty():
            raise CliError("no terminal: use --password-file")
        pw = getpass.getpass("New password: ")
        if getpass.getpass("Repeat password: ") != pw:
            raise CliError("passwords do not match")
    err = passwords.policy_error(pw)
    if err:
        raise CliError(f"password policy: {passwords.MIN_LEN}-{passwords.MAX_LEN} characters")
    return pw


def _user(svc: AuthService, username: str):
    norm = passwords.normalize_username(username)
    row = svc.store.user_by_name(norm)
    if row is None:
        raise CliError("user not found")
    return row


def _new_user(svc: AuthService, username: str, role: str, pw: str | None) -> str:
    norm = passwords.normalize_username(username)
    if not passwords.valid_username(norm):
        raise CliError("username: 1-64 of a-z 0-9 . _ @ - (starting with a letter or digit)")
    try:
        uid = svc.store.create_user(norm, norm, role, passwords.hash_password(pw) if pw else None)
    except AuthStoreError as exc:
        raise CliError(str(exc)) from None
    svc.store.audit("cli_create_user", "ok", uid, detail=role)
    return uid


def cmd_create_owner(svc, a):
    _new_user(svc, a.username, "owner", _read_password(a.password_file))
    print("owner created")


def cmd_add_user(svc, a):
    pw = None if a.no_password else _read_password(a.password_file)
    _new_user(svc, a.username, a.role, pw)
    print(f"{a.role} created" + (" (no password; SSO link required to log in)" if pw is None else ""))


def cmd_set_password(svc, a):
    row = _user(svc, a.username)
    h = passwords.hash_password(_read_password(a.password_file))
    with svc.store.tx() as c:
        c.execute("UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?", (h, svc.store.now(), row["id"]))
        n = c.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],)).rowcount
        svc.limiter.clear_user(c, row["username_norm"])
        svc.store.audit("cli_set_password", "ok", row["id"], conn=c)
    print(f"password set; {n} session(s) revoked; lockout cleared")


def cmd_unlock(svc, a):
    with svc.store.tx() as c:
        if a.all:
            svc.limiter.clear_all(c)
            svc.store.audit("cli_unlock", "ok", detail="all", conn=c)
        else:
            norm = passwords.normalize_username(a.username)
            svc.limiter.clear_user(c, norm)
            svc.store.audit("cli_unlock", "ok", detail="user", conn=c)
    print("unlocked")


def cmd_set_mode(svc, a):
    old = svc.mode
    try:
        n = svc.set_mode(a.mode, None, via_cli=True)
    except AuthError as e:
        raise CliError(f"{e.code}: refused") from None
    print(f"auth mode {old} -> {a.mode}; {n} session(s) revoked")
    if a.mode != "local":
        print("WARNING: SSO logins depend on the IdP. Recovery: set-mode local", file=sys.stderr)
        verified = svc.store.one("SELECT COUNT(*) AS n FROM oidc_identities i JOIN users u ON u.id = i.user_id "
                                 "WHERE i.issuer = ? AND i.verified_at IS NOT NULL AND u.role = 'owner' "
                                 "AND u.disabled = 0", (svc.s.oidc_issuer,))["n"]
        if a.mode == "sso_only" and not verified:
            print("WARNING: no owner has completed an SSO login with this issuer yet", file=sys.stderr)


def cmd_link_oidc(svc, a):
    row = _user(svc, a.username)
    issuer = (a.issuer or svc.s.oidc_issuer).strip()
    if not issuer:
        raise CliError("--issuer is required when WEB_OIDC_ISSUER is not set")
    if not 1 <= len(a.subject) <= 255:
        raise CliError("subject must be 1-255 characters")
    with svc.store.tx() as c:
        other = c.execute("SELECT user_id FROM oidc_identities WHERE issuer = ? AND subject = ?",
                          (issuer, a.subject)).fetchone()
        if other is not None and other["user_id"] != row["id"]:
            raise CliError("this identity is linked to another user")
        revoked = replace_identity(c, issuer, row["id"], a.subject, svc.store.now(), None)
        svc.store.audit("cli_link", "ok", row["id"],
                        detail=f"relinked;oidc_sessions_revoked={revoked}" if revoked else None, conn=c)
    print("linked (not verified until the first SSO login)")
    if revoked:
        print(f"previous SSO identity replaced; {revoked} SSO session(s) of the user revoked")


def cmd_unlink_oidc(svc, a):
    row = _user(svc, a.username)
    try:
        svc.unlink(row["id"], None, via_cli=True)
    except AuthError as e:
        raise CliError(f"{e.code}: refused") from None
    print("unlinked; SSO sessions of the user revoked")


def _set_disabled(svc, a, disabled: int):
    row = _user(svc, a.username)
    with svc.store.tx() as c:
        c.execute("UPDATE users SET disabled = ?, updated_at = ? WHERE id = ?", (disabled, svc.store.now(), row["id"]))
        n = c.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],)).rowcount if disabled else 0
        svc.store.audit("cli_disable_user" if disabled else "cli_enable_user", "ok", row["id"], conn=c)
    print(("disabled; %d session(s) revoked" % n) if disabled else "enabled")


def cmd_revoke_sessions(svc, a):
    with svc.store.tx() as c:
        if a.all:
            n = c.execute("DELETE FROM sessions").rowcount
            svc.store.audit("cli_revoke_sessions", "ok", detail=f"all={n}", conn=c)
        else:
            row = _user(svc, a.username)
            n = c.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],)).rowcount
            svc.store.audit("cli_revoke_sessions", "ok", row["id"], detail=f"n={n}", conn=c)
    print(f"{n} session(s) revoked")


def cmd_status(svc, a):
    s = svc.s
    now = svc.store.now()
    print(f"auth store: {svc.store.path}")
    print(f"mode: {svc.mode}")
    print(f"oidc: {'configured' if s.oidc_configured else 'not configured'}"
          + (f" (issuer {s.oidc_issuer}, client secret {'set' if s.oidc_client_secret else 'none'})"
             if s.oidc_configured else ""))
    linked = {r["user_id"]: r for r in svc.store.all("SELECT * FROM oidc_identities WHERE issuer = ?",
                                                      (s.oidc_issuer,))} if s.oidc_configured else {}
    for u in svc.store.users():
        ident = linked.get(u["id"])
        print(f"  user {u['username']}: role={u['role']} password={'yes' if u['password_hash'] else 'no'} "
              f"sso={'verified' if ident and ident['verified_at'] else ('linked' if ident else 'no')}"
              f"{' DISABLED' if u['disabled'] else ''}")
    n = svc.store.one("SELECT COUNT(*) AS n FROM sessions WHERE expires_at > ?", (now,))["n"]
    locks = svc.store.one("SELECT COUNT(*) AS n FROM login_lockouts WHERE locked_until > ?", (now,))["n"]
    print(f"active sessions: {n}; active lockouts: {locks}")


def cmd_backup(svc, a):
    try:
        svc.store.backup_to(a.out)
    except FileExistsError:
        raise CliError("output file exists") from None
    svc.store.audit("cli_backup", "ok")
    print("backup written (mode 0600)")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m romlogger_web.auth.cli",
                                description="RomLogger Web Console auth store administration")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(fn=fn)
        return sp

    sp = add("create-owner", cmd_create_owner, "create an owner (local password)")
    sp.add_argument("--username", required=True)
    sp.add_argument("--password-file")
    sp = add("add-user", cmd_add_user, "add a user")
    sp.add_argument("--username", required=True)
    sp.add_argument("--role", required=True, choices=("owner", "viewer"))
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--no-password", action="store_true")
    g.add_argument("--password-file")
    sp = add("set-password", cmd_set_password, "set a password (revokes sessions, clears lockout)")
    sp.add_argument("--username", required=True)
    sp.add_argument("--password-file")
    sp = add("unlock", cmd_unlock, "clear login lockouts")
    g = sp.add_mutually_exclusive_group(required=True)
    g.add_argument("--username")
    g.add_argument("--all", action="store_true")
    sp = add("set-mode", cmd_set_mode, "set the auth mode (recovery: set-mode local)")
    sp.add_argument("mode", choices=("local", "hybrid", "sso_only"))
    sp = add("link-oidc", cmd_link_oidc, "link an OIDC (issuer, subject) to a user")
    sp.add_argument("--username", required=True)
    sp.add_argument("--subject", required=True)
    sp.add_argument("--issuer")
    sp = add("unlink-oidc", cmd_unlink_oidc, "remove a user's OIDC links")
    sp.add_argument("--username", required=True)
    for name, flag in (("disable-user", 1), ("enable-user", 0)):
        sp = add(name, (lambda f: (lambda svc, a: _set_disabled(svc, a, f)))(flag), name.replace("-", " "))
        sp.add_argument("--username", required=True)
    sp = add("revoke-sessions", cmd_revoke_sessions, "revoke sessions")
    g = sp.add_mutually_exclusive_group(required=True)
    g.add_argument("--username")
    g.add_argument("--all", action="store_true")
    add("status", cmd_status, "show mode, users and counts (no secrets)")
    sp = add("backup", cmd_backup, "online backup to a new 0600 file")
    sp.add_argument("--out", required=True)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        svc = AuthService(Settings(database_url=None, **auth_env()), apply_fingerprint=False)
    except (ValueError, OSError, AuthStoreError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        args.fn(svc, args)
        return 0
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        svc.store.close()


if __name__ == "__main__":
    sys.exit(main())
