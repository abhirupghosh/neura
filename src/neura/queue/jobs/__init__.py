"""arq job definitions for the queue worker.

Job functions live here as thin, ``ctx``-first coroutines and are registered in
:data:`neura.queue.worker.WorkerSettings.functions`. Keep imports inside the job
bodies lazy where a subsystem (DB, sandbox) isn't needed for a bare import.
"""

from __future__ import annotations

from neura.queue.jobs.coding_session import process_coding_session
from neura.queue.jobs.telemetry_rollups import (
    process_parallelism_rollup,
    process_transitions_rollup,
)

__all__ = [
    "process_coding_session",
    "process_parallelism_rollup",
    "process_transitions_rollup",
]
