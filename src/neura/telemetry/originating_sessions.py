"""Which sessions produced a PR, and what did the human ask? (project 033, spec §6).

Reads the telemetry DB only. The PR itself lives in the main DB, so callers
pass ``(repo_full_name, pr_number, head_branch)`` and join in application code
(ADR-0023: no cross-database joins).

Rules, ordered by precision, first match wins. The commit rules need a
:class:`~neura.telemetry.commit_attribution.PrContext` (the PR's commits, from the
main DB / GitHub); without one only rules 4-5 run, as before.

1. **Trailer** (``trailer``). A PR commit's ``Claude-Session:`` /
   ``Agent-Session:`` trailer names the session. ``high``.
2. **Commit log** (``commit_log``). ``telemetry_commits`` (the ``post-commit``
   hook) recorded the harness session that made a PR commit. ``high``.
3. **SHA in output** (``sha_output``). The session printed a PR commit's
   abbreviated SHA when it committed (``telemetry_session_commits``,
   prefix-matched against the PR's full SHAs in the same repo). ``high``.
4. **Created it** (``created_pr``). Sessions with a ``high``-confidence
   ``telemetry_session_prs`` link whose evidence says the session opened the PR
   (:data:`CREATE_EVIDENCE`: ``gh pr create`` output or a create-PR MCP tool).
   ``tried_create_pr`` (``gh pr create`` found it already open) comes next.
5. **Worked on its branch** (``head_branch``). Sessions linked with
   ``source='branch'`` (``evidence='head_branch=<b>'``); the link's own
   confidence is reported (the best among the chosen sessions).
6. **Fuzzy** (``fuzzy``). A session of the committer (commit-log user, else the
   PR author's linked user) in the same repo or cwd, active within
   :data:`FUZZY_WINDOW` before a PR commit. ``medium``.

**Line level.** For an inline comment the context carries ``line_sha``, the PR
commit that last touched the commented line. Rules 1-3 are tried on that commit
alone first (rule name suffixed ``@line``), then on every PR commit.

In all, every session is rolled up to its root first (a subagent's prompts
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
→ no originating session, and :func:`explain_unattributed` records why.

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
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from neura.github.comment_objective import Prompt
from neura.telemetry.commit_attribution import (
    NON_AGENT_TOOLS,
    CommitLogRow,
    PrContext,
    match_prefixes,
    prefix_keys,
    trailer_session_refs,
    trusted_log,
    unattributed_reason,
)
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
#: Fuzzy rule: a session counts when it was active this long before the commit.
FUZZY_WINDOW = timedelta(minutes=30)
#: Fuzzy candidates read per commit (newest activity first).
MAX_FUZZY_SESSIONS = 20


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

    async def commit_log(
        self, repo: str, shas: Sequence[str], user_id: str | None = None
    ) -> dict[str, CommitLogRow]: ...

    async def session_commit_sightings(
        self, repo: str, prefixes: Sequence[str]
    ) -> list[tuple[str, str]]: ...

    async def sessions_by_external_id(
        self, external_ids: Sequence[str]
    ) -> dict[str, list[SessionMeta]]: ...

    async def sessions_near(
        self, user_id: str, repo: str, cwd: str | None, at: datetime, window: timedelta
    ) -> list[SessionMeta]: ...

    async def user_has_sessions(self, user_id: str) -> bool: ...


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


async def _try_rule(
    reader: TelemetryReader,
    rule: str,
    chosen: Sequence[SessionLink],
    *,
    before: datetime | None,
    max_roots: int,
    fixed_confidence: str | None = None,
) -> Resolution | None:
    """Roll ``chosen`` up to human-steered roots eligible before ``before``; ``None`` if none."""
    if not chosen:
        return None
    metas = await reader.sessions(sorted({lk.session_id for lk in chosen}))
    chosen = [lk for lk in chosen if lk.session_id in metas]
    if not chosen:
        return None
    roots = await roll_up(reader, (metas[lk.session_id] for lk in chosen))
    candidates: dict[str, SessionMeta] = {}
    via: dict[str, list[SessionLink]] = {}
    for lk in chosen:
        root = roots[lk.session_id]
        if could_be_human(root):
            candidates[root.id] = root
            via.setdefault(root.id, []).append(lk)
    if not candidates:
        return None
    # Temporal eligibility first, then the bound (newest eligible first).
    picked = await _eligible_roots(reader, list(candidates.values()), before, max_roots)
    if not picked:
        return None
    steered = [m for m, _ in picked]
    prompts = dict((m.id, ps) for m, ps in picked)
    best = max(
        (lk for m in steered for lk in via[m.id]),
        key=lambda lk: CONFIDENCE_RANK.get(lk.confidence, 0),
    )
    return Resolution(
        session_ids=[m.id for m in steered],
        link_confidence=fixed_confidence or best.confidence,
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


async def _trailer_links(
    reader: TelemetryReader,
    ctx: PrContext,
    log: Mapping[str, CommitLogRow],
    shas: Sequence[str],
) -> list[SessionLink]:
    """Sessions named by trailers, only when they belong to someone who could have made the
    commit: the PR author's linked user or the commit hook's reporter. A trailer is free text
    in a commit message, so it never selects another person's session on its own."""
    wanted = set(shas)
    refs: dict[str, str] = {}
    for c in ctx.commits:
        if c.sha in wanted:
            for ref in trailer_session_refs(c.message):
                refs.setdefault(ref, c.sha)
    if not refs:
        return []
    found = await reader.sessions_by_external_id(sorted(refs))
    out: list[SessionLink] = []
    for ref, sha in refs.items():
        owners = {u for u in (ctx.author_user_id, log[sha].user_id if sha in log else None) if u}
        hits = [m for m in found.get(ref, []) if m.user_id in owners]
        if len(hits) == 1:  # ambiguous (same id under two tools of one user): not guessed
            out.append(SessionLink(hits[0].id, "commit", "high", f"trailer:{sha[:12]}"))
    return out


