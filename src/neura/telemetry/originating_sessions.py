"""Which sessions produced a PR, and what did the human ask? (project 033, spec §6).

Reads the telemetry DB only. The PR itself lives in the main DB, so callers
pass ``(repo_full_name, pr_number, head_branch)`` and join in application code
(ADR-0023: no cross-database joins).

Rules, first match wins:

1. **Created it.** Sessions with a ``high``-confidence ``telemetry_session_prs``
   link whose evidence says the session opened the PR (:data:`CREATE_EVIDENCE`:
   ``gh pr create`` output or a create-PR MCP tool). ``link_confidence='high'``.
2. **Worked on its branch.** Sessions linked with ``source='branch'``
   (``evidence='head_branch=<b>'``); the link's own confidence is reported
   (the best among the chosen sessions).

In both, every session is rolled up to its root first (a subagent's prompts
come from its parent agent, not a person): follow ``parent_external_id``,
else ``family_id``, to the session with that ``external_session_id`` for the
same user and tool. A root counts only when it is human-steered: an
``interactive`` session (``telemetry_fact_productivity_sessions.session_class``
when derived) with at least one human prompt — and, when the caller passes the
comment time (``before``), at least one human prompt sent **before the
comment**. That temporal filter is applied before the :data:`MAX_ROOTS` bound:
roots are walked newest first in pages, a root that started after the comment
is skipped without loading its prompts, and older roots are searched until
``max_roots`` eligible ones are found, so later review / fix sessions never
displace the session that actually produced the commented code. A rule whose
roots are all agent-driven (or all too late) falls through to the next; no rule
→ no originating session and the comment is skipped.

Human prompt text is not stored in ``telemetry_fact_prompts`` (only a
preview), so it is re-extracted from ``telemetry_events`` with
:func:`~neura.telemetry.prompt_classifier.extract_user_text` +
:func:`~neura.telemetry.prompt_classifier.classify_message`, as
:mod:`neura.telemetry.productivity_derivation` does.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from neura.github.comment_objective import Prompt
from neura.telemetry.prompt_classifier import HUMAN_CLASSES, classify_message, extract_user_text
from neura.telemetry.session_prs import CONFIDENCE_RANK

#: ``telemetry_session_prs.evidence`` values meaning "this session opened the PR".
CREATE_EVIDENCE: frozenset[str] = frozenset({"gh_pr_create", "mcp_create_pull_request"})
#: ``gh pr create`` answering "a pull request for branch … already exists": the session was
#: trying to open this PR, but an earlier session got there first. Weaker than CREATE_EVIDENCE,
#: stronger than a bare branch match.
EXISTING_PR_EVIDENCE: frozenset[str] = frozenset({"gh_pr_create_existing"})
#: Non-root session kinds (telemetry migration 008).
CHILD_KINDS: frozenset[str] = frozenset({"spawned_subagent", "workflow_agent"})
MAX_ROLLUP_HOPS = 8
#: Sessions of a big PR can be many; keep the prompt load bounded.
MAX_ROOTS = 4


@dataclass(frozen=True)
class SessionLink:
    session_id: str
    source: str
    confidence: str
    evidence: str


@dataclass(frozen=True)
class SessionMeta:
    id: str
    user_id: str | None
    tool: str
    external_session_id: str | None = None
    kind: str | None = None
    family_id: str | None = None
    parent_external_id: str | None = None
    last_event_at: datetime | None = None
    #: ``telemetry_fact_productivity_sessions.session_class``; ``None`` = not derived.
    session_class: str | None = None
    started_at: datetime | None = None


@dataclass
class Resolution:
    session_ids: list[str]
    link_confidence: str
    rule: str
    prompts: list[Prompt] = field(default_factory=list)
    provenance: list[dict[str, str]] = field(default_factory=list)


class TelemetryReader(Protocol):
    async def links_for_pr(self, owner: str, name: str, number: int) -> list[SessionLink]: ...

    async def sessions(self, ids: Sequence[str]) -> dict[str, SessionMeta]: ...

    async def sessions_by_external(
        self, keys: Sequence[tuple[str | None, str, str]]
    ) -> dict[tuple[str | None, str, str], SessionMeta]: ...

    async def prompts(self, sessions: Sequence[SessionMeta]) -> dict[str, list[Prompt]]: ...


def is_child(meta: SessionMeta) -> bool:
    return (
        meta.kind in CHILD_KINDS
        or bool(meta.parent_external_id)
        or meta.session_class in ("subagent_session", "claude_subagent_transcript")
    )


def could_be_human(meta: SessionMeta) -> bool:
    """Interactive, or not yet classified and not an agent kind."""
    if meta.session_class is not None:
        return meta.session_class == "interactive"
    return meta.kind in (None, "human_root")


def _parent_keys(meta: SessionMeta) -> list[tuple[str | None, str, str]]:
    keys = []
    for ext in (meta.parent_external_id, meta.family_id):
        if ext and ext != meta.external_session_id:
            keys.append((meta.user_id, meta.tool, ext))
    return keys


async def roll_up(reader: TelemetryReader, metas: Iterable[SessionMeta]) -> dict[str, SessionMeta]:
    """``session_id -> root session`` (itself when no parent is found)."""
    out: dict[str, SessionMeta] = {}
    current = {m.id: m for m in metas}
    visited: dict[str, set[str]] = {sid: {sid} for sid in current}
    for _ in range(MAX_ROLLUP_HOPS):
        pending = {sid: m for sid, m in current.items() if is_child(m) and _parent_keys(m)}
        for sid, m in current.items():
            if sid not in pending:
                out[sid] = m
        if not pending:
            return out
        keys = sorted({k for m in pending.values() for k in _parent_keys(m)}, key=str)
        found = await reader.sessions_by_external(keys)
        nxt: dict[str, SessionMeta] = {}
        for sid, m in pending.items():
            parent = next((found[k] for k in _parent_keys(m) if k in found), None)
            if parent is None or parent.id in visited[sid]:
                out[sid] = m
            else:
                visited[sid].add(parent.id)
                nxt[sid] = parent
        current = nxt
    out.update(current)
    return out


def _eligible_prompts(prompts: Sequence[Prompt], before: datetime | None) -> list[Prompt]:
    if before is None:
        return list(prompts)
    return [p for p in prompts if p.occurred_at <= before]


async def _eligible_roots(
    reader: TelemetryReader,
    candidates: Sequence[SessionMeta],
    before: datetime | None,
    max_roots: int,
) -> list[tuple[SessionMeta, list[Prompt]]]:
    """Newest-first roots with human prompts at or before ``before``, up to ``max_roots``.

    Prompts are loaded a page (``max_roots``) at a time; paging continues into older roots until
    enough eligible ones are found or the candidates run out.
    """
    floor = datetime.min.replace(tzinfo=UTC)
    ordered = sorted(candidates, key=lambda m: m.last_event_at or floor, reverse=True)
    if before is not None:
        ordered = [m for m in ordered if m.started_at is None or m.started_at <= before]
    out: list[tuple[SessionMeta, list[Prompt]]] = []
    page = max(1, max_roots)
    for i in range(0, len(ordered), page):
        chunk = ordered[i : i + page]
        prompts = await reader.prompts(chunk)
        for m in chunk:
            eligible = _eligible_prompts(prompts.get(m.id) or [], before)
            if eligible:
                out.append((m, eligible))
                if len(out) >= max_roots:
                    return out
    return out


async def resolve(
    reader: TelemetryReader,
    repo_full_name: str,
    pr_number: int,
    *,
    before: datetime | None = None,
    max_roots: int = MAX_ROOTS,
) -> Resolution | None:
    """Originating sessions of a PR; with ``before``, only those steered before that time."""
    owner, _, name = repo_full_name.lower().partition("/")
    links = await reader.links_for_pr(owner, name, pr_number)
    if not links:
        return None
    metas = await reader.sessions(sorted({link.session_id for link in links}))
    rules: list[tuple[str, list[SessionLink]]] = [
        (
            "created_pr",
            [lk for lk in links if lk.confidence == "high" and lk.evidence in CREATE_EVIDENCE],
        ),
        (
            "tried_create_pr",
            [lk for lk in links if lk.confidence == "high" and lk.evidence in EXISTING_PR_EVIDENCE],
        ),
        ("head_branch", [lk for lk in links if lk.source == "branch"]),
    ]
    for rule, chosen in rules:
        chosen = [lk for lk in chosen if lk.session_id in metas]
        if not chosen:
            continue
        roots = await roll_up(reader, (metas[lk.session_id] for lk in chosen))
        candidates: dict[str, SessionMeta] = {}
        via: dict[str, list[SessionLink]] = {}
        for lk in chosen:
            root = roots[lk.session_id]
            if could_be_human(root):
                candidates[root.id] = root
                via.setdefault(root.id, []).append(lk)
        if not candidates:
            continue
        # Temporal eligibility first, then the bound (newest eligible first).
        picked = await _eligible_roots(reader, list(candidates.values()), before, max_roots)
        if not picked:
            continue
        steered = [m for m, _ in picked]
        prompts = dict((m.id, ps) for m, ps in picked)
        best = max(
            (lk for m in steered for lk in via[m.id]),
            key=lambda lk: CONFIDENCE_RANK.get(lk.confidence, 0),
        )
        return Resolution(
            session_ids=[m.id for m in steered],
            link_confidence="high" if rule == "created_pr" else best.confidence,
            rule=rule,
            prompts=[p for m in steered for p in prompts[m.id]],
            provenance=[
                {
                    "root": m.id,
                    "session": lk.session_id,
                    "source": lk.source,
                    "confidence": lk.confidence,
                    "evidence": lk.evidence,
                }
                for m in steered
                for lk in via[m.id]
            ],
        )
    return None


# ---------------------------------------------------------------- asyncpg reader


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else (value or {})


def human_prompts_from_rows(
    tool: str, session_id: str, rows: Iterable[Mapping[str, Any]]
) -> list[Prompt]:
    """``(occurred_at, payload)`` user_message rows → human prompts, in order."""
    out: list[Prompt] = []
    for r in rows:
        payload = _json(r["payload"])
        if not isinstance(payload, dict):
            continue
        text, is_tool_result = extract_user_text(payload)
        if is_tool_result or not text.strip():
            continue
        if classify_message(tool=tool, text=text, payload=payload) not in HUMAN_CLASSES:
            continue
        out.append(Prompt(session_id=session_id, occurred_at=r["occurred_at"], text=text.strip()))
    out.sort(key=lambda p: p.occurred_at)
    return out


_SESSION_COLS = (
    "s.id::text AS id, s.user_id, s.tool, s.external_session_id, s.kind, s.family_id, "
    "s.parent_external_id, s.last_event_at, f.session_class, s.started_at "
    "FROM telemetry_sessions s "
    "LEFT JOIN telemetry_fact_productivity_sessions f ON f.session_id = s.id "
)


def _meta(r: Mapping[str, Any]) -> SessionMeta:
    return SessionMeta(**{k: r[k] for k in SessionMeta.__dataclass_fields__})


class AsyncpgTelemetryReader:
    """:class:`TelemetryReader` over a telemetry-DB asyncpg connection."""

    def __init__(self, conn: Any, *, max_prompt_rows: int = 2_000) -> None:
        self._conn = conn
        self._max_rows = max_prompt_rows

    async def links_for_pr(self, owner: str, name: str, number: int) -> list[SessionLink]:
        rows = await self._conn.fetch(
            "SELECT session_id::text AS session_id, source, confidence, evidence "
            "FROM telemetry_session_prs WHERE repo_owner = $1 AND repo_name = $2 "
            "AND pr_number = $3 ORDER BY first_seen_at",
            owner,
            name,
            number,
        )
        return [SessionLink(**dict(r)) for r in rows]

    async def sessions(self, ids: Sequence[str]) -> dict[str, SessionMeta]:
        if not ids:
            return {}
        rows = await self._conn.fetch(
            f"SELECT {_SESSION_COLS}WHERE s.id = ANY($1::uuid[])", list(ids)
        )
        return {r["id"]: _meta(r) for r in rows}

    async def sessions_by_external(
        self, keys: Sequence[tuple[str | None, str, str]]
    ) -> dict[tuple[str | None, str, str], SessionMeta]:
        if not keys:
            return {}
        rows = await self._conn.fetch(
            f"SELECT DISTINCT ON (s.user_id, s.tool, s.external_session_id) {_SESSION_COLS}"
            "JOIN unnest($1::text[], $2::text[], $3::text[]) AS k(u, t, e) "
            "ON s.user_id IS NOT DISTINCT FROM k.u AND s.tool = k.t "
            "AND s.external_session_id = k.e "
            "ORDER BY s.user_id, s.tool, s.external_session_id, s.started_at",
            [k[0] for k in keys],
            [k[1] for k in keys],
            [k[2] for k in keys],
        )
        return {(r["user_id"], r["tool"], r["external_session_id"]): _meta(r) for r in rows}

    async def prompts(self, sessions: Sequence[SessionMeta]) -> dict[str, list[Prompt]]:
        out: dict[str, list[Prompt]] = {}
        for m in sessions:
            # Same tool_result pre-filter as productivity_derivation.load_user_lines.
            rows = await self._conn.fetch(
                "SELECT occurred_at, payload FROM telemetry_events "
                "WHERE session_id = $1::uuid AND type = 'user_message' "
                "AND (jsonb_typeof(payload->'message'->'content') = 'array' "
                "AND payload->'message'->'content'->0->>'type' = 'tool_result') IS NOT TRUE "
                "ORDER BY occurred_at LIMIT $2",
                m.id,
                self._max_rows,
            )
            out[m.id] = human_prompts_from_rows(m.tool, m.id, rows)
        return out


class MemoReader:
    """Per-run memo over a :class:`TelemetryReader`.

    :func:`resolve` now runs once per comment (eligibility depends on the comment time), so the
    PR links, session rows and prompt loads are cached across the comments of one run.
    """

    def __init__(self, inner: TelemetryReader) -> None:
        self._inner = inner
        self._links: dict[tuple[str, str, int], list[SessionLink]] = {}
        self._sessions: dict[str, SessionMeta | None] = {}
        self._external: dict[tuple[str | None, str, str], SessionMeta | None] = {}
        self._prompts: dict[str, list[Prompt]] = {}

    async def links_for_pr(self, owner: str, name: str, number: int) -> list[SessionLink]:
        key = (owner, name, number)
        if key not in self._links:
            self._links[key] = await self._inner.links_for_pr(owner, name, number)
        return self._links[key]

    async def sessions(self, ids: Sequence[str]) -> dict[str, SessionMeta]:
        missing = [i for i in ids if i not in self._sessions]
        if missing:
            found = await self._inner.sessions(missing)
            for i in missing:
                self._sessions[i] = found.get(i)
        return {i: m for i in ids if (m := self._sessions.get(i)) is not None}

    async def sessions_by_external(
        self, keys: Sequence[tuple[str | None, str, str]]
    ) -> dict[tuple[str | None, str, str], SessionMeta]:
        missing = [k for k in keys if k not in self._external]
        if missing:
            found = await self._inner.sessions_by_external(missing)
            for k in missing:
                self._external[k] = found.get(k)
        return {k: m for k in keys if (m := self._external.get(k)) is not None}

    async def prompts(self, sessions: Sequence[SessionMeta]) -> dict[str, list[Prompt]]:
        missing = [m for m in sessions if m.id not in self._prompts]
        if missing:
            found = await self._inner.prompts(missing)
            for m in missing:
                self._prompts[m.id] = found.get(m.id) or []
        return {m.id: self._prompts[m.id] for m in sessions}
