"""Disposable PostgreSQL 16 helpers for Server MVP acceptance (#72, S4).

Synthetic, throw-away databases only. Every *destructive* action (create,
drop, restore, migrate, seed) refuses any database whose name does not start
with ``rl_acc_`` so that a mistyped URL cannot touch a production or PoC
database. Read-only actions (``check``, ``fingerprint``, ``digest``,
``backup``) accept any database so the same tool can be used in a runbook
against a disposable Compose stack.

Never prints passwords: URLs are redacted before they reach stdout/stderr.

Usage (``ACCEPTANCE_PG_ADMIN_URL`` points at a maintenance DB with CREATEDB)::

    python scripts/acceptance/disposable_pg.py create rl_acc_demo
    python scripts/acceptance/disposable_pg.py migrate rl_acc_demo [--revision head]
    python scripts/acceptance/disposable_pg.py digest  --url "$URL" > before.json
    python scripts/acceptance/disposable_pg.py backup  --url "$URL" out.dump
    python scripts/acceptance/disposable_pg.py restore rl_acc_copy out.dump
    python scripts/acceptance/disposable_pg.py compare before.json after.json
    python scripts/acceptance/disposable_pg.py drop    rl_acc_demo
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

try:  # psycopg is only needed for DB actions; ``compare`` runs on a bare runner.
    import psycopg
    from psycopg import sql
except ImportError:  # pragma: no cover
    psycopg = sql = None

REPO = Path(__file__).resolve().parents[2]
PREFIX = "rl_acc_"
SAFE_NAME = re.compile(r"^rl_acc_[a-z0-9_]{1,50}$")
VERSION_TABLE = "v1_alembic_version"


class UnsafeTarget(RuntimeError):
    """Raised when a destructive action targets a non-disposable database."""


def redact(url: str) -> str:
    parts = urlsplit(url)
    if parts.password is None:
        return url
    netloc = parts.netloc.replace(":" + parts.password + "@", ":***@", 1)
    return urlunsplit(parts._replace(netloc=netloc))


def admin_url() -> str:
    url = os.environ.get("ACCEPTANCE_PG_ADMIN_URL")
    if not url:
        raise SystemExit("ACCEPTANCE_PG_ADMIN_URL is not set (maintenance DB with CREATEDB)")
    return url


def db_name(url: str) -> str:
    return urlsplit(url).path.lstrip("/")


def db_url(admin: str, name: str) -> str:
    return urlunsplit(urlsplit(admin)._replace(path="/" + name))


def require_disposable(name_or_url: str) -> str:
    name = db_name(name_or_url) if "://" in name_or_url else name_or_url
    if not SAFE_NAME.match(name):
        raise UnsafeTarget(
            f"Refusing destructive action on {name!r}: disposable names must match {SAFE_NAME.pattern}"
        )
    return name


def create(admin: str, name: str) -> str:
    require_disposable(name)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return db_url(admin, name)


def drop(admin: str, name: str) -> None:
    require_disposable(name)
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


def _env(url: str) -> dict:
    env = dict(os.environ, DATABASE_URL=url)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def migrate(url: str, revision: str = "head") -> subprocess.CompletedProcess:
    """Run Alembic upgrade in a child process (env.py reads DATABASE_URL)."""
    require_disposable(url)
    code = ("import sys\nfrom alembic import command\nfrom product_v1.migrate import config\n"
            "command.upgrade(config(), sys.argv[1])\n")
    return subprocess.run([sys.executable, "-c", code, revision], cwd=REPO, env=_env(url),
                          capture_output=True, text=True, timeout=300)


def migrate_check(url: str) -> subprocess.CompletedProcess:
    """The product's own read-only ``migrate check`` (exit 0 only when at head)."""
    return subprocess.run([sys.executable, "-m", "product_v1.migrate", "check"], cwd=REPO,
                          env=_env(url), capture_output=True, text=True, timeout=120)


def chain() -> list[str]:
    """Revision IDs from base to head (linear chain is required by the shared contract)."""
    sys.path.insert(0, str(REPO))
    from alembic.script import ScriptDirectory
    from product_v1.migrate import config

    script = ScriptDirectory.from_config(config())
    heads = script.get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"Expected one migration head, found {sorted(heads)}")
    return [rev.revision for rev in reversed(list(script.walk_revisions("base", heads[0])))]


def head() -> str:
    return chain()[-1]


def current_version(url: str) -> str | None:
    with psycopg.connect(url) as conn:
        exists = conn.execute("SELECT to_regclass(%s)", (VERSION_TABLE,)).fetchone()[0]
        if exists is None:
            return None
        row = conn.execute(f"SELECT version_num FROM {VERSION_TABLE}").fetchone()
    return row[0] if row else None