async def _commit_log_links(
    reader: TelemetryReader,
    log: Mapping[str, CommitLogRow],
    shas: Sequence[str],
    author: str | None = None,
) -> list[SessionLink]:
    rows = [log[s] for s in shas if s in log and log[s].session_id]
    if author is not None:  # a report by someone else is not evidence for the author's PR
        rows = [r for r in rows if r.user_id == author]
    rows = [r for r in rows if r.tool not in NON_AGENT_TOOLS]
    if not rows:
        return []
    keys = sorted({(r.user_id, r.tool, r.session_id or "") for r in rows}, key=str)
    found = await reader.sessions_by_external(keys)
    out: list[SessionLink] = []
    for r in rows:
        m = found.get((r.user_id, r.tool, r.session_id or ""))
        if m is not None:
            out.append(SessionLink(m.id, "commit", "high", f"commit_log:{r.sha[:12]}"))
    return out


async def _sha_output_links(
    reader: TelemetryReader,
    repo: str,
    all_shas: Sequence[str],
    scope: Sequence[str],
    author: str | None = None,
) -> list[SessionLink]:
    """Sightings whose short SHA is unique among ``all_shas`` (every PR commit) and names a
    commit in ``scope`` — uniqueness is never judged against the narrowed scope."""
    if not scope or author is None:  # fail closed without a verified PR author
        return []
    sightings = await reader.session_commit_sightings(repo, prefix_keys(scope))
    matched = match_prefixes({short for _, short in sightings}, all_shas)
    wanted = set(scope)
    # printed output is uploaded by its session's owner only; keep the author's
    metas = await reader.sessions(sorted({sid for sid, _ in sightings}))
    sightings = [
        (sid, sh) for sid, sh in sightings if sid in metas and metas[sid].user_id == author
    ]
    return [
        SessionLink(sid, "commit", "high", f"sha_output:{matched[short][:12]}")
        for sid, short in sightings
        if short in matched and matched[short] in wanted
    ]


