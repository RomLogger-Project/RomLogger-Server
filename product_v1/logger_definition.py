"""RomRaider logger definitions: registered by the owner, fetched by the vehicle's devices.

Contract: docs/interfaces/logger_definition_delivery_v1.md. The original bytes are stored and
returned unchanged; validation only refuses files that no device could use. The file is a
third party's work: it is never logged, printed, exposed to MCP or readable through the
management API.

CLI (owner ``DATABASE_URL``; for tests and maintenance, not audited)::

    python -m product_v1.logger_definition register --vehicle-id ID --file PATH [--label NAME]
    python -m product_v1.logger_definition show     --vehicle-id ID
    python -m product_v1.logger_definition remove   --vehicle-id ID --confirm-sha256 HASH
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata
from uuid import UUID
from xml.parsers import expat

from . import store

MAX_BYTES = 8 * 1024 * 1024            # same limit as the Android importer
MAX_LABEL = 128
MAX_VERSION = 64
# Same byte-level scan as the Android importer, which refuses these files anywhere.
ENTITY = re.compile(rb"<!\s*ENTITY", re.IGNORECASE)
ENCODINGS = {"UTF-8", "UTF8", "US-ASCII", "ASCII"}
_META = "definition_id,sha256,size_bytes,file_label,definition_version,registered_at"


class DefinitionError(ValueError):
    """Refused operation. ``message`` never contains file content."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


# ---------------------------------------------------------------- validation

