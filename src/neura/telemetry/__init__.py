"""Telemetry-side helpers for the laptop ``code-telemetry`` daemon (NEURA-644).

This package houses small, pure helpers used by both the FastAPI
ingestion route (:mod:`neura.server.api_telemetry`) and the
:class:`neura.db.repositories.telemetry_repo.TelemetryEventRepository`
to enrich session rows server-side without growing the daemon protocol.

The MVP (NEURA-656) only ships
:func:`neura.telemetry.repo_derivation.derive_repo_from_cwd`, used at
batch-ingest time to backfill ``telemetry_sessions.repo_name`` and
``telemetry_sessions.branch`` from the per-event ``cwd`` payload field.
"""

from __future__ import annotations