async def _fuzzy_links(
    reader: TelemetryReader,
    repo: str,
    ctx: PrContext,
    log: Mapping[str, CommitLogRow],
    before: datetime | None,
) -> list[SessionLink]:
    out: list[SessionLink] = []
    seen: set[str] = set()
    for c in ctx.commits:
        if before is not None and c.committed_at is not None and c.committed_at > before:
            continue
        row = log.get(c.sha)
        if row is not None:
            if row.tool == "human":
                continue  # the hook saw it made by hand: no session to find
            user, cwd, at = row.user_id, row.cwd, row.committed_at or c.committed_at
        else:
            user, cwd, at = ctx.author_user_id, None, c.committed_at
        if not user or at is None:
            continue
        for m in await reader.sessions_near(user, repo, cwd, at, FUZZY_WINDOW):
            if m.id not in seen:
                seen.add(m.id)
                out.append(SessionLink(m.id, "commit", "medium", f"fuzzy:{c.sha[:12]}"))
    return out


async def resolve(
    reader: TelemetryReader,
    repo_full_name: str,
    pr_number: int,
    *,
    before: datetime | None = None,
    max_roots: int = MAX_ROOTS,
    context: PrContext | None = None,
) -> Resolution | None:
    """Originating sessions of a PR; with ``before``, only those steered before that time.

    ``context`` enables the commit rules (trailer, commit log, SHA in output, fuzzy) and,
    with ``context.line_sha``, line-level attribution.
    """
    repo = repo_full_name.lower()
    owner, _, name = repo.partition("/")
    kw: dict[str, Any] = {"before": before, "max_roots": max_roots}
    log: Mapping[str, CommitLogRow] = {}
    if context is not None and context.commits:
        all_shas = context.shas
        # Commits made after the comment cannot have produced the commented code.
        prior = [
            c.sha
            for c in context.commits
            if before is None or c.committed_at is None or c.committed_at <= before
        ]
        author = context.author_user_id
        log = trusted_log(await reader.commit_log(repo, all_shas, author), author)
        scopes: list[tuple[str, list[str]]] = []
        line_sha = context.line_sha if context.line_sha in prior else None
        if line_sha:
            scopes.append(("@line", [line_sha]))
        scopes.append(("", prior))
        for suffix, scope in scopes:
            for rule, links in (
                ("trailer", await _trailer_links(reader, context, log, scope)),
                (
                    "commit_log",
                    await _commit_log_links(reader, log, scope, context.author_user_id),
                ),
                (
                    "sha_output",
                    await _sha_output_links(reader, repo, all_shas, scope, author),
                ),
            ):
                res = await _try_rule(reader, rule + suffix, links, fixed_confidence="high", **kw)
                if res is not None:
                    return res
            if suffix and line_sha in log and log[line_sha].tool == "human":
                # The hook saw the commented line's commit made by hand and nothing stronger
                # (a trailer) says otherwise: no other commit's session wrote this line.
                return None

    links = await reader.links_for_pr(owner, name, pr_number)
    rules: list[tuple[str, list[SessionLink], str | None]] = [
        (
            "created_pr",
            [lk for lk in links if lk.confidence == "high" and lk.evidence in CREATE_EVIDENCE],
            "high",
        ),
        (
            "tried_create_pr",
            [lk for lk in links if lk.confidence == "high" and lk.evidence in EXISTING_PR_EVIDENCE],
            None,
        ),
        ("head_branch", [lk for lk in links if lk.source == "branch"], None),
    ]
    for rule, chosen, fixed in rules:
        res = await _try_rule(reader, rule, chosen, fixed_confidence=fixed, **kw)
        if res is not None:
            return res

    if context is not None and context.commits:
        fuzzy = await _fuzzy_links(reader, repo, context, log, before)
        return await _try_rule(reader, "fuzzy", fuzzy, fixed_confidence="medium", **kw)
    return None


