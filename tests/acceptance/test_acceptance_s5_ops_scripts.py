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
