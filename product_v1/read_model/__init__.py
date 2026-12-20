"""S2 read model: PostgreSQL v1_* reference layer for the product MCP (#69).

Contract: docs/interfaces/server_s2_s4_shared_contracts.md §3. No MCP/FastAPI
imports. Every function takes a verified ``Principal`` first and checks the
reader role and vehicle scope itself.
"""
from ._common import ReadError
from .fixtures import MockReadModel

__all__ = ["ReadError", "MockReadModel"]
