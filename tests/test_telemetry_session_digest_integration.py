"""Integration tests for session-family digests (telemetry migration 025).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head. Seeds raw sessions shaped like the daemon's
uploads, projects them into L1 (:mod:`neura.telemetry.session_text_derivation`),
then runs the digest drivers with the model mocked: eligibility (human vs
headless, idle, caught up, backoff), family rollup, facts, redaction of the
model's answer, spend accounting, dry runs, re-scrubbing and orphans.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

import neura.telemetry.session_digest_derivation as sdd
from neura.db.repositories import telemetry_session_text_repo as text_repo_module
from neura.db.repositories.telemetry_session_digest_repo import TelemetrySessionDigestRepository
from neura.db.repositories.telemetry_session_text_repo import (
    FamilySearchFilters,
    TelemetrySessionTextRepository,
)
from neura.telemetry.gateway_chat import CAUSE_EXHAUSTED, ChatResult, GatewayChatError
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import PROMPT_VERSION
from neura.telemetry.session_text_derivation import run_backfill as project_all
from tests.test_telemetry_repo import _DatabasePoolAdapter
from tests.test_telemetry_session_text_integration import (
    GHP,
    USER,
    _Seeder,
    c_assistant,
    c_user,
    m,
    x_msg,
)

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

BUDGET = 10_000_000


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_productivity_state, "
            "telemetry_session_edges CASCADE"
        )
        yield c
    finally:
        await c.close()


def answer(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "title": "Fix the stale alembic head in neura",
        "goal": "Get the telemetry migrations applying again.",
        "outcome": "shipped",
        "summary": "The agent found a stale head and fixed it.",
        "decisions": [
            {
                "what": "Rebase the migration",
                "why": "because two heads diverged",
                "alternatives_rejected": ["merge revision"],
            }
        ],
        "dead_ends": [{"tried": "alembic stamp", "why_failed": "hid the real head"}],
        "gotchas": [
            {"symptom": "Multiple head revisions", "cause": "parallel branches", "fix": "rebase"}
        ],
        "follow_ups": ["Add a CI check for single heads"],
    }
    base.update(overrides)
    return base


class FakeClient:
    """Stands in for :class:`GatewayChatClient`: canned answers, recorded prompts."""

    model = "test/model"

    def __init__(self, *answers: Any, usage: tuple[int, int] = (1000, 200)) -> None:
        self.answers = list(answers) or [answer()]
        self.usage = usage
        self.calls: list[dict[str, Any]] = []

    async def complete_json(self, **kwargs: Any) -> ChatResult:
        self.calls.append(kwargs)
        item = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(item, BaseException):
            raise item
        content = item if isinstance(item, str) else json.dumps(item)
        return ChatResult(content, *self.usage, model="provider/model-v1")


def agent_ext() -> str:
    """A subagent transcript's id: its hex ``agentId``, never a UUID.

    L1 reads a UUID-named Claude session as a main session (its prompts a
    person's) even when it names a parent, so a subagent seeded with a UUID
    would lose its sidechain text.
    """
    return uuid.uuid4().hex[:17]


async def human_family(seed: _Seeder, *, prompt: str = "Fix the alembic head") -> tuple[str, str]:
    """A human Claude root with one subagent, idle since 2026-09-20."""
    root_ext = str(uuid.uuid4())
    root = await seed.session(ext=root_ext)
    child = await seed.session(ext=agent_ext(), parent=root_ext, family=root_ext)
    await seed.event(root, "user_message", m(0), c_user(prompt))
    await seed.event(root, "assistant_message", m(1), c_assistant("Spawning a reviewer."))
    await seed.event(
        child,
        "user_message",
        m(2),
        c_user("You are a reviewer. Check the migration chain.", isSidechain=True, agentId="a1"),
    )
    await seed.event(
        child, "assistant_message", m(3), c_assistant("Two heads diverged.", isSidechain=True)
    )
    await seed.event(
        root, "assistant_message", m(4), c_assistant("Fixed it because heads diverged.")
    )
    return root, child


async def run(conn: asyncpg.Connection, client: Any, **kw: Any) -> dict[str, Any]:
    kw.setdefault("idle_minutes", 120)
    kw.setdefault("budget_tokens", BUDGET)
    return await sdd.run_incremental(conn, client, **kw)


async def digest(conn: asyncpg.Connection, root: str) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "SELECT * FROM telemetry_session_digests WHERE family_root_session_id = $1::uuid", root
    )


async def test_digests_a_human_family_with_its_subagents(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, child = await human_family(seed)
    await conn.execute(
        "INSERT INTO telemetry_session_prs (session_id, repo_owner, repo_name, pr_number, "
        "source, confidence, first_seen_at) VALUES ($1::uuid, 'abhirupghosh', 'neura', "
        "412, 'url', 'high', $2)",
        child,
        m(3),
    )
    await conn.execute(
        "INSERT INTO telemetry_session_commits (session_id, short_sha, repo_full_name, branch, "
        "first_seen_at) VALUES ($1::uuid, 'abc1234', 'abhirupghosh/neura', "
        "'fix-head', $2)",
        root,
        m(4),
    )
    await project_all(conn)
    client = FakeClient()

    stats = await run(conn, client)

    assert stats["status"] == "completed"
    assert stats["digested"] == 1 and stats["failed"] == 0
    (call,) = client.calls
    # The family is one prompt: the root's prompt and the subagent's brief.
    assert "Human: Fix the alembic head" in call["user"]
    assert "Agent brief (subagent): You are a reviewer." in call["user"]
    assert "abhirupghosh/neura#412 (high)" in call["user"]
    row = await digest(conn, root)
    assert row is not None
    assert row["title"] == "Fix the stale alembic head in neura"
    assert row["outcome"] == "shipped"
    assert row["model"] == "provider/model-v1"
    assert row["prompt_version"] == PROMPT_VERSION
    assert row["redaction_version"] == REDACTION_VERSION
    assert row["source_sessions"] == 2 and row["source_units"] == 5
    assert row["source_watermark"] == m(4)
    assert row["user_id"] == USER and row["visibility"] == "team"
    assert (row["input_tokens"], row["output_tokens"]) == (1000, 200)
    artifacts = json.loads(row["artifacts"])
    assert artifacts["prs"] == [
        {
            "repo": "abhirupghosh/neura",
            "number": 412,
            "url": "https://github.com/abhirupghosh/neura/pull/412",
            "confidence": "high",
        }
    ]
    assert artifacts["commits"][0]["sha"] == "abc1234"
    assert json.loads(row["decisions"])[0]["alternatives_rejected"] == ["merge revision"]
    assert "## Gotchas" in row["summary_md"]
    # The weighted tsv answers on the title.
    found = await conn.fetchval(
        "SELECT count(*) FROM telemetry_session_digests "
        "WHERE tsv @@ websearch_to_tsquery('english', 'stale alembic')"
    )
    assert found == 1
    # Spend landed in today's ledger.
    _, spent = await sdd.spent_today(conn)
    assert spent == 1200


async def test_model_output_is_redacted_before_storage(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    leaky = answer(
        gotchas=[{"symptom": f"auth failed with {GHP}", "cause": "expired", "fix": "rotate"}],
        summary=f"Used token {GHP} to push.",
    )
    await run(conn, FakeClient(leaky))

    row = await digest(conn, root)
    assert row is not None
    assert GHP not in row["gotchas"] and GHP not in row["summary_md"]
    assert "[REDACTED:github_token]" in row["summary_md"]
    assert row["redaction_hits"] >= 2


async def test_headless_and_busy_families_are_not_digested(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    # codex exec: its prompt is a script's brief, never a human unit.
    headless = await seed.session(tool="codex", originator="codex_exec")
    await seed.event(headless, "user_message", m(0), x_msg("user", "Review this diff"))
    await seed.event(headless, "assistant_message", m(1), x_msg("assistant", "Looks fine."))
    # A human-looking root the facts class as the Codex auto-approval reviewer.
    guardian, _ = await human_family(seed, prompt="Approve this command?")
    await conn.execute(
        "INSERT INTO telemetry_prompt_quality_sessions (session_id, user_id, tool, "
        "session_class, feature_rule_version) VALUES ($1::uuid, $2, 'claude', "
        "'guardian_review', 'x')",
        guardian,
        USER,
    )
    # Still active: its last event is a minute ago.
    busy, _ = await human_family(seed, prompt="Keep going")
    await conn.execute(
        "UPDATE telemetry_sessions SET last_event_at = now() - interval '1 minute' "
        "WHERE id = $1::uuid",
        busy,
    )
    await project_all(conn)
    client = FakeClient()

    stats = await run(conn, client)

    assert stats["digested"] == 0 and client.calls == []
    # Idle for 10 minutes: past a 5-minute threshold, not a 2-hour one.
    await conn.execute(
        "UPDATE telemetry_sessions SET last_event_at = now() - interval '10 minutes' "
        "WHERE id = $1::uuid",
        busy,
    )
    assert (await run(conn, client))["digested"] == 0
    stats = await run(conn, client, idle_minutes=5)
    assert stats["digested"] == 1
    assert await digest(conn, busy) is not None
    assert await digest(conn, headless) is None and await digest(conn, guardian) is None


async def test_waits_for_the_projection_to_catch_up(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, child = await human_family(seed)
    await project_all(conn)
    # An event the hourly projection has not reached yet.
    await seed.event(child, "assistant_message", m(5), c_assistant("One more finding."))
    client = FakeClient()

    assert (await run(conn, client))["digested"] == 0
    await project_all(conn)
    assert (await run(conn, client))["digested"] == 1


async def test_no_new_text_no_call_new_text_regenerates(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    client = FakeClient(answer(), answer(title="Fix the head and add a CI guard"))
    await run(conn, client)
    first = await digest(conn, root)
    assert first is not None

    # Nothing new: re-running (even a forced re-projection) spends nothing.
    assert (await run(conn, client))["digested"] == 0
    await project_all(conn, rebuild=True)
    assert (await run(conn, client))["digested"] == 0
    assert len(client.calls) == 1

    # The family resumes, then goes idle again: one more digest.
    await seed.event(root, "user_message", m(30), c_user("Also add a CI guard"))
    await project_all(conn)
    stats = await run(conn, client)
    assert stats["digested"] == 1
    second = await digest(conn, root)
    assert second is not None
    assert second["title"] == "Fix the head and add a CI guard"
    assert second["source_units"] == first["source_units"] + 1
    assert second["generated_at"] > first["generated_at"]


async def test_late_subagent_counts_as_new_text(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root_ext = str(uuid.uuid4())
    root = await seed.session(ext=root_ext)
    await seed.event(root, "user_message", m(0), c_user("Investigate the flaky test"))
    await seed.event(root, "assistant_message", m(9), c_assistant("Done."))
    await project_all(conn)
    client = FakeClient()
    await run(conn, client)
    # A subagent whose text is all *older* than the digest's watermark.
    child = await seed.session(ext=agent_ext(), parent=root_ext, family=root_ext)
    await seed.event(
        child, "user_message", m(1), c_user("You are a tester.", isSidechain=True, agentId="b")
    )
    await project_all(conn)

    assert (await run(conn, client))["digested"] == 1
    row = await digest(conn, root)
    assert row is not None and row["source_sessions"] == 2


async def test_failures_back_off_and_record_a_safe_reason(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    err = GatewayChatError("chat request rejected", status=400, error_type="invalid_request")
    client = FakeClient(err)

    stats = await run(conn, client)

    assert stats["failed"] == 1 and stats["digested"] == 0
    st = await conn.fetchrow(
        "SELECT attempts, last_error, next_attempt_at > now() AS later "
        "FROM telemetry_session_digest_state WHERE family_root_session_id = $1::uuid",
        root,
    )
    assert st["attempts"] == 1 and st["later"] is True
    assert st["last_error"] == "chat request rejected status=400 type=invalid_request"
    # Backing off: the next run does not call the model for it.
    await run(conn, client)
    assert len(client.calls) == 1

    # Once due, a success clears the failure row.
    await conn.execute(
        "UPDATE telemetry_session_digest_state SET next_attempt_at = now() - interval '1 second'"
    )
    client.answers = [answer()]
    assert (await run(conn, client))["digested"] == 1
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_digest_state") == 0


async def test_unusable_answer_is_a_failure_and_its_tokens_count(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    client = FakeClient("I could not do that. secret: " + GHP, usage=(900, 50))

    stats = await run(conn, client)

    assert stats["failed"] == 1
    assert await digest(conn, root) is None
    reason = await conn.fetchval("SELECT last_error FROM telemetry_session_digest_state")
    assert reason == "digest answer is not JSON"
    assert (await sdd.spent_today(conn))[1] == 950


async def test_token_budget_stops_before_the_call(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await human_family(seed)
    await project_all(conn)
    client = FakeClient()

    stats = await run(conn, client, budget_tokens=100)

    assert stats["status"] == "budget_exhausted"
    assert client.calls == [] and stats["digested"] == 0
    # Spend already recorded today counts against the cap.
    await sdd.add_spend(conn, BUDGET)
    assert (await run(conn, client))["status"] == "budget_exhausted"


async def test_a_gateway_outage_stops_the_run_without_charging_families(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    for i in range(sdd.CONCURRENCY + 2):
        await human_family(seed, prompt=f"Family {i}")
    await project_all(conn)
    err = GatewayChatError("chat request rejected", status=401, error_type="invalid_api_key")
    err.gateway_unavailable = True
    client = FakeClient(err)

    stats = await run(conn, client)

    assert stats["status"] == "gateway_unavailable"
    assert stats["gateway_error"] == "chat request rejected status=401 type=invalid_api_key"
    assert stats["failed"] == 0 and stats["deferred"] == sdd.CONCURRENCY
    # One batch, then the run stopped: no request storm against a failing gateway.
    assert len(client.calls) == sdd.CONCURRENCY
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_digest_state") == 0
    # The reservation was settled back down: nothing was billed.
    assert (await sdd.spent_today(conn))[1] == 0
    # Once the gateway answers again every family is digested.
    client.answers = [answer()]
    assert (await run(conn, client))["digested"] == sdd.CONCURRENCY + 2


async def test_new_activity_requalifies_a_family_the_job_gave_up_on(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    await conn.execute(
        "INSERT INTO telemetry_session_digest_state (family_root_session_id, attempts, "
        "last_error, last_attempt_at, next_attempt_at) "
        "VALUES ($1::uuid, $2, 'x', now(), now() - interval '1 day')",
        root,
        sdd.MAX_ATTEMPTS,
    )
    client = FakeClient()
    assert (await run(conn, client))["digested"] == 0
    # Activity after the last attempt: the family's text changed, try again.
    await seed.event(root, "user_message", m(30), c_user("One more thing"))
    await project_all(conn)
    await conn.execute("UPDATE telemetry_session_digest_state SET last_attempt_at = $1", m(10))
    assert (await run(conn, client))["digested"] == 1


async def test_backfill_pages_through_every_candidate(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sdd, "CANDIDATE_PAGE", 1)
    seed = _Seeder(conn)
    roots = {(await human_family(seed, prompt=f"Family {i}"))[0] for i in range(3)}
    await project_all(conn)
    client = FakeClient()

    stats = await sdd.run_backfill(conn, client, idle_minutes=120, budget_tokens=BUDGET)

    assert stats["digested"] == 3 and stats["limited"] is False
    assert len(client.calls) == 3
    digested = await conn.fetch(
        "SELECT family_root_session_id::text AS root FROM telemetry_session_digests"
    )
    assert {r["root"] for r in digested} == roots


async def test_backfill_dry_run_writes_nothing(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await human_family(seed)
    await human_family(seed, prompt="Second family")
    await project_all(conn)

    stats = await sdd.run_backfill(conn, None, idle_minutes=120, budget_tokens=BUDGET, dry_run=True)

    assert stats["mode"] == "dry_run" and stats["planned"] == 2
    assert stats["estimated_tokens"] > 0 and stats["digested"] == 0
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_digests") == 0
    assert (await sdd.spent_today(conn))[1] == 0

    client = FakeClient()
    stats = await sdd.run_backfill(conn, client, idle_minutes=120, budget_tokens=BUDGET, limit=1)
    assert stats["digested"] == 1 and stats["limited"] is True
    stats = await sdd.run_backfill(conn, client, idle_minutes=120, budget_tokens=BUDGET)
    assert stats["digested"] == 1 and stats["limited"] is False
    assert len(client.calls) == 2


async def test_rescrub_and_orphans(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, child = await human_family(seed)
    other, _ = await human_family(seed, prompt="Another family")
    await project_all(conn)
    await run(conn, FakeClient())
    # A digest stored under an older redactor, holding what the current one removes.
    await conn.execute(
        "UPDATE telemetry_session_digests SET redaction_version = '0', title = $2, "
        "gotchas = $3::jsonb WHERE family_root_session_id = $1::uuid",
        root,
        f"Leaked {GHP}",
        json.dumps([{"symptom": GHP, "cause": "", "fix": ""}]),
    )
    # The other family's root became somebody's child.
    await conn.execute(
        "UPDATE telemetry_session_text_state SET family_root_session_id = $2::uuid "
        "WHERE session_id = $1::uuid",
        other,
        root,
    )

    stats = await run(conn, FakeClient())

    assert stats["rescrubbed"] == 1 and stats["orphaned_deleted"] == 1
    row = await digest(conn, root)
    assert row is not None
    assert row["redaction_version"] == REDACTION_VERSION
    assert GHP not in row["title"] and GHP not in row["gotchas"]
    assert await digest(conn, other) is None


async def test_large_family_keeps_head_and_tail(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from neura.telemetry import session_family_read

    monkeypatch.setattr(session_family_read, "MAX_FAMILY_UNITS", 4)
    seed = _Seeder(conn)
    root = await seed.session()
    start: datetime = m(0)
    for i in range(10):
        await seed.event(root, "user_message", start + timedelta(minutes=i), c_user(f"step {i}"))
    await project_all(conn)
    family = await sdd.load_family(conn, root)

    assert family is not None
    assert [u.text for u in family.units] == ["step 0", "step 1", "step 8", "step 9"]
    assert family.source_units == 10
    # The six never read are marked where they were, not joined over.
    assert (family.unloaded, family.unloaded_at) == (6, 2)
    lines = sdd.prepare(family).user.splitlines()
    gap = lines.index("[… 6 messages omitted …]")
    assert lines[gap - 1].endswith("step 1") and lines[gap + 1].endswith("step 8")


# ---------------------------------------------------------------- reads


@pytest_asyncio.fixture
async def repos(
    conn: asyncpg.Connection,
) -> AsyncIterator[tuple[TelemetrySessionTextRepository, TelemetrySessionDigestRepository]]:
    """The real search / digest repositories on a pool over the same database."""
    assert _DSN is not None
    text_repo_module._coverage_cache.clear()
    pool = await asyncpg.create_pool(
        dsn=_DSN.replace("postgresql+asyncpg://", "postgresql://", 1), min_size=1, max_size=2
    )
    adapter = _DatabasePoolAdapter(pool)
    try:
        yield (
            TelemetrySessionTextRepository(adapter),  # type: ignore[arg-type]
            TelemetrySessionDigestRepository(adapter),  # type: ignore[arg-type]
        )
    finally:
        await pool.close()
        text_repo_module._coverage_cache.clear()


async def test_search_ranks_families_with_their_digest(
    conn: asyncpg.Connection, repos: tuple[Any, Any]
) -> None:
    text_repo, _ = repos
    seed = _Seeder(conn)
    plain, _ = await human_family(seed, prompt="Fix the alembic head on staging")
    digested, _ = await human_family(seed, prompt="Fix the alembic head on prod")
    concept, _ = await human_family(seed, prompt="Speed up the nightly job")
    await project_all(conn)
    await run(conn, FakeClient(), max_digests=3)
    # Pin each family's digest: one names the query, one a concept no
    # transcript used, the third has none.
    for root, title in (
        (digested, "Repair the alembic head after a branch merge"),
        (concept, "Rebuild the telemetry flywheel cache"),
    ):
        await conn.execute(
            "UPDATE telemetry_session_digests SET title = $2, goal = '', summary_md = $2 "
            "WHERE family_root_session_id = $1::uuid",
            root,
            title,
        )
    await conn.execute(
        "DELETE FROM telemetry_session_digests WHERE family_root_session_id = $1::uuid", plain
    )
    alembic_digest, flywheel = digested, concept

    found = await text_repo.search_families(query="alembic head")

    assert found.scan == "complete"
    ids = [h.family_root_session_id for h in found.hits]
    # Units match in every alembic family; the one whose digest also
    # matches ranks first and is labelled by it.
    assert ids[0] == alembic_digest
    top = found.hits[0]
    assert top.digest is not None and top.digest.matched
    assert top.digest.title == "Repair the alembic head after a branch merge"
    assert top.digest.highlights and top.matches

    # A concept only the digest names: a hit with no unit matches.
    found = await text_repo.search_families(query="flywheel")
    (hit,) = found.hits
    assert hit.family_root_session_id == flywheel
    assert hit.matches == [] and hit.match_count == 0
    assert hit.digest is not None and hit.digest.matched and "flywheel" in hit.digest.snippet
    assert found.total == 1

    # A speaker facet leaves digests out; an owner facet applies to them.
    assert (
        await text_repo.search_families(
            query="flywheel", filters=FamilySearchFilters(speakers=("human",))
        )
    ).hits == []
    assert (
        await text_repo.search_families(
            query="flywheel", filters=FamilySearchFilters(user_id="somebody-else")
        )
    ).hits == []
    assert (
        len(
            (
                await text_repo.search_families(
                    query="flywheel", filters=FamilySearchFilters(user_id=USER)
                )
            ).hits
        )
        == 1
    )

    # Every digest-side facet filters the digest-only hit: excluded, then included.
    for excluding, including in (
        (
            FamilySearchFilters(repo_name="other-repo"),
            FamilySearchFilters(repo_name="neura"),
        ),
        (FamilySearchFilters(branch="dev"), FamilySearchFilters(branch="main")),
        (FamilySearchFilters(tool="codex"), FamilySearchFilters(tool="claude")),
        # since: on the family's last activity (T0 + 1 h, its sessions' last event).
        (FamilySearchFilters(since=m(120)), FamilySearchFilters(since=m(0))),
        # until (exclusive): on the family's start (its first unit, T0).
        (FamilySearchFilters(until=m(0)), FamilySearchFilters(until=m(1))),
    ):
        text_repo_module._coverage_cache.clear()
        assert (await text_repo.search_families(query="flywheel", filters=excluding)).hits == [], (
            excluding
        )
        text_repo_module._coverage_cache.clear()
        hits = (await text_repo.search_families(query="flywheel", filters=including)).hits
        assert [h.family_root_session_id for h in hits] == [flywheel], including

    # A digest under an older redactor is not matched until re-scrubbed.
    await conn.execute(
        "UPDATE telemetry_session_digests SET redaction_version = '0', title = title || ' ' || $1",
        GHP,
    )
    text_repo_module._coverage_cache.clear()
    missed = await text_repo.search_families(query="flywheel")
    # Not a clean miss: the skipped digests are a coverage gap until re-scrubbed.
    assert missed.hits == [] and missed.scan == "partial" and missed.stale_digests > 0
    # The alembic families still match through their units, and none is
    # matched by a stale digest — it may still label its hit, re-redacted.
    stale = await text_repo.search_families(query="alembic head")
    stale_ids = {h.family_root_session_id for h in stale.hits}
    assert {plain, alembic_digest} <= stale_ids and concept not in stale_ids
    assert all(h.digest is None or not h.digest.matched for h in stale.hits)
    labelled = next(h for h in stale.hits if h.family_root_session_id == alembic_digest)
    assert labelled.digest is not None
    assert labelled.digest.title.startswith("Repair the alembic head after a branch merge")
    assert GHP not in labelled.digest.title and "[REDACTED:" in labelled.digest.title


async def test_digest_matches_past_the_cap_report_a_capped_search(
    conn: asyncpg.Connection, repos: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    text_repo, _ = repos
    seed = _Seeder(conn)
    for i in range(3):
        await human_family(seed, prompt=f"Speed up job {i}")
    await project_all(conn)
    await run(conn, FakeClient(answer(title="Rebuild the telemetry flywheel cache")))
    monkeypatch.setattr(text_repo_module, "MAX_RANKED_CANDIDATES", 2)
    found = await text_repo.search_families(query="flywheel")
    assert (found.scan, found.capped) == ("partial", True)
    monkeypatch.setattr(text_repo_module, "MAX_RANKED_CANDIDATES", 3)
    text_repo_module._coverage_cache.clear()
    found = await text_repo.search_families(query="flywheel")
    assert (found.scan, found.capped, len(found.hits)) == ("complete", False, 3)


async def test_digest_repo_resolves_members_and_titles(
    conn: asyncpg.Connection, repos: tuple[Any, Any]
) -> None:
    _, digest_repo = repos
    seed = _Seeder(conn)
    root, child = await human_family(seed)
    lonely = await seed.session()
    await project_all(conn)
    await run(conn, FakeClient(answer(gotchas=[{"symptom": "s", "cause": "c", "fix": "f"}])))

    by_child = await digest_repo.get_for_session(child)
    assert by_child is not None
    assert by_child["family_root_session_id"] == root
    assert by_child["gotchas"] == [{"symptom": "s", "cause": "c", "fix": "f"}]
    assert by_child["artifacts"]["prs"] == []
    assert await digest_repo.get_for_session(lonely) is None
    assert await digest_repo.titles_for([root, child, lonely]) == {
        root: {"title": "Fix the stale alembic head in neura", "outcome": "shipped"}
    }

    # Read-time redaction of a row the re-scrub has not reached.
    await conn.execute(
        "UPDATE telemetry_session_digests SET redaction_version = '0', title = $1",
        f"Rotated {GHP}",
    )
    stale = await digest_repo.get_for_session(root)
    assert stale is not None and GHP not in stale["title"]
    assert GHP not in (await digest_repo.titles_for([root]))[root]["title"]


async def test_a_failed_write_backs_the_family_off_and_the_run_goes_on(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    first, _ = await human_family(seed, prompt="First family")
    second, _ = await human_family(seed, prompt="Second family")
    await project_all(conn)
    real_store = sdd.store_digest
    calls: list[str] = []

    async def flaky_store(c: Any, generated: Any) -> int:
        calls.append(generated.family.root_id)
        if len(calls) == 1:
            raise asyncpg.LockNotAvailableError("lock timeout")
        return await real_store(c, generated)

    monkeypatch.setattr(sdd, "store_digest", flaky_store)

    stats = await run(conn, FakeClient())

    assert (stats["digested"], stats["failed"]) == (1, 1)
    failed_root = calls[0]
    reason = await conn.fetchval(
        "SELECT last_error FROM telemetry_session_digest_state "
        "WHERE family_root_session_id = $1::uuid",
        failed_root,
    )
    assert reason == "store failed: LockNotAvailableError"
    assert {first, second} == set(calls)


async def test_backfill_retry_failed_reaches_families_the_job_gave_up_on(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    await conn.execute(
        "INSERT INTO telemetry_session_digest_state (family_root_session_id, attempts, "
        "last_error, next_attempt_at) VALUES ($1::uuid, $2, 'x', now() + interval '1 day')",
        root,
        sdd.MAX_ATTEMPTS,
    )
    client = FakeClient()
    assert (await run(conn, client))["digested"] == 0
    stats = await sdd.run_backfill(
        conn, client, idle_minutes=120, budget_tokens=BUDGET, retry_failed=True
    )
    assert stats["digested"] == 1
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_digest_state") == 0


async def test_epoch_stamped_sessions_are_judged_by_their_text(conn: asyncpg.Connection) -> None:
    """``last_event_at`` at the epoch placeholder must not make a live family look idle."""
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await conn.execute(
        "UPDATE telemetry_sessions SET last_event_at = '1970-01-01T00:00:00Z' WHERE id = $1::uuid",
        root,
    )
    await seed.event(root, "user_message", datetime.now(UTC), c_user("still going"))
    await project_all(conn)
    client = FakeClient()
    assert (await run(conn, client))["digested"] == 0
    assert client.calls == []


async def test_cut_question_previews_lose_their_partial_token(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    cut = ("Use this key " + GHP)[: sdd.QUESTION_PREVIEW_CHARS]
    cut = cut + "x" * (sdd.QUESTION_PREVIEW_CHARS - len(cut))
    await conn.execute(
        "INSERT INTO telemetry_fact_agent_questions (session_id, source_event_id, user_id, "
        "occurred_at, tool, tool_name, is_plan_approval, in_subagent, session_class, "
        "repo_label, questions, options, answered, rejected, answer_chars, "
        "picked_first_option, custom_answer, question_preview, answer_preview) VALUES "
        "($1::uuid, gen_random_uuid(), $2, $3, 'claude', 'AskUserQuestion', false, false, "
        "'interactive', 'r', 1, 2, true, false, 3, true, false, $4, 'yes')",
        root,
        USER,
        m(2),
        "Rotate " + GHP[:20],
    )
    await conn.execute("UPDATE telemetry_fact_agent_questions SET question_preview = $1", cut)
    client = FakeClient()
    await run(conn, client)
    (call,) = client.calls
    assert GHP[:8] not in call["user"]
    assert "The agent asked: Use this key" in call["user"]


async def test_rescrub_redacts_artifacts_structurally(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    await run(conn, FakeClient())
    await conn.execute(
        "UPDATE telemetry_session_digests SET redaction_version = '0', "
        "artifacts = jsonb_set(artifacts, '{files_touched}', $1::jsonb)",
        json.dumps([f"/tmp/{GHP}/a.py", "src/neura/x.py"]),
    )
    await run(conn, FakeClient())
    files = json.loads(await conn.fetchval("SELECT artifacts FROM telemetry_session_digests"))[
        "files_touched"
    ]
    assert GHP not in files[0] and files[1] == "src/neura/x.py"


# ---------------------------------------------------------------- round-3 review


async def test_regenerate_redigests_families_from_an_older_prompt_version(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    client = FakeClient(answer(), answer(title="Fix the head under the new prompt"))
    assert (await run(conn, client))["digested"] == 1
    await conn.execute("UPDATE telemetry_session_digests SET prompt_version = '0'")

    # The hourly job never regenerates (it costs money)...
    assert (await run(conn, client))["digested"] == 0
    # ...the backfill does, when asked, and stores the current version.
    stats = await sdd.run_backfill(
        conn, client, idle_minutes=120, budget_tokens=BUDGET, regenerate=True
    )
    assert stats["mode"] == "regenerate" and stats["digested"] == 1
    row = await digest(conn, root)
    assert row is not None and row["prompt_version"] == PROMPT_VERSION
    assert row["title"] == "Fix the head under the new prompt"
    # Current again: a second regenerate finds nothing to do.
    stats = await sdd.run_backfill(
        conn, client, idle_minutes=120, budget_tokens=BUDGET, regenerate=True
    )
    assert stats["digested"] == 0 and len(client.calls) == 2


def _exhausted() -> GatewayChatError:
    return GatewayChatError(
        "chat failed after 3 attempts: chat transient status=503",
        status=503,
        transient=True,
        cause=CAUSE_EXHAUSTED,
        maybe_billed_attempts=3,
        attempts=3,
    )


async def test_an_outage_batch_defers_without_counting_attempts(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    roots = [(await human_family(seed, prompt=f"Family {i}"))[0] for i in range(2)]
    await project_all(conn)
    client = FakeClient(_exhausted())

    stats = await run(conn, client)

    assert stats["status"] == "gateway_unavailable" and stats["deferred"] == 2
    assert stats["failed"] == 0
    rows = await conn.fetch(
        "SELECT family_root_session_id::text AS root, attempts, deferrals, "
        "next_attempt_at > now() AS later FROM telemetry_session_digest_state"
    )
    assert {r["root"] for r in rows} == set(roots)
    assert all(r["attempts"] == 0 and r["deferrals"] == 1 and r["later"] for r in rows)
    # Moved back: the next run leaves them alone until due.
    assert (await run(conn, client))["deferred"] == 0
    assert len(client.calls) == 2

    # Due again, still failing together: the deferral doubles.
    await conn.execute(
        "UPDATE telemetry_session_digest_state SET next_attempt_at = now() - interval '1 s'"
    )
    await run(conn, client)
    wait = await conn.fetchval(
        "SELECT min(extract(epoch FROM next_attempt_at - now())) "
        "FROM telemetry_session_digest_state"
    )
    assert wait > (sdd.DEFER_BASE_MINUTES * 2 - 1) * 60

    # Past the cap a deferral becomes a real failure, with an attempt counted.
    await conn.execute(
        "UPDATE telemetry_session_digest_state SET deferrals = $1, "
        "next_attempt_at = now() - interval '1 s'",
        sdd.MAX_DEFERRALS,
    )
    stats = await run(conn, client)
    assert stats["failed"] == 2 and stats["deferred"] == 0
    assert await conn.fetchval("SELECT bool_and(attempts = 1) FROM telemetry_session_digest_state")

    # A success clears the row, deferrals and all.
    await conn.execute(
        "UPDATE telemetry_session_digest_state SET next_attempt_at = now() - interval '1 s'"
    )
    client.answers = [answer()]
    assert (await run(conn, client))["digested"] == 2
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_digest_state") == 0


async def test_one_family_exhausting_beside_successes_backs_off_alone(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    poison, _ = await human_family(seed, prompt="Poison family")
    for i in range(3):
        await human_family(seed, prompt=f"Healthy family {i}")
    await project_all(conn)

    class Poisoned(FakeClient):
        async def complete_json(self, **kwargs: Any) -> ChatResult:
            if "Poison family" in kwargs["user"]:
                self.calls.append(kwargs)
                raise _exhausted()
            return await super().complete_json(**kwargs)

    stats = await run(conn, Poisoned())

    assert stats["status"] == "completed"
    assert (stats["digested"], stats["failed"], stats["deferred"]) == (3, 1, 0)
    st = await conn.fetchrow(
        "SELECT attempts, deferrals FROM telemetry_session_digest_state "
        "WHERE family_root_session_id = $1::uuid",
        poison,
    )
    assert (st["attempts"], st["deferrals"]) == (1, 0)


async def test_never_digested_families_go_before_resumed_ones(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    resumed, _ = await human_family(seed, prompt="Resumed family")
    await project_all(conn)
    await run(conn, FakeClient())
    fresh, _ = await human_family(seed, prompt="Never digested family")
    # The resumed family has newer activity than the fresh one (whose
    # sessions' last event is T0 + 1 h)...
    await seed.event(resumed, "user_message", m(90), c_user("Back again"))
    await project_all(conn)
    client = FakeClient()

    # ...but with room for one, the family with no digest at all goes first.
    stats = await run(conn, client, max_digests=1)

    assert stats["digested"] == 1 and stats["status"] == "partial"
    assert "Never digested family" in client.calls[0]["user"]
    assert await digest(conn, fresh) is not None


async def test_a_slow_candidate_query_ends_the_run_with_read_timeout(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    await human_family(seed)
    await project_all(conn)
    slow = sdd._CANDIDATES_SQL.replace(
        "WITH touched AS (", "WITH _slow AS MATERIALIZED (SELECT pg_sleep(2)), touched AS ("
    ).replace("WHERE NOT f.unsettled", "WHERE (SELECT count(*) FROM _slow) = 1 AND NOT f.unsettled")
    monkeypatch.setattr(sdd, "_CANDIDATES_SQL", slow)
    monkeypatch.setattr(sdd.session_family_read, "READ_STATEMENT_TIMEOUT", "100ms")
    client = FakeClient()

    stats = await run(conn, client)

    assert stats["status"] == "read_timeout" and client.calls == []
    # The lock was released and the connection is usable: the next run works.
    monkeypatch.undo()
    assert (await run(conn, client))["digested"] == 1


async def test_without_the_state_family_index_the_job_only_does_upkeep(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await human_family(seed)
    await project_all(conn)
    client = FakeClient()
    await conn.execute(f"DROP INDEX {sdd.STATE_FAMILY_INDEX}")
    try:
        stats = await run(conn, client)
        assert stats["status"] == "index_missing" and client.calls == []
        last = await sdd.get_state(conn, sdd.STATE_LAST_RUN)
        assert last is not None and last[1]["status"] == "index_missing"
    finally:
        await conn.execute(
            f"CREATE INDEX IF NOT EXISTS {sdd.STATE_FAMILY_INDEX} "
            "ON telemetry_session_text_state (family_root_session_id)"
        )
    assert (await run(conn, client))["digested"] == 1


async def test_upkeep_alone_rescrubs_a_stale_digest(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    await run(conn, FakeClient())
    await conn.execute(
        "UPDATE telemetry_session_digests SET redaction_version = '0', title = $1",
        f"Leaked {GHP}",
    )
    stats = await sdd.run_upkeep(conn)
    assert stats["rescrubbed"] == 1
    row = await digest(conn, root)
    assert row is not None and GHP not in row["title"]
    assert row["redaction_version"] == REDACTION_VERSION


async def test_missing_reason_tells_never_from_not_yet(
    conn: asyncpg.Connection, repos: tuple[Any, Any]
) -> None:
    _, digest_repo = repos
    seed = _Seeder(conn)
    human, child = await human_family(seed)
    headless = await seed.session(tool="codex", originator="codex_exec")
    await seed.event(headless, "user_message", m(0), x_msg("user", "Review this diff"))
    await seed.event(headless, "assistant_message", m(1), x_msg("assistant", "Looks fine."))
    await project_all(conn)

    # Nothing has ever written a digest here and this process has generation off.
    assert await digest_repo.missing_reason(human, generation_enabled=False) == "disabled"
    assert await digest_repo.missing_reason(human, generation_enabled=True) == "pending"
    assert await digest_repo.missing_reason(child, generation_enabled=True) == "pending"
    # A headless run never gets one, whatever the flags say.
    assert await digest_repo.missing_reason(headless, generation_enabled=False) == (
        "not_digestible"
    )
    # Once the job has run on this database, "disabled" no longer follows from
    # one process's flag (the worker writes digests, not the API).
    await sdd.put_state(conn, sdd.STATE_LAST_RUN, m(0), {"status": "completed"})
    assert await digest_repo.missing_reason(human, generation_enabled=False) == "pending"


def _rate_limited() -> GatewayChatError:
    return GatewayChatError(
        "chat failed after 3 attempts: chat transient status=429",
        status=429,
        transient=True,
        cause=CAUSE_EXHAUSTED,
        maybe_billed_attempts=0,
        attempts=3,
    )


async def test_a_rate_limit_past_the_outage_cap_still_moves_the_family_back(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    # Out of outage deferrals, and due now.
    await conn.execute(
        "INSERT INTO telemetry_session_digest_state (family_root_session_id, attempts, "
        "deferrals, last_attempt_at, next_attempt_at) "
        "VALUES ($1::uuid, 0, $2, now() - interval '1 hour', now() - interval '1 s')",
        root,
        sdd.MAX_DEFERRALS,
    )

    stats = await run(conn, FakeClient(_rate_limited()))

    assert stats["status"] == "gateway_unavailable" and stats["deferred"] == 1
    assert stats["failed"] == 0
    st = await conn.fetchrow(
        "SELECT attempts, deferrals, rate_limits, next_attempt_at > now() AS later "
        "FROM telemetry_session_digest_state WHERE family_root_session_id = $1::uuid",
        root,
    )
    assert (st["attempts"], st["deferrals"], st["rate_limits"]) == (0, sdd.MAX_DEFERRALS, 1)
    assert st["later"]
    # Not due: the next run leaves it alone instead of hitting the 429 again.
    client = FakeClient(_rate_limited())
    assert (await run(conn, client))["deferred"] == 0 and client.calls == []


async def test_repeated_rate_limits_double_the_wait_and_spare_the_outage_deferrals(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root, _ = await human_family(seed)
    await project_all(conn)
    for _ in range(sdd.MAX_DEFERRALS + 2):
        await conn.execute(
            "UPDATE telemetry_session_digest_state SET next_attempt_at = now() - interval '1 s'"
        )
        await sdd.defer_rate_limited(conn, root, "rate limited")
    st = await conn.fetchrow(
        "SELECT attempts, deferrals, rate_limits, "
        "extract(epoch FROM next_attempt_at - now()) AS wait "
        "FROM telemetry_session_digest_state WHERE family_root_session_id = $1::uuid",
        root,
    )
    assert (st["attempts"], st["deferrals"]) == (0, 0)
    assert st["rate_limits"] == sdd.MAX_DEFERRALS + 2
    # 30 min doubling eight times reaches the one-day ceiling.
    assert st["wait"] > (sdd.MAX_RETRY_MINUTES - 1) * 60

    # A later gateway-wide outage still has every outage deferral left: the
    # family is deferred, not charged an attempt.
    assert await sdd.defer_family(conn, root, "outage") is True
    st = await conn.fetchrow(
        "SELECT attempts, deferrals FROM telemetry_session_digest_state "
        "WHERE family_root_session_id = $1::uuid",
        root,
    )
    assert (st["attempts"], st["deferrals"]) == (0, 1)


async def test_missing_reason_says_failed_once_the_job_gave_up(
    conn: asyncpg.Connection, repos: tuple[Any, Any]
) -> None:
    _, digest_repo = repos
    seed = _Seeder(conn)
    human, child = await human_family(seed)
    await project_all(conn)
    await sdd.put_state(conn, sdd.STATE_LAST_RUN, m(0), {"status": "completed"})

    # Out of attempts, no activity since the last one: the hourly job is done.
    await conn.execute(
        "INSERT INTO telemetry_session_digest_state (family_root_session_id, attempts, "
        "last_error, last_attempt_at, next_attempt_at) VALUES ($1::uuid, $2, 'x', now(), now())",
        human,
        sdd.MAX_ATTEMPTS,
    )
    assert await digest_repo.missing_reason(human, generation_enabled=True) == "failed"
    assert await digest_repo.missing_reason(child, generation_enabled=True) == "failed"
    # Below the cap it is still backing off: pending.
    await conn.execute(
        "UPDATE telemetry_session_digest_state SET attempts = $1", sdd.MAX_ATTEMPTS - 1
    )
    assert await digest_repo.missing_reason(human, generation_enabled=True) == "pending"
    # At the cap, but with activity since the last attempt: eligible again.
    await conn.execute(
        "UPDATE telemetry_session_digest_state SET attempts = $1, last_attempt_at = $2",
        sdd.MAX_ATTEMPTS,
        m(-60),
    )
    assert await digest_repo.missing_reason(human, generation_enabled=True) == "pending"
    await conn.execute("DELETE FROM telemetry_session_digest_state")

    # A member whose projection failed past the L1 cap blocks the family.
    from neura.telemetry.session_text_derivation import MAX_ATTEMPTS as L1_MAX_ATTEMPTS

    await conn.execute(
        "UPDATE telemetry_session_text_state SET last_error = 'boom', attempts = $2 "
        "WHERE session_id = $1::uuid",
        child,
        L1_MAX_ATTEMPTS,
    )
    assert await digest_repo.missing_reason(human, generation_enabled=True) == "failed"
    # Still inside the L1 retry window: pending.
    await conn.execute(
        "UPDATE telemetry_session_text_state SET attempts = $2 WHERE session_id = $1::uuid",
        child,
        L1_MAX_ATTEMPTS - 1,
    )
    assert await digest_repo.missing_reason(human, generation_enabled=True) == "pending"
