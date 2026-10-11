"""Non-fatal startup readiness of native-session finalize and cleanup (project 034).

Version-two finalize needs ``SESSION_STATE_ENCRYPTION_KEY`` (the root key that wraps
every upload's data key) in BOTH the API and the worker, and both need object storage
(the R2 settings). Both processes read them from their own environment through
``neura.config.get_settings()``; nothing fetches them at runtime, so a key synced to
one Railway service and not the other only shows up when a finalize job runs.

This check runs once at API startup (bootstrap) and once at worker startup. It never
raises and never stops the process (a worker that crash-looped on a config read once
took preprod down for hours): a problem is one structured ``error`` event plus a
``native_sessions`` component on the process's ``/health`` body, whose status stays
200 and ``"ok"``. The key itself is never logged; a short salted SHA-256 fingerprint
lets an operator confirm the API and worker hold the same key.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

import structlog

from neura.sessions.object_store import object_store_configured
from neura.sessions.security import SnapshotError, require_encryption_key


def _logger() -> Any:
    """A fresh proxy per report (once per process start): a module-level structlog
    logger is cached on first use (logging_config), so it would keep whatever
    processors were configured when anything first logged through it."""
    return structlog.get_logger(__name__)


_FINGERPRINT_SALT = b"neura-native-session-root-key-fingerprint\x00"
_REPORTED: dict[str, NativeSessionReadiness] = {}


@dataclass(frozen=True)
class NativeSessionReadiness:
    process: str
    encryption_key: str  # ok | missing | invalid
    object_storage: str  # ok | unconfigured
    database: str  # ok | unavailable
    finalize_async: bool
    cleanup_enabled: bool
    key_fingerprint: str | None = None

    @property
    def problems(self) -> tuple[str, ...]:
        problems: list[str] = []
        if self.encryption_key != "ok":
            problems.append(f"session_state_key_{self.encryption_key}")
        if self.object_storage != "ok":
            problems.append("object_storage_unconfigured")
        if self.database != "ok":
            problems.append("database_unavailable")
        return tuple(problems)

    @property
    def status(self) -> str:
        return "degraded" if self.problems else "ok"

    def health(self) -> dict[str, Any]:
        """Constant codes only: no key material, fingerprint, bucket or endpoint."""
        return {"status": self.status, "problems": list(self.problems)}


def key_fingerprint(key: str) -> str:
    return hashlib.sha256(_FINGERPRINT_SALT + key.encode("utf-8")).hexdigest()[:12]


def check_native_session_readiness(
    settings: Any, *, process: str, database_ready: bool = True
) -> NativeSessionReadiness:
    key = str(getattr(settings, "SESSION_STATE_ENCRYPTION_KEY", "") or "")
    fingerprint = None
    if not key:
        key_state = "missing"
    else:
        try:
            require_encryption_key(key)
        except SnapshotError:
            key_state = "invalid"
        else:
            key_state = "ok"
            fingerprint = key_fingerprint(key)
    return NativeSessionReadiness(
        process=process,
        encryption_key=key_state,
        object_storage="ok" if object_store_configured(settings) else "unconfigured",
        database="ok" if database_ready else "unavailable",
        finalize_async=bool(getattr(settings, "SESSION_FINALIZE_ASYNC", True)),
        cleanup_enabled=bool(getattr(settings, "SESSION_OBJECT_CLEANUP_ENABLED", True)),
        key_fingerprint=fingerprint,
    )


def report_native_session_readiness(
    settings: Any, *, process: str, database_ready: bool = True
) -> NativeSessionReadiness | None:
    """Check once, log one structured event, remember it for ``/health``. Never raises."""
    try:
        readiness = check_native_session_readiness(
            settings, process=process, database_ready=database_ready
        )
    except Exception as exc:
        _logger().error(
            "native_session.readiness.check_failed", process=process, error=type(exc).__name__
        )
        return None
    previous = _REPORTED.get(process)
    _REPORTED[process] = readiness
    if previous == readiness:
        return readiness
    fields = {
        "process": process,
        "status": readiness.status,
        "problems": list(readiness.problems),
        "encryption_key": readiness.encryption_key,
        "key_fingerprint": readiness.key_fingerprint,
        "object_storage": readiness.object_storage,
        "database": readiness.database,
        "finalize_async": readiness.finalize_async,
        "cleanup_enabled": readiness.cleanup_enabled,
    }
    if readiness.problems:
        _logger().error("native_session.readiness.degraded", **fields)
    else:
        _logger().info("native_session.readiness.ok", **fields)
    return readiness


def reported_readiness(process: str) -> NativeSessionReadiness | None:
    """The last readiness this process reported, or None before startup ran."""
    return _REPORTED.get(process)