def check_label(value) -> str:
    label = value.strip() if isinstance(value, str) else ""
    if (not 1 <= len(label) <= MAX_LABEL
            or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Cs") for c in label)):
        raise DefinitionError("definition_label", f"ファイル名は制御文字を除く1〜{MAX_LABEL}文字にしてください")
    return label


def inspect(content: bytes) -> str | None:
    """Refuse what no device can use; return the root's ``version`` (display only)."""
    if not 1 <= len(content) <= MAX_BYTES:
        raise DefinitionError("definition_size", "ファイルは1バイト以上、8 MiB以下にしてください")
    encoding_error = DefinitionError("definition_encoding", "UTF-8のXMLだけを登録できます")
    if b"\0" in content:
        raise encoding_error
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        raise encoding_error from None
    if ENTITY.search(content):
        raise DefinitionError("definition_entity", "ENTITY宣言を含むXMLは登録できません")

    root: list[tuple[str, str | None]] = []

    def declaration(_version, encoding, _standalone):
        declared = (encoding or "UTF-8").upper()
        if declared not in ENCODINGS or ("ASCII" in declared and not content.isascii()):
            raise encoding_error

    def start(name, attributes):
        if not root:
            root.append((name, attributes.get("version")))
            parser.StartElementHandler = None

    # expat neither reads external DTDs nor external entities unless a handler asks for it.
    # The bytes are UTF-8 (checked above); expat itself does not know the alias "UTF8".
    parser = expat.ParserCreate("UTF-8")
    parser.XmlDeclHandler = declaration
    parser.StartElementHandler = start
    try:
        parser.Parse(content, True)
    except expat.ExpatError as exc:
        raise DefinitionError("definition_malformed",
                              f"XMLの構文が不正です（{exc.lineno}行目）") from None
    name, version = root[0]
    if name != "logger":
        raise DefinitionError("definition_root",
                              "RomRaiderのロガー定義（<logger>）ではありません")
    version = (version or "").strip()
    printable = version and len(version) <= MAX_VERSION and version.isprintable()
    return version if printable else None


# ---------------------------------------------------------------- owner operations

def _public(row) -> dict:
    return {"sha256": row["sha256"], "size_bytes": row["size_bytes"],
            "file_label": row["file_label"], "registered_at": row["registered_at"].isoformat()}


def _owner_view(row) -> dict:
    return {"definition_id": str(row["definition_id"]), **_public(row),
            "definition_version": row["definition_version"]}


def _lock_vehicle(db, vehicle_id: UUID) -> None:
    if not db.execute("SELECT vehicle_id FROM v1_vehicles WHERE vehicle_id=%s FOR UPDATE",
                      (vehicle_id,)).fetchone():
        raise DefinitionError("not_found", "車両が見つかりません")


def _current(db, vehicle_id: UUID):
    return db.execute(f"""SELECT {_META} FROM v1_logger_definitions
                          WHERE vehicle_id=%s AND ended_at IS NULL""", (vehicle_id,)).fetchone()


def _end(db, definition_id: UUID) -> None:
    db.execute("""UPDATE v1_logger_definitions SET ended_at=now(), content=NULL
                  WHERE definition_id=%s""", (definition_id,))


def register(vehicle_id: UUID, file_label: str, content: bytes) -> dict:
    """Make ``content`` the vehicle's definition. The same content again changes nothing."""
    label, version = check_label(file_label), inspect(content)
    sha256 = hashlib.sha256(content).hexdigest()
    with store.connect() as db:
        _lock_vehicle(db, vehicle_id)
        current = _current(db, vehicle_id)
        if current and current["sha256"] == sha256:
            return {"status": "already_registered", **_owner_view(current)}
        if current:
            _end(db, current["definition_id"])
        row = db.execute(f"""
            INSERT INTO v1_logger_definitions(vehicle_id,sha256,size_bytes,file_label,
                                              definition_version,content)
            VALUES (%s,%s,%s,%s,%s,%s) RETURNING {_META}
        """, (vehicle_id, sha256, len(content), label, version, content)).fetchone()
    return {"status": "registered", **_owner_view(row)}


def remove(vehicle_id: UUID, confirm_sha256: str) -> dict:
    with store.connect() as db:
        _lock_vehicle(db, vehicle_id)
        current = _current(db, vehicle_id)
        if not current:
            raise DefinitionError("not_found", "登録された定義がありません")
        if current["sha256"] != confirm_sha256:
            raise DefinitionError("conflict", "定義が更新されています。表示を更新してください")
        _end(db, current["definition_id"])
    return {"status": "removed", "definition_id": str(current["definition_id"]),
            "sha256": current["sha256"]}


def overview(vehicle_id: UUID) -> dict:
    """The current definition and, per active device, whether it reports using it.

    A device's newest capability list names the definition it uses (contract §3.7);
    ``unknown`` means that the device has not sent a list yet."""
    with store.connect() as db:
        if not db.execute("SELECT 1 FROM v1_vehicles WHERE vehicle_id=%s",
                          (vehicle_id,)).fetchone():
            raise DefinitionError("not_found", "車両が見つかりません")
        current = _current(db, vehicle_id)
        # Same order as store.current_capability_snapshot.
        devices = db.execute("""
            SELECT d.device_id, d.created_at, s.definition_fingerprint, s.created_at AS seen_at
            FROM v1_devices d LEFT JOIN LATERAL (
              SELECT definition_fingerprint, created_at FROM v1_capability_snapshots
              WHERE device_id=d.device_id AND vehicle_id=d.vehicle_id
              ORDER BY LEAST(observed_at,created_at) DESC, created_at DESC, snapshot_id
              LIMIT 1) s ON true
            WHERE d.vehicle_id=%s AND d.revoked_at IS NULL
            ORDER BY d.created_at DESC, d.device_id
        """, (vehicle_id,)).fetchall()

    def state(device) -> str:
        if device["seen_at"] is None:
            return "unknown"
        same = current and device["definition_fingerprint"] == current["sha256"]
        return "current" if same else "different"

    return {"definition": _owner_view(current) if current else None,
            "devices": [{"device_id": str(d["device_id"]),
                         "device_created_at": d["created_at"].isoformat(),
                         "state": state(d),
                         "reported_at": d["seen_at"].isoformat() if d["seen_at"] else None}
                        for d in devices]}


# ---------------------------------------------------------------- device operations

def check(device: dict, body: dict) -> dict:
    if (body["device_id"] != str(device["device_id"])
            or body["vehicle_id"] != str(device["vehicle_id"])):
        raise store.DomainError(403, "DEVICE_SCOPE", "Device or vehicle mismatch")
    with store.connect() as db:
        row = _current(db, device["vehicle_id"])
    return {"status": "available" if row else "none", "definition": _public(row) if row else None}


def fetch(device: dict, sha256: str) -> bytes:
    with store.connect() as db:
        row = db.execute("""SELECT content FROM v1_logger_definitions
                            WHERE vehicle_id=%s AND ended_at IS NULL AND sha256=%s""",
                         (device["vehicle_id"], sha256)).fetchone()
    if not row:
        # Never tells whether another vehicle or an earlier registration has this content.
        raise store.DomainError(404, "DEFINITION_NOT_FOUND",
                                "Not the current logger definition of this vehicle")
    return bytes(row["content"])


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register a vehicle's RomRaider logger definition")
    sub = parser.add_subparsers(dest="action", required=True)
    commands = {name: sub.add_parser(name) for name in ("register", "show", "remove")}
    for command in commands.values():
        command.add_argument("--vehicle-id", type=UUID, required=True)
    commands["register"].add_argument("--file", type=Path, required=True)
    commands["register"].add_argument("--label", help="name shown to the owner (default: file name)")
    commands["remove"].add_argument("--confirm-sha256", required=True)
    args = parser.parse_args(argv)
    store.require_schema()
    try:
        if args.action == "register":
            try:
                with args.file.open("rb") as f:
                    content = f.read(MAX_BYTES + 1)
            except OSError as exc:
                raise DefinitionError("file_unreadable", exc.strerror or "cannot read file") from None
            result = register(args.vehicle_id, args.label or args.file.name, content)
        elif args.action == "show":
            result = overview(args.vehicle_id)
        else:
            result = remove(args.vehicle_id, args.confirm_sha256)
    except DefinitionError as exc:
        print(json.dumps({"error": {"code": exc.code, "message": exc.message}}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