async def explain_unattributed(
    reader: TelemetryReader, repo_full_name: str, context: PrContext | None
) -> str:
    """Why :func:`resolve` found no session (one of ``UNATTRIBUTED_REASONS``)."""
    ctx = context or PrContext()
    log = (
        await reader.commit_log(repo_full_name.lower(), ctx.shas, ctx.author_user_id)
        if ctx.commits
        else {}
    )
    log = trusted_log(log, ctx.author_user_id)
    has_telemetry = bool(ctx.author_user_id) and await reader.user_has_sessions(
        ctx.author_user_id or ""
    )
    return unattributed_reason(ctx, log, author_has_telemetry=has_telemetry)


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


#: Assistant text shorter than this is chatter ("Done.", "Let me check."), not a summary.
MIN_SUMMARY_CHARS = 80
#: Assistant events read per session when looking for the plan / final summary.
MAX_ASSISTANT_ROWS = 60
_TEXT_BLOCKS = frozenset({"text", "output_text"})
_PLAN_TOOLS = frozenset({"ExitPlanMode", "exit_plan_mode"})


def _assistant_parts(payload: Mapping[str, Any]) -> tuple[str, str | None]:
    """``(text, plan)`` of one assistant event: text blocks only (no tool I/O, no thinking),
    plus the ``plan`` argument of a plan-mode exit tool call when present."""
    inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
    texts: list[str] = []
    plan: str | None = None
    # Flat tool_call fallback shape: {"tool"|"name": "ExitPlanMode", "args"|"input": {...}}.
    if (payload.get("tool") or payload.get("name")) in _PLAN_TOOLS:
        args = payload.get("args") or payload.get("input") or {}
        arg = args.get("plan") if isinstance(args, dict) else None
        if isinstance(arg, str) and arg.strip():
            return "", arg
    for candidate in (payload.get("message"), inner, inner.get("message"), payload.get("content")):
        content = candidate.get("content") if isinstance(candidate, dict) else candidate
        if isinstance(content, str) and candidate is not inner:
            texts.append(content)
            continue
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind in _TEXT_BLOCKS and isinstance(block.get("text"), str):
                texts.append(block["text"])
            elif kind == "tool_use" and block.get("name") in _PLAN_TOOLS:
                arg = (block.get("input") or {}).get("plan")
                if isinstance(arg, str) and arg.strip():
                    plan = arg
        if texts or plan:
            break
    return "\n".join(t.strip() for t in texts if t.strip()), plan


def assistant_summary_from_rows(
    rows: Iterable[Mapping[str, Any]], max_messages: int = 3
) -> list[str]:
    """``(occurred_at, payload)`` assistant rows (any order) → the latest plan (if any)
    followed by the last ``max_messages`` substantial assistant texts, oldest first."""
    ordered = sorted(rows, key=lambda r: r["occurred_at"])
    plan: str | None = None
    texts: list[str] = []
    for r in ordered:
        payload = _json(r["payload"])
        if not isinstance(payload, dict):
            continue
        text, p = _assistant_parts(payload)
        if p:
            plan = p
        if len(text) >= MIN_SUMMARY_CHARS and text not in texts:
            texts.append(text)
    out = [f"Plan:\n{plan.strip()}"] if plan else []
    return out + texts[-max_messages:]


_SESSION_COLS = (
    "s.id::text AS id, s.user_id, s.tool, s.external_session_id, s.kind, s.family_id, "
    "s.parent_external_id, s.last_event_at, f.session_class, s.started_at "
    "FROM telemetry_sessions s "
    "LEFT JOIN telemetry_fact_productivity_sessions f ON f.session_id = s.id "
)