def tables(url: str, prefix: str | None = "v1_") -> list[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute("""SELECT tablename FROM pg_tables WHERE schemaname='public'
                               ORDER BY tablename""").fetchall()
    names = [r[0] for r in rows]
    if prefix is None:
        return names
    return [n for n in names if n.startswith(prefix)]


def schema_fingerprint(url: str) -> dict:
    """Columns, constraints and indexes of v1_ tables plus the recorded version."""
    with psycopg.connect(url) as conn:
        cols = conn.execute("""SELECT table_name, column_name, data_type, is_nullable,
                COALESCE(column_default,'') FROM information_schema.columns
                WHERE table_schema='public' AND table_name LIKE 'v1\\_%%'
                ORDER BY table_name, column_name""").fetchall()
        cons = conn.execute("""SELECT c.conrelid::regclass::text, c.conname,
                pg_get_constraintdef(c.oid) FROM pg_constraint c
                JOIN pg_class t ON t.oid=c.conrelid JOIN pg_namespace n ON n.oid=t.relnamespace
                WHERE n.nspname='public' AND t.relname LIKE 'v1\\_%%'
                ORDER BY 1, 2""").fetchall()
        idx = conn.execute("""SELECT tablename, indexname, indexdef FROM pg_indexes
                WHERE schemaname='public' AND tablename LIKE 'v1\\_%%'
                ORDER BY 1, 2""").fetchall()
    return {"version": current_version(url),
            "columns": [list(r) for r in cols],
            "constraints": [list(r) for r in cons],
            "indexes": [list(r) for r in idx]}


def columns(url: str, table: str) -> list[str]:
    with psycopg.connect(url) as conn:
        rows = conn.execute("""SELECT column_name FROM information_schema.columns
                WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position""",
                (table,)).fetchall()
    return [r[0] for r in rows]


def data_digest(url: str, only_columns: dict[str, list[str]] | None = None,
                prefix: str | None = "v1_") -> dict:
    """Order-independent per-table row count + md5 of every row as jsonb text.

    ``only_columns`` restricts a table's digest to the given columns so data
    written before a migration can be compared after new columns were added.
    The Alembic version table is excluded (it is checked separately).
    """
    out = {}
    with psycopg.connect(url) as conn:
        for table in tables(url, prefix):
            if table == VERSION_TABLE:
                continue
            ident = sql.Identifier(table)
            keep = (only_columns or {}).get(table)
            if keep is None:
                row_expr = sql.SQL("to_jsonb(t)::text")
                params: tuple = ()
            else:
                row_expr = sql.SQL("""(SELECT COALESCE(jsonb_object_agg(k, v), '{}'::jsonb)
                    FROM jsonb_each(to_jsonb(t)) AS e(k, v) WHERE k = ANY(%s))::text""")
                params = (keep,)
            query = sql.SQL("""SELECT count(*), COALESCE(md5(string_agg(r, E'\\n' ORDER BY r)), '')
                FROM (SELECT {} AS r FROM {} AS t) AS s""").format(row_expr, ident)
            n, md5 = conn.execute(query, params).fetchone()
            out[table] = {"rows": n, "md5": md5}
    return out


def backup(url: str, path: str | Path) -> subprocess.CompletedProcess:
    """Custom-format logical backup (pg_dump -Fc). Read-only on the source."""
    return subprocess.run(["pg_dump", "--format=custom", "--no-owner", "--no-privileges",
                           "--file", str(path), "--dbname", url],
                          capture_output=True, text=True, timeout=600)


def restore(url: str, path: str | Path) -> subprocess.CompletedProcess:
    """Restore into an EMPTY disposable database, all-or-nothing."""
    require_disposable(url)
    return subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error",
                           "--single-transaction", "--dbname", url, str(path)],
                          capture_output=True, text=True, timeout=600)


def compare(a: dict, b: dict) -> list[str]:
    problems = []
    for table in sorted(set(a) | set(b)):
        if a.get(table) != b.get(table):
            problems.append(f"{table}: {a.get(table)} != {b.get(table)}")
    return problems


def _print(obj) -> None:
    json.dump(obj, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")


def _proc(result: subprocess.CompletedProcess) -> int:
    for stream, text in ((sys.stdout, result.stdout), (sys.stderr, result.stderr)):
        if text:
            stream.write(text)
    return result.returncode


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="action", required=True)
    for name in ("create", "drop"):
        sub.add_parser(name).add_argument("name")
    m = sub.add_parser("migrate")
    m.add_argument("name")
    m.add_argument("--revision", default="head")
    for name in ("check", "fingerprint", "digest", "version"):
        sub.add_parser(name).add_argument("--url", default=os.environ.get("DATABASE_URL"))
    b = sub.add_parser("backup")
    b.add_argument("--url", default=os.environ.get("DATABASE_URL"))
    b.add_argument("path")
    r = sub.add_parser("restore")
    r.add_argument("name")
    r.add_argument("path")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    sub.add_parser("chain")
    args = p.parse_args(argv)

    try:
        if args.action == "create":
            print(redact(create(admin_url(), args.name)))
        elif args.action == "drop":
            drop(admin_url(), args.name)
        elif args.action == "migrate":
            return _proc(migrate(db_url(admin_url(), args.name), args.revision))
        elif args.action == "chain":
            _print(chain())
        elif args.action == "restore":
            return _proc(restore(db_url(admin_url(), args.name), args.path))
        elif args.action == "compare":
            problems = compare(json.loads(Path(args.a).read_text()),
                               json.loads(Path(args.b).read_text()))
            for line in problems:
                print("DIFF", line)
            print("compare:", "FAIL" if problems else "PASS")
            return 1 if problems else 0
        else:
            if not args.url:
                raise SystemExit("--url or DATABASE_URL is required")
            if args.action == "check":
                return _proc(migrate_check(args.url))
            if args.action == "fingerprint":
                _print(schema_fingerprint(args.url))
            elif args.action == "digest":
                _print(data_digest(args.url))
            elif args.action == "version":
                print(current_version(args.url))
            elif args.action == "backup":
                return _proc(backup(args.url, args.path))
    except UnsafeTarget as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
