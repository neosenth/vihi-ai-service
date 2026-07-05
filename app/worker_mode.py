"""WORKER_MODE gating: run the API server, the worker loops, or both in one process.

Modes:
- ``inprocess`` (default): API server + worker consumer loops in one process.
- ``server``: API server only (no NATS consumers).
- ``worker``: worker only — preserves the old ``python -m app.worker`` behavior
  for rollback to the split two-Deployment topology.
"""

from __future__ import annotations

import os

WORKER_MODE_ENV = "WORKER_MODE"
WORKER_MODE_INPROCESS = "inprocess"
WORKER_MODE_SERVER = "server"
WORKER_MODE_WORKER = "worker"
_VALID_MODES = {WORKER_MODE_INPROCESS, WORKER_MODE_SERVER, WORKER_MODE_WORKER}


def resolve_worker_mode(raw: str | None = None) -> str:
    """Resolve the effective worker mode from `raw` or the WORKER_MODE env var."""
    value = raw if raw is not None else os.getenv(WORKER_MODE_ENV, "")
    value = value.strip().lower()
    if not value:
        return WORKER_MODE_INPROCESS
    if value not in _VALID_MODES:
        raise ValueError(f"WORKER_MODE must be one of {sorted(_VALID_MODES)}, got {value!r}")
    return value


def should_run_server(mode: str) -> bool:
    return mode in {WORKER_MODE_INPROCESS, WORKER_MODE_SERVER}


def should_run_worker_in_process(mode: str) -> bool:
    return mode == WORKER_MODE_INPROCESS
