"""Shared helpers for the acceptance suite (synthetic data only)."""
from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

import psycopg

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def provision(url: str, label: str = "1") -> dict:
    """Synthetic vehicle + device directly in the DB (the admin CLI prints the token)."""
    vehicle, device = str(uuid4()), str(uuid4())
    token = "acceptance_" + uuid4().hex + uuid4().hex
    with psycopg.connect(url) as db:
        db.execute("INSERT INTO v1_vehicles(vehicle_id,display_name) VALUES (%s,%s)",
                   (vehicle, f"Synthetic vehicle {label}"))
        db.execute("INSERT INTO v1_devices(device_id,vehicle_id,token_sha256) VALUES (%s,%s,%s)",
                   (device, vehicle, hashlib.sha256(token.encode()).hexdigest()))
    return {"vehicle_id": vehicle, "device_id": device, "token": token}


def load_seed(url: str, revision: str) -> None:
    text = (FIXTURES / f"seed_{revision}.sql").read_text()
    with psycopg.connect(url) as db:
        db.execute(text)


def scalar(url: str, query: str, params=()):
    with psycopg.connect(url) as db:
        row = db.execute(query, params).fetchone()
    return row[0] if row else None
