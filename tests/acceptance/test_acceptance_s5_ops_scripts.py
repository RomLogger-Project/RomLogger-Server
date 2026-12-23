"""S5-B ops scripts: encrypted-by-default backup and backup freshness (no real DB).

A fake ``docker`` stands in for ``docker compose exec db pg_dump|pg_restore``; ``age``
is the real binary (CI installs it), with a throwaway key generated per test.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKUP = REPO / "scripts" / "ops" / "romlogger_backup.sh"
HEALTH = REPO / "scripts" / "ops" / "romlogger_healthcheck.sh"
FAKE_DUMP = b"PGDMP synthetic-ops-test"

FAKE_DOCKER = """#!/usr/bin/env bash
case "$*" in
  *pg_dump*) printf 'PGDMP synthetic-ops-test';;
  *pg_restore*) cat >/dev/null;;
  *pg_isready*) exit 0;;
  *"ps --format"*) echo running;;
esac
"""


@pytest.fixture
def env(tmp_path):
    if not shutil.which("age") or not shutil.which("age-keygen"):
        pytest.fail("age/age-keygen are required for the S5 backup tests (apt-get install age)")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    docker = bindir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    key = tmp_path / "key.txt"
    subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
    recipient = subprocess.run(["age-keygen", "-y", str(key)], check=True, capture_output=True,
                               text=True).stdout.strip()
    backups = tmp_path / "backups"
    backups.mkdir()
    base = {k: v for k, v in os.environ.items()
            if k not in ("AGE_RECIPIENT", "ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST")}
    base.update(PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", ROMLOGGER_DIR=str(tmp_path),
                BACKUP_DIR=str(backups), API_URL="file:///etc/hostname",
                MCP_URL="file:///etc/hostname", DISK_MAX_PCT="101")
    return {"env": base, "dir": backups, "key": key, "recipient": recipient}


def run(script: Path, env: dict, **extra) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(script)], env={**env, **extra}, capture_output=True,
                          text=True, timeout=60)


def names(d: Path) -> set[str]:
    return {p.name for p in d.iterdir()}


def old_file(d: Path, name: str, days: int) -> Path:
    p = d / name
    p.write_bytes(b"old")
    t = time.time() - days * 86400
    os.utime(p, (t, t))
    return p


def test_missing_recipient_fails_and_keeps_existing_backups(env):
    keep = {old_file(env["dir"], f"romlogger_2026120{i}T000000Z.dump.age", i).name for i in range(1, 4)}
    result = run(BACKUP, env["env"], KEEP="1")
    assert result.returncode == 2 and "AGE_RECIPIENT" in result.stderr
    assert names(env["dir"]) == keep, "no new file and nothing pruned on refusal"


def test_encrypted_backup_roundtrip_and_prune_only_encrypted(env):
    plain = old_file(env["dir"], "romlogger_20261101T000000Z.dump", 30).name
    for i in range(1, 4):
        old_file(env["dir"], f"romlogger_2026120{i}T000000Z.dump.age", i)
    result = run(BACKUP, env["env"], AGE_RECIPIENT=env["recipient"], KEEP="2")
    assert result.returncode == 0, result.stderr
    after = names(env["dir"])
    encrypted = sorted(n for n in after if n.endswith(".dump.age"))
    assert len(encrypted) == 2 and "romlogger_20261201T000000Z.dump.age" in encrypted
    assert plain in after, "encrypted runs never prune plaintext files"
    assert not [n for n in after if "partial" in n]
    newest = max((env["dir"] / n for n in encrypted), key=lambda p: p.stat().st_mtime)
    clear = subprocess.run(["age", "-d", "-i", str(env["key"]), str(newest)], check=True,
                           capture_output=True).stdout
    assert clear == FAKE_DUMP
    assert FAKE_DUMP not in newest.read_bytes(), "stored generation must be ciphertext"


def test_encryption_failure_leaves_no_partial_and_prunes_nothing(env):
    keep = {old_file(env["dir"], f"romlogger_2026120{i}T000000Z.dump.age", i).name for i in range(1, 4)}
    result = run(BACKUP, env["env"], AGE_RECIPIENT="age1notavalidrecipient", KEEP="1")
    assert result.returncode != 0
    assert names(env["dir"]) == keep


MB = 1024 ** 2


def generation(env, day: int, mb: int) -> str:
    """An encrypted generation of ``mb`` MiB (sparse), ``day`` days old."""
    p = old_file(env["dir"], f"romlogger_2026111{day}T000000Z.dump.age", day)
    os.truncate(p, mb * MB)
    os.utime(p, (time.time() - day * 86400,) * 2)
    return p.name


def fake_free(env, mb: int):
    df = Path(env["env"]["PATH"].split(os.pathsep)[0]) / "df"
    df.write_text(f"#!/bin/sh\necho Filesystem 1-blocks Used Available Capacity Mounted\necho x 1 1 {mb * MB} 1% /\n")
    df.chmod(0o755)


@pytest.mark.parametrize("free_mb,made", [(1024 + 199, False), (1024 + 201, True)])
def test_no_backup_when_it_would_leave_too_little_space_for_recording(env, free_mb, made):
    """Room for the clear and the encrypted copy (twice the newest generation) plus MIN_FREE_GB."""
    kept = generation(env, 1, 100)
    fake_free(env, free_mb)
    r = run(BACKUP, env["env"], AGE_RECIPIENT=env["recipient"], MIN_FREE_GB="1")
    assert (r.returncode == 0) is made, r.stderr
    assert kept in names(env["dir"]) and len(names(env["dir"])) == 1 + made
    assert made or "ALERT: backup skipped" in r.stderr


def test_total_size_limit_prunes_the_oldest_but_keeps_two(env):
    for day in (1, 2, 3, 4):
        generation(env, day, 400)
    r = run(BACKUP, env["env"], AGE_RECIPIENT=env["recipient"], KEEP="7", MAX_TOTAL_GB="1", MIN_FREE_GB="0")
    assert r.returncode == 0, r.stderr
    left = names(env["dir"])
    assert len(left) == 3 and {"romlogger_20261111T000000Z.dump.age", "romlogger_20261112T000000Z.dump.age"} < left


def test_no_backup_when_two_generations_exceed_the_total_limit(env):
    kept = {generation(env, 1, 600), generation(env, 2, 500)}
    r = run(BACKUP, env["env"], AGE_RECIPIENT=env["recipient"], MAX_TOTAL_GB="1", MIN_FREE_GB="0")
    assert r.returncode == 3 and "ALERT: backup skipped" in r.stderr
    assert names(env["dir"]) == kept


@pytest.mark.parametrize("name", ["MIN_FREE_GB", "MAX_TOTAL_GB"])
def test_invalid_limits_are_refused(env, name):
    r = run(BACKUP, env["env"], AGE_RECIPIENT=env["recipient"], **{name: "ten"})
    assert r.returncode == 2 and name in r.stderr and not names(env["dir"])


def test_plaintext_only_with_explicit_synthetic_flag(env):
    result = run(BACKUP, env["env"], ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST="1")
    assert result.returncode == 0 and "WARNING" in result.stderr
    (made,) = names(env["dir"])
    assert made.endswith(".dump") and (env["dir"] / made).read_bytes() == FAKE_DUMP


def test_freshness_counts_only_completed_encrypted_generations(env):
    (env["dir"] / "romlogger_20261220T000000Z.dump").write_bytes(b"x")          # fresh plaintext
    (env["dir"] / "romlogger_20261220T010000Z.dump.age.partial").write_bytes(b"x")
    stale = run(HEALTH, env["env"])
    assert stale.returncode == 1 and "no completed romlogger_*.dump.age" in stale.stdout
    synthetic = run(HEALTH, env["env"], ROMLOGGER_BACKUP_PLAINTEXT_FOR_SYNTHETIC_TEST="1")
    assert synthetic.returncode == 0, synthetic.stdout
    (env["dir"] / "romlogger_20261220T020000Z.dump.age").write_bytes(b"x")
    ok = run(HEALTH, env["env"])
    assert ok.returncode == 0 and ok.stdout.strip().endswith("ok"), ok.stdout


# --- check_ingress_log.sh (gate #16): unverified must never be reported as ok -----------

INGRESS = REPO / "scripts" / "ops" / "check_ingress_log.sh"

# Fake curl: prints an HTTP status for -w, exits FAKE_CURL_RC. With FAKE_INGRESS_LEAK=1 it
# appends the request URL (query included) to FAKE_INGRESS_LOG, like a request-line log.
FAKE_CURL = """#!/usr/bin/env bash
url="${@: -1}"
if [ "${FAKE_INGRESS_LEAK:-0}" = "1" ]; then echo "GET $url" >> "$FAKE_INGRESS_LOG"; fi
rc="${FAKE_CURL_RC:-0}"
[ "$rc" -eq 0 ] || { [ "$rc" -eq 7 ] && printf '000'; exit "$rc"; }
case "$url" in */healthz) printf '%s' "${FAKE_HEALTH_CODE:-200}";; *) printf '401';; esac
"""

# Fake docker for `compose logs product-mcp`: prints FAKE_DOCKER_OUT, exits FAKE_DOCKER_RC.
FAKE_DOCKER_LOGS = """#!/usr/bin/env bash
printf '%s' "${FAKE_DOCKER_OUT:-}"
exit "${FAKE_DOCKER_RC:-0}"
"""


@pytest.fixture
def ingress(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("curl", FAKE_CURL), ("docker", FAKE_DOCKER_LOGS)):
        p = bindir / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "access.log"
    log.write_text("")
    base = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
    base.update(PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}", ROMLOGGER_DIR=str(tmp_path),
                MCP_PUBLIC_URL="https://mcp.ci.invalid", LOG_FILES=str(log),
                FAKE_INGRESS_LOG=str(log), CHECK_INGRESS_SETTLE_SECONDS="0")
    return {"env": base, "log": log}


def test_ingress_ok_only_when_reached_and_all_logs_read(ingress):
    r = run(INGRESS, ingress["env"])
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("ok:")


def test_ingress_marker_in_access_log_fails(ingress):
    r = run(INGRESS, ingress["env"], FAKE_INGRESS_LEAK="1")
    assert r.returncode == 1, r.stderr
    assert "FOUND in" in r.stdout


def test_ingress_unreachable_is_not_verified(ingress):
    r = run(INGRESS, ingress["env"], FAKE_CURL_RC="7")
    assert r.returncode == 2 and "NOT VERIFIED" in r.stderr and "ok" not in r.stdout


def test_ingress_tls_failure_is_not_verified(ingress):
    r = run(INGRESS, ingress["env"], FAKE_CURL_RC="60")
    assert r.returncode == 2 and "NOT VERIFIED" in r.stderr


def test_ingress_health_not_confirmed_is_not_verified(ingress):
    r = run(INGRESS, ingress["env"], FAKE_HEALTH_CODE="502")
    assert r.returncode == 2 and "healthz" in r.stderr


def test_ingress_docker_log_fetch_failure_is_not_verified(ingress):
    r = run(INGRESS, ingress["env"], FAKE_DOCKER_RC="1")
    assert r.returncode == 2 and "product-mcp" in r.stderr and "ok" not in r.stdout


def test_ingress_unreadable_log_file_is_not_verified(ingress, tmp_path):
    r = run(INGRESS, ingress["env"], LOG_FILES=str(tmp_path / "missing.log"))
    assert r.returncode == 2 and "cannot read" in r.stderr


def test_ingress_requires_https_and_product_mcp_logs(ingress):
    assert run(INGRESS, ingress["env"], MCP_PUBLIC_URL="http://mcp.ci.invalid").returncode == 2
    env = {k: v for k, v in ingress["env"].items() if k != "ROMLOGGER_DIR"}
    assert run(INGRESS, env).returncode != 0