def _session_in_repo(param: str) -> str:
    """SQL: session ``s`` is in repo ``param`` (lower ``owner/name``).

    ``telemetry_sessions.repo_owner`` is often NULL (the cwd heuristic names the repo but
    not its owner; owners are resolved at read time), so a NULL / empty owner matches on
    the name alone.
    """
    return (
        f"(lower(s.repo_name) = split_part({param}, '/', 2) AND (coalesce(s.repo_owner, '') = '' "
        f"OR lower(s.repo_owner) = split_part({param}, '/', 1)))"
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

    async def assistant_texts(
        self, session_ids: Sequence[str], before: datetime | None
    ) -> list[str]:
        """Plan + final assistant summary of ``session_ids`` sent before ``before``."""
        if not session_ids:
            return []
        rows = await self._conn.fetch(
            "SELECT occurred_at, payload FROM telemetry_events "
            "WHERE session_id = ANY($1::uuid[]) AND type IN ('assistant_message', 'tool_call') "
            "AND ($2::timestamptz IS NULL OR occurred_at <= $2) "
            "ORDER BY occurred_at DESC LIMIT $3",
            list(session_ids),
            before,
            MAX_ASSISTANT_ROWS,
        )
        # The plan is fetched on its own: a long tail of tool events must not push it out.
        plans = await self._conn.fetch(
            "SELECT occurred_at, payload FROM telemetry_events "
            "WHERE session_id = ANY($1::uuid[]) AND type IN ('assistant_message', 'tool_call') "
            "AND ($2::timestamptz IS NULL OR occurred_at <= $2) "
            # An actual plan-tool call with a plan argument, not any mention of the name.
            'AND jsonb_path_exists(payload, \'$.** ? ((@.name == "ExitPlanMode" '
            '|| @.name == "exit_plan_mode" || @.tool == "ExitPlanMode" '
            '|| @.tool == "exit_plan_mode") && (exists(@.input.plan) '
            "|| exists(@.args.plan)))') "
            "ORDER BY occurred_at DESC LIMIT 3",
            list(session_ids),
            before,
        )
        return assistant_summary_from_rows([*plans, *rows])

    async def commit_log(
        self, repo: str, shas: Sequence[str], user_id: str | None = None
    ) -> dict[str, CommitLogRow]:
        """One report per SHA: ``user_id``'s when given, else the earliest received."""
        if not shas:
            return {}
        rows = await self._conn.fetch(
            "SELECT DISTINCT ON (sha) sha, user_id, tool, session_id, cwd, branch, committed_at "
            "FROM telemetry_commits WHERE repo = $1 AND sha = ANY($2::text[]) "
            "AND ($3::text IS NULL OR user_id = $3) ORDER BY sha, received_at",
            repo,
            [s.lower() for s in shas],
            user_id,
        )
        return {r["sha"]: CommitLogRow(**dict(r)) for r in rows}

    async def session_commit_sightings(
        self, repo: str, prefixes: Sequence[str]
    ) -> list[tuple[str, str]]:
        """``(session_id, short_sha)`` sightings in ``repo`` whose 7-char prefix is wanted.

        A sighting whose repo was not resolved counts only when its session's own repo is
        ``repo``: an abbreviated SHA is never matched across repositories.
        """
        if not prefixes:
            return []
        rows = await self._conn.fetch(
            "SELECT sc.session_id::text AS sid, sc.short_sha "
            "FROM telemetry_session_commits sc "
            "JOIN telemetry_sessions s ON s.id = sc.session_id "
            "WHERE left(sc.short_sha, 7) = ANY($2::text[]) "
            "AND (sc.repo_full_name = $1 "
            f"OR (sc.repo_full_name = '' AND {_session_in_repo('$1')})) "
            "ORDER BY sc.first_seen_at",
            repo,
            list(prefixes),
        )
        return [(r["sid"], r["short_sha"]) for r in rows]

    async def sessions_by_external_id(
        self, external_ids: Sequence[str]
    ) -> dict[str, list[SessionMeta]]:
        if not external_ids:
            return {}
        rows = await self._conn.fetch(
            f"SELECT {_SESSION_COLS}WHERE s.external_session_id = ANY($1::text[]) "
            "ORDER BY s.started_at",
            list(external_ids),
        )
        out: dict[str, list[SessionMeta]] = {}
        for r in rows:
            out.setdefault(r["external_session_id"], []).append(_meta(r))
        return out

    async def sessions_near(
        self, user_id: str, repo: str, cwd: str | None, at: datetime, window: timedelta
    ) -> list[SessionMeta]:
        """``user_id``'s sessions in ``repo`` (or at/above ``cwd``) active in ``window`` before
        ``at``."""
        rows = await self._conn.fetch(
            f"SELECT {_SESSION_COLS}WHERE s.user_id = $1 AND s.started_at <= $3 "
            "AND s.last_event_at >= $3 - $4::interval "
            f"AND ({_session_in_repo('$2')} "
            "OR ($5::text IS NOT NULL AND s.cwd IS NOT NULL AND s.cwd <> '' "
            "AND ($5 = s.cwd OR left($5, length(s.cwd) + 1) = s.cwd || '/'))) "
            "ORDER BY s.last_event_at DESC LIMIT $6",
            user_id,
            repo,
            at,
            window,
            cwd,
            MAX_FUZZY_SESSIONS,
        )
        return [_meta(r) for r in rows]

    async def user_has_sessions(self, user_id: str) -> bool:
        return bool(
            await self._conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM telemetry_sessions WHERE user_id = $1)", user_id
            )
        )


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
        self._commit_log: dict[tuple[Any, ...], dict[str, CommitLogRow]] = {}
        self._sightings: dict[tuple[str, tuple[str, ...]], list[tuple[str, str]]] = {}
        self._by_ext_id: dict[str, list[SessionMeta]] = {}
        self._near: dict[tuple[Any, ...], list[SessionMeta]] = {}
        self._has_sessions: dict[str, bool] = {}
        self._assistant: dict[tuple[Any, ...], list[str]] = {}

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

    async def commit_log(
        self, repo: str, shas: Sequence[str], user_id: str | None = None
    ) -> dict[str, CommitLogRow]:
        key = (repo, tuple(sorted(shas)), user_id)
        if key not in self._commit_log:
            self._commit_log[key] = await self._inner.commit_log(repo, shas, user_id)
        return self._commit_log[key]

    async def session_commit_sightings(
        self, repo: str, prefixes: Sequence[str]
    ) -> list[tuple[str, str]]:
        key = (repo, tuple(sorted(prefixes)))
        if key not in self._sightings:
            self._sightings[key] = await self._inner.session_commit_sightings(repo, prefixes)
        return self._sightings[key]

    async def sessions_by_external_id(
        self, external_ids: Sequence[str]
    ) -> dict[str, list[SessionMeta]]:
        missing = [e for e in external_ids if e not in self._by_ext_id]
        if missing:
            found = await self._inner.sessions_by_external_id(missing)
            for e in missing:
                self._by_ext_id[e] = found.get(e, [])
        return {e: self._by_ext_id[e] for e in external_ids if self._by_ext_id.get(e)}

    async def sessions_near(
        self, user_id: str, repo: str, cwd: str | None, at: datetime, window: timedelta
    ) -> list[SessionMeta]:
        key = (user_id, repo, cwd, at, window)
        if key not in self._near:
            self._near[key] = await self._inner.sessions_near(user_id, repo, cwd, at, window)
        return self._near[key]

    async def user_has_sessions(self, user_id: str) -> bool:
        if user_id not in self._has_sessions:
            self._has_sessions[user_id] = await self._inner.user_has_sessions(user_id)
        return self._has_sessions[user_id]

    async def assistant_texts(
        self, session_ids: Sequence[str], before: datetime | None
    ) -> list[str]:
        key = (tuple(sorted(session_ids)), before)
        if key not in self._assistant:
            fn = getattr(self._inner, "assistant_texts", None)
            self._assistant[key] = list(await fn(session_ids, before)) if fn else []
        return self._assistant[key]
