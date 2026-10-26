"""Repository for the review shadow seam (migration ``087_review_findings``).

Stores neura-review runs and findings so Neura is the system of record
(review-corpus ``docs/research/review-agent/DESIGN.md`` section 4.2). Raw SQL on
:class:`BaseRepository`, ``%s`` placeholders, JSON encoded on the way in and
decoded on the way out, like :mod:`neura.db.repositories.code_session_repo`.

Every statement runs inside :func:`neura.db.tenant_context.tenant_scope`: the
three tables have forced row-level security keyed on ``app.current_tenant_id``.

Ingest (:meth:`ReviewRepository.ingest_run`) is one transaction:

1. Insert the run. The unique key (tenant, repo, pr, head_sha, runner, attempt)
   makes it idempotent: when the row already exists with the same
   ``review_sha256`` the call is a replay and changes nothing; with a different
   hash it raises :class:`ReviewRunConflictError` (a new attempt must use a new
   ``attempt`` number).
2. Upsert each finding by fingerprint, in fingerprint order so two concurrent
   ingests for the same PR lock rows in the same order and cannot deadlock.
   The finding row is locked (``FOR UPDATE``) before its next ``seq`` is read,
   which keeps the per-finding event sequence gap-free under concurrency; the
   unique ``(finding_id, seq)`` constraint is the backstop.
3. Append one event per finding: ``created`` the first time, ``reopened`` when
   a finding in a closed-by-machine state (:data:`REOPENABLE_STATUSES`) shows up
   again, ``moved`` when its anchor lines or side changed, otherwise ``reseen``.
   Human outcomes (dismissed, disputed, defended, deferred) are never changed by
   a run; the sighting is still recorded.

A finding row mirrors the most recently *ingested* sighting, not the newest
head ("last ingested wins"). Neura has no commit order for a PR's heads and
``review.json`` carries no timestamp, so a late or retried ingest for an older
head moves the anchor, severity and ``last_seen_head_sha`` back to that head (and
can reopen a machine-closed finding). The event log stays exact: every sighting
is an event carrying its own ``head_sha``. Ordering by head needs the PR's
commit graph and belongs with the phase that starts closing findings.

Findings absent from a run are left as they are: deciding that a finding is
fixed needs the verifier re-check of later phases (D12), not an absence.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from typing import Any

from neura.db.connection import PoolNotConnectedError, translate_placeholders
from neura.db.models.review import REOPENABLE_STATUSES, NewReviewFinding, NewReviewRun
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope

_RUN_JSON_COLUMNS = frozenset({"coverage", "prompt_versions", "review_doc", "error"})
_FINDING_JSON_COLUMNS = frozenset({"evidence", "claims_to_check", "prompt_versions"})
_EVENT_JSON_COLUMNS = frozenset({"payload"})

_RUN_INSERT_COLUMNS = (
    "repo",
    "pr_number",
    "head_sha",
    "base_sha",
    "runner",
    "attempt",
    "external_run_id",
    "schema_version",
    "review_sha256",
    "trigger",
    "model",
    "tier",
    "effort",
    "mode",
    "status",
    "status_reason",
    "confidence_score",
    "summary_md",
    "coverage",
    "files_total",
    "files_reviewed",
    "findings_count",
    "prompt_versions",
    "review_doc",
    "ingested_by",
)

# Content columns a later sighting refreshes (latest run wins).
_FINDING_CONTENT_COLUMNS = (
    "external_finding_id",
    "path",
    "start_line",
    "end_line",
    "side",
    "existing_code",
    "taxonomy_class",
    "mechanism_key",
    "category",
    "severity",
    "confidence",
    "blocking",
    "title",
    "body",
    "suggestion",
    "fix_prompt",
    "evidence",
    "claims_to_check",
    "prompt_versions",
)

# Read projection for runs: everything except the stored document, which can
# be large and is only for re-derivation.
_RUN_READ_COLUMNS = (
    "id",
    "tenant_id",
    "repo",
    "pr_number",
    "head_sha",
    "base_sha",
    "runner",
    "attempt",
    "external_run_id",
    "schema_version",
    "review_sha256",
    "trigger",
    "model",
    "tier",
    "effort",
    "mode",
    "status",
    "status_reason",
    "confidence_score",
    "summary_md",
    "coverage",
    "files_total",
    "files_reviewed",
    "findings_count",
    "prompt_versions",
    "ingested_by",
    "created_at",
    "updated_at",
)

_SEVERITY_ORDER = "CASE severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 ELSE 3 END"


class ReviewRunConflictError(Exception):
    """A run with this idempotency key exists with a different document."""

    def __init__(self, existing_run_id: str) -> None:
        self.existing_run_id = existing_run_id
        super().__init__(
            "a review run with this (repo, pr, head_sha, runner, attempt) already exists "
            "with different content; use a new attempt number"
        )


@dataclass(frozen=True)
class IngestResult:
    """Outcome of :meth:`ReviewRepository.ingest_run`.

    ``created`` is False for an idempotent replay; ``finding_counts`` then stays
    empty because nothing was written.
    """

    run: dict[str, Any]
    created: bool
    finding_counts: dict[str, int] = field(default_factory=dict)


def _encode_json(value: Any) -> str | None:
    return None if value is None else json.dumps(value)


def _decode(row: Any, json_columns: Iterable[str]) -> dict[str, Any]:
    out = dict(row)
    for col in json_columns:
        if isinstance(out.get(col), str):
            with contextlib.suppress(json.JSONDecodeError):
                out[col] = json.loads(out[col])
    for key, value in out.items():
        if key in {"id", "first_run_id", "last_run_id", "finding_id", "run_id", "superseded_by"}:
            out[key] = None if value is None else str(value)
    return out


def _anchor(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": row["path"],
        "start_line": row["start_line"],
        "end_line": row["end_line"],
        "side": row["side"],
    }


class ReviewRepository(BaseRepository):
    """Runs, findings and finding events for neura-review in shadow mode."""

    RUNS = "review_runs"
    FINDINGS = "review_findings"
    EVENTS = "review_finding_events"

    @asynccontextmanager
    async def _scoped(self, tenant_id: str) -> AsyncIterator[Any]:
        if self._db.pool is None:
            raise PoolNotConnectedError
        async with (
            self._db.pool.acquire() as conn,
            conn.transaction(),
            tenant_scope(conn, tenant_id),
        ):
            yield conn

    @staticmethod
    async def _fetch(conn: Any, query: str, *args: Any) -> list[dict[str, Any]]:
        records = await conn.fetch(translate_placeholders(query, len(args)), *args)
        return [dict(r) for r in records]

    # ------------------------------------------------------------------ ingest

    async def ingest_run(
        self,
        run: NewReviewRun,
        findings: Sequence[NewReviewFinding],
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> IngestResult:
        """Record one run and its findings; idempotent on the run key."""
        values = asdict(run)
        args = [
            _encode_json(values[c]) if c in _RUN_JSON_COLUMNS else values[c]
            for c in _RUN_INSERT_COLUMNS
        ]
        cols = ", ".join(("tenant_id", *_RUN_INSERT_COLUMNS))
        placeholders = ", ".join(["%s"] * (len(_RUN_INSERT_COLUMNS) + 1))
        async with self._scoped(tenant_id) as conn:
            inserted = await self._fetch(
                conn,
                f"INSERT INTO {self.RUNS} ({cols}) VALUES ({placeholders}) "
                "ON CONFLICT (tenant_id, repo, pr_number, head_sha, runner, attempt) "
                f"DO NOTHING RETURNING {', '.join(_RUN_READ_COLUMNS)}",
                tenant_id,
                *args,
            )
            if not inserted:
                existing = await self._fetch(
                    conn,
                    f"SELECT {', '.join(_RUN_READ_COLUMNS)} FROM {self.RUNS} "
                    "WHERE tenant_id = %s AND repo = %s AND pr_number = %s AND head_sha = %s "
                    "AND runner = %s AND attempt = %s",
                    tenant_id,
                    run.repo,
                    run.pr_number,
                    run.head_sha,
                    run.runner,
                    run.attempt,
                )
                row = _decode(existing[0], _RUN_JSON_COLUMNS)
                if row["review_sha256"] != run.review_sha256:
                    raise ReviewRunConflictError(row["id"])
                return IngestResult(run=row, created=False)

            run_row = _decode(inserted[0], _RUN_JSON_COLUMNS)
            counts = {"created": 0, "reseen": 0, "moved": 0, "reopened": 0}
            for finding in sorted(findings, key=lambda f: f.fingerprint):
                event = await self._upsert_finding(conn, tenant_id, run, run_row["id"], finding)
                counts[event] += 1
        return IngestResult(run=run_row, created=True, finding_counts=counts)

    async def _upsert_finding(
        self,
        conn: Any,
        tenant_id: str,
        run: NewReviewRun,
        run_id: str,
        finding: NewReviewFinding,
    ) -> str:
        """Create or refresh one finding row and append its event; returns the event kind."""
        values = asdict(finding)
        content = [
            _encode_json(values[c]) if c in _FINDING_JSON_COLUMNS else values[c]
            for c in _FINDING_CONTENT_COLUMNS
        ]
        key = (tenant_id, run.repo, run.pr_number, finding.fingerprint)
        select_sql = (
            f"SELECT id, status, path, start_line, end_line, side FROM {self.FINDINGS} "
            "WHERE tenant_id = %s AND repo = %s AND pr_number = %s AND fingerprint = %s "
            "FOR UPDATE"
        )
        current = await self._fetch(conn, select_sql, *key)
        if not current:
            cols = ", ".join(
                (
                    "tenant_id",
                    "repo",
                    "pr_number",
                    "fingerprint",
                    "first_run_id",
                    "last_run_id",
                    "last_seen_head_sha",
                    *_FINDING_CONTENT_COLUMNS,
                )
            )
            placeholders = ", ".join(["%s"] * (7 + len(_FINDING_CONTENT_COLUMNS)))
            created = await self._fetch(
                conn,
                f"INSERT INTO {self.FINDINGS} ({cols}) VALUES ({placeholders}) "
                "ON CONFLICT (tenant_id, repo, pr_number, fingerprint) DO NOTHING RETURNING id",
                *key,
                run_id,
                run_id,
                run.head_sha,
                *content,
            )
            if created:
                await self._append_event(
                    conn,
                    tenant_id,
                    str(created[0]["id"]),
                    run_id,
                    "created",
                    self._event_payload(run, finding),
                )
                return "created"
            # Lost an insert race to a concurrent ingest that has now committed.
            current = await self._fetch(conn, select_sql, *key)

        previous = current[0]
        finding_id = str(previous["id"])
        new_anchor = {
            "path": finding.path,
            "start_line": finding.start_line,
            "end_line": finding.end_line,
            "side": finding.side,
        }
        payload = self._event_payload(run, finding)
        reopen = previous["status"] in REOPENABLE_STATUSES
        if reopen:
            event = "reopened"
            payload["previous_status"] = previous["status"]
        elif _anchor(previous) != new_anchor:
            event = "moved"
            payload["previous_anchor"] = _anchor(previous)
        else:
            event = "reseen"

        sets = [f"{c} = %s" for c in _FINDING_CONTENT_COLUMNS]
        sets += ["last_run_id = %s", "last_seen_head_sha = %s", "updated_at = CURRENT_TIMESTAMP"]
        args: list[Any] = [*content, run_id, run.head_sha]
        if reopen:
            sets += [
                "status = 'open'",
                "status_source = 'review_run'",
                "status_actor = NULL",
                "status_reason = NULL",
                "status_at = CURRENT_TIMESTAMP",
            ]
        await conn.execute(
            translate_placeholders(
                f"UPDATE {self.FINDINGS} SET {', '.join(sets)} WHERE id = %s", len(args) + 1
            ),
            *args,
            finding_id,
        )
        await self._append_event(conn, tenant_id, finding_id, run_id, event, payload)
        return event

    @staticmethod
    def _event_payload(run: NewReviewRun, finding: NewReviewFinding) -> dict[str, Any]:
        return {
            "external_run_id": run.external_run_id,
            "external_finding_id": finding.external_finding_id,
            "head_sha": run.head_sha,
            "runner": run.runner,
            "attempt": run.attempt,
            "severity": finding.severity,
            "confidence": finding.confidence,
            "blocking": finding.blocking,
            "anchor": {
                "path": finding.path,
                "start_line": finding.start_line,
                "end_line": finding.end_line,
                "side": finding.side,
            },
        }

    async def _append_event(
        self,
        conn: Any,
        tenant_id: str,
        finding_id: str,
        run_id: str | None,
        event: str,
        payload: dict[str, Any],
        actor: str | None = None,
    ) -> int:
        """Append one event with the next per-finding ``seq`` (caller holds the row lock)."""
        rows = await self._fetch(
            conn,
            f"SELECT COALESCE(MAX(seq) + 1, 0) AS next_seq FROM {self.EVENTS} "
            "WHERE finding_id = %s",
            finding_id,
        )
        seq = int(rows[0]["next_seq"]) if rows else 0
        await conn.execute(
            translate_placeholders(
                f"INSERT INTO {self.EVENTS} "
                "(tenant_id, finding_id, run_id, seq, event, payload, actor) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                7,
            ),
            tenant_id,
            finding_id,
            run_id,
            seq,
            event,
            json.dumps(payload),
            actor,
        )
        return seq

    # ------------------------------------------------------------------- reads

    async def list_runs(
        self,
        *,
        repo: str,
        pr_number: int,
        tenant_id: str = DEFAULT_TENANT_ID,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Runs for one PR, newest first (without the stored document)."""
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT {', '.join(_RUN_READ_COLUMNS)} FROM {self.RUNS} "
                "WHERE tenant_id = %s AND repo = %s AND pr_number = %s "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                tenant_id,
                repo.lower(),
                pr_number,
                limit,
            )
        return [_decode(r, _RUN_JSON_COLUMNS) for r in rows]

    async def list_findings(
        self,
        *,
        repo: str,
        pr_number: int,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """Findings for one PR, most severe first, then by location."""
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT * FROM {self.FINDINGS} "
                "WHERE tenant_id = %s AND repo = %s AND pr_number = %s "
                f"ORDER BY {_SEVERITY_ORDER}, path, start_line, fingerprint",
                tenant_id,
                repo.lower(),
                pr_number,
            )
        return [_decode(r, _FINDING_JSON_COLUMNS) for r in rows]

    async def list_finding_events(
        self,
        finding_ids: Sequence[str],
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """Events for the given findings in replay order (finding, then ``seq``)."""
        if not finding_ids:
            return []
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT * FROM {self.EVENTS} "
                "WHERE tenant_id = %s AND finding_id = ANY(%s::uuid[]) "
                "ORDER BY finding_id, seq",
                tenant_id,
                list(finding_ids),
            )
        return [_decode(r, _EVENT_JSON_COLUMNS) for r in rows]

    async def get_review_doc(
        self, run_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        """The stored review document of one run, for re-derivation."""
        async with self._scoped(tenant_id) as conn:
            rows = await self._fetch(
                conn,
                f"SELECT review_doc FROM {self.RUNS} WHERE tenant_id = %s AND id = %s::uuid",
                tenant_id,
                run_id,
            )
        if not rows:
            return None
        return _decode(rows[0], ("review_doc",))["review_doc"]
