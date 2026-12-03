"""Integration tests for the jev repository attribution (telemetry migration 028).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head. Seeds raw sessions shaped like the daemon's
uploads, projects them into L1, then runs the drivers with jev mocked:
filling unattributed families, never clobbering deterministic evidence,
multi-repo rows, idempotency (watermark and question-set version),
failures and deferrals, the budget, dry runs, the evaluation, upkeep, and the
readers that count a session under every repository it worked in.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

import neura.telemetry.repo_attribution as ra
import neura.telemetry.repo_attribution_derivation as rad
from neura.db.repositories.telemetry_repo import (
    EventInput,
    TelemetryEventRepository,
    TelemetrySessionRepository,
)
from neura.telemetry.jev import JevError, JevResult, QuestionSet
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.repo_attribution_write import (
    BackfillRepair,
    InferenceAudit,
    repair_backfill_session,
    replace_family_inference,
)
from neura.telemetry.session_text_derivation import run_backfill as project_all
from tests.test_telemetry_repo import _DatabasePoolAdapter
from tests.test_telemetry_session_text_integration import (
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


@pytest.fixture(autouse=True)
def _rule_thresholds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the pipeline at fixed thresholds so these cases do not move with the tuned defaults."""
    decide = ra.decide

    def _fixed(answers: Any, candidates: Any, **kw: Any) -> ra.Decision:
        kw.setdefault("primary_min_p", 0.7)
        kw.setdefault("secondary_min_p", 0.85)
        return decide(answers, candidates, **kw)

    monkeypatch.setattr(ra, "decide", _fixed)


BUDGET = 10_000_000
NEURA = "abhirupghosh/neura"
FRONTEND = "abhirupghosh/neura-frontend"
BACKEND = "abhirupghosh/platform"


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_productivity_state, "
            "telemetry_session_edges, telemetry_git_contexts CASCADE"
        )
        yield c
    finally:
        await c.close()


Responder = Callable[[str, QuestionSet], dict[str, Any] | BaseException]


class FakeJev:
    """Stands in for :class:`JevClient`: answers from ``responder``, records every call."""

    def __init__(self, responder: Responder) -> None:
        self.responder = responder
        self.calls: list[tuple[str, QuestionSet]] = []

    async def evaluate(self, state: str, qs: QuestionSet) -> JevResult:
        self.calls.append((state, qs))
        got = self.responder(state, qs)
        if isinstance(got, BaseException):
            raise got
        return JevResult(
            got,
            input_tokens=len(state) // 4,
            provider="typesafe-ai",
            request_id="req-1",
            cost_usd=0.00001,
        )


def answer(primary: str | None, p: float = 0.9, **touched: float) -> Responder:
    """Choose ``primary`` (a label, or ``None`` for ``none``); ``touched`` by repo name."""

    def respond(state: str, qs: QuestionSet) -> dict[str, Any]:
        labels = list(qs.questions[ra.PRIMARY_QUESTION]["criteria"])
        top = primary if primary in labels else ra.NONE_LABEL
        probs = {label: (p if label == top else 0.0) for label in labels}
        probs[ra.NONE_LABEL] = p if top == ra.NONE_LABEL else round(1 - p, 3)
        out: dict[str, Any] = {
            ra.PRIMARY_QUESTION: {"type": "choice", "choice": top, "probabilities": probs}
        }
        for label in labels:
            if label == ra.NONE_LABEL:
                continue
            name = label.rsplit("/", 1)[-1].replace("-", "_")
            out[f"touched::{label}"] = {"type": "boolean", "probability": touched.get(name, 0.1)}
        return out

    return respond


async def attribute(
    conn: asyncpg.Connection,
    sid: str,
    label: str | None,
    source: str | None = "git_remote",
) -> None:
    """Give a session a repository (and its primary fan-out row), or none."""
    if label is None:
        await conn.execute(
            "UPDATE telemetry_sessions SET repo_owner = NULL, repo_name = NULL, "
            "repo_source = NULL, cwd = '/home/u/code' WHERE id = $1::uuid",
            sid,
        )
        return
    owner, _, name = label.rpartition("/")
    await conn.execute(
        "UPDATE telemetry_sessions SET repo_owner = $2, repo_name = $3, repo_source = $4 "
        "WHERE id = $1::uuid",
        sid,
        owner or None,
        name,
        source,
    )
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
        "VALUES ($1::uuid, $2, $3, 'primary', $4)",
        sid,
        owner,
        name,
        source,
    )


async def history(seed: _Seeder, conn: asyncpg.Connection) -> None:
    """The owner's earlier, attributed work: the catalog and their usual repos."""
    for label in (FRONTEND, NEURA, BACKEND):
        sid = await seed.session(kind="human_root")
        await attribute(conn, sid, label)


def agent_ext() -> str:
    return uuid.uuid4().hex[:17]


async def family(
    seed: _Seeder, prompt: str = "Fix the jev client in neura", *, children: int = 1
) -> tuple[str, list[str]]:
    root_ext = str(uuid.uuid4())
    root = await seed.session(ext=root_ext)
    await seed.event(root, "user_message", m(0), c_user(prompt))
    kids = []
    for i in range(children):
        child = await seed.session(ext=agent_ext(), parent=root_ext, family=root_ext)
        await seed.event(
            child,
            "user_message",
            m(1 + i),
            c_user(f"Check the frontend page {i}.", isSidechain=True, agentId=f"a{i}"),
        )
        await seed.event(
            child, "assistant_message", m(2 + i), c_assistant("Looks right.", isSidechain=True)
        )
        kids.append(child)
    await seed.event(root, "assistant_message", m(5), c_assistant("Done: request id recorded."))
    return root, kids


async def run(conn: asyncpg.Connection, client: Any, **kw: Any) -> dict[str, Any]:
    kw.setdefault("idle_minutes", 120)
    kw.setdefault("budget_tokens", BUDGET)
    return await rad.run_incremental(conn, client, **kw)


async def session(conn: asyncpg.Connection, sid: str) -> asyncpg.Record:
    return await conn.fetchrow(
        "SELECT repo_owner, repo_name, repo_source FROM telemetry_sessions WHERE id = $1::uuid",
        sid,
    )


async def fanout(conn: asyncpg.Connection, sid: str) -> dict[str, tuple[str, str, float | None]]:
    rows = await conn.fetch(
        "SELECT repo_name, role, source, confidence FROM telemetry_session_repos "
        "WHERE session_id = $1::uuid",
        sid,
    )
    return {
        r["repo_name"]: (
            r["role"],
            r["source"],
            round(r["confidence"], 2) if r["confidence"] is not None else None,
        )
        for r in rows
    }


async def digest(conn: asyncpg.Connection, root: str) -> None:
    """A family digest with no repository, as the digest job writes one."""
    await conn.execute(
        "INSERT INTO telemetry_session_digests (family_root_session_id, user_id, tool, "
        "title, model, prompt_version, redaction_version) "
        "VALUES ($1::uuid, $2, 'claude', 'Work', 'm', 'p', 'r')",
        root,
        USER,
    )


async def digest_repo(conn: asyncpg.Connection, root: str) -> tuple[Any, Any]:
    row = await conn.fetchrow(
        "SELECT repo_owner, repo_name FROM telemetry_session_digests "
        "WHERE family_root_session_id = $1::uuid",
        root,
    )
    return (row["repo_owner"], row["repo_name"])


async def inference(conn: asyncpg.Connection, root: str, version: str | None = None) -> Any:
    return await conn.fetchrow(
        "SELECT * FROM telemetry_session_repo_inference "
        "WHERE family_root_session_id = $1::uuid AND question_set_version = $2",
        root,
        version or ra.QUESTION_SET_KEY,
    )


# ---------------------------------------------------------------- filling


async def test_fills_an_unattributed_family_and_records_the_answer(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    client = FakeJev(answer(NEURA, 0.9, neura_frontend=0.9, platform=0.3))

    stats = await run(conn, client)

    assert stats["status"] == "completed", stats
    assert (stats["inferred"], stats["primaries"], stats["sessions_filled"]) == (1, 1, 2)
    ((state, qs),) = client.calls
    assert qs.key == ra.QUESTION_SET_KEY
    assert "Launch directories: ~/code" in state
    assert "Human: Fix the jev client in neura" in state
    assert "Agent brief (subagent): Check the frontend page 0." in state
    # Mentioned in the text, then the owner's usual repos.
    labels = list(qs.questions[ra.PRIMARY_QUESTION]["criteria"])
    assert labels[0] == NEURA and FRONTEND in labels and labels[-1] == ra.NONE_LABEL
    for sid in (root, child):
        assert tuple(await session(conn, sid)) == ("abhirupghosh", "neura", "jev")
        assert await fanout(conn, sid) == {
            "neura": ("primary", "jev", 0.9),
            "neura-frontend": ("secondary", "jev", 0.9),
        }
    row = await inference(conn, root)
    assert (row["primary_owner"], row["primary_name"]) == ("abhirupghosh", "neura")
    assert row["primary_probability"] == pytest.approx(0.9)
    assert json.loads(row["secondaries"]) == [
        {"repo_owner": "abhirupghosh", "repo_name": "neura-frontend", "probability": 0.9}
    ]
    assert json.loads(row["decision"])["primary_min_p"] == 0.7
    # Nothing was replaced: both slots were empty.
    assert json.loads(row["decision"])["replaced"] == []
    assert ra.PRIMARY_QUESTION in json.loads(row["probabilities"])
    assert json.loads(row["candidates"])[0]["evidence"] == ["named 1x in the text"]
    assert row["source_units"] == 4 and row["source_watermark"] == m(5)
    assert row["source_sessions"] == 2 and row["applied_sessions"] == 2
    assert row["request_id"] == "req-1" and row["provider"] == "typesafe-ai"
    assert row["input_tokens"] > 0 and row["attempts"] == 0 and row["inferred_at"] is not None
    spend = await conn.fetchval(
        "SELECT details FROM telemetry_productivity_state WHERE key = $1", rad.STATE_DAILY_SPEND
    )
    assert json.loads(spend)["tokens"] == row["input_tokens"]
    assert json.loads(spend)["calls"] == 1


async def test_never_clobbers_deterministic_evidence(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (unattributed, attributed) = await family(seed, children=2)
    await attribute(conn, root, BACKEND, "git_remote")
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
        "VALUES ($1::uuid, '', 'neura-frontend', 'extra', 'path_prefix')",
        root,
    )
    await attribute(conn, unattributed, None)
    await attribute(conn, attributed, "repobox", "cwd_heuristic")
    await project_all(conn)
    client = FakeJev(answer(NEURA, 0.9, neura_frontend=0.9, platform=0.95, repobox=0.9))

    await run(conn, client)

    # The root keeps its git repo; jev's primary becomes one more repo it touched.
    assert tuple(await session(conn, root)) == ("abhirupghosh", "platform", "git_remote")
    assert await fanout(conn, root) == {
        "platform": ("primary", "git_remote", None),
        "neura-frontend": ("extra", "path_prefix", None),
        "neura": ("secondary", "jev", 0.9),
        "repobox": ("secondary", "jev", 0.9),
    }
    # The empty slot is filled; its secondaries exclude its own repository.
    assert tuple(await session(conn, unattributed)) == ("abhirupghosh", "neura", "jev")
    assert await fanout(conn, unattributed) == {
        "neura": ("primary", "jev", 0.9),
        "neura-frontend": ("secondary", "jev", 0.9),
        "platform": ("secondary", "jev", 0.95),
        "repobox": ("secondary", "jev", 0.9),
    }
    # A member with deterministic attribution is not a target at all.
    assert tuple(await session(conn, attributed)) == (None, "repobox", "cwd_heuristic")
    assert await fanout(conn, attributed) == {"repobox": ("primary", "cwd_heuristic", None)}


async def test_a_former_repo_name_is_not_listed_twice(conn: asyncpg.Connection) -> None:
    """Review finding: a ``pepper`` root got a jev ``platform`` secondary.

    ``pepper`` is the former name of ``platform``. The hourly run normalizes it
    onto the catalog name first; the fan-out still compares canonical names,
    so a ``pepper`` row left behind (a race with ingest) never doubles up.
    """
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, "pepper", "cwd_heuristic")
    await attribute(conn, child, None)
    # Ingest lists a touched repository on a session with none of its own too.
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
        "VALUES ($1::uuid, '', 'pepper', 'extra', 'path_prefix')",
        child,
    )
    await project_all(conn)

    stats = await run(conn, FakeJev(answer(BACKEND, 0.9, neura_frontend=0.9)))

    assert (stats["normalized_sessions"], stats["normalized_rows"]) == (1, 1)
    # Normalized: same evidence (source kept), catalog spelling and owner.
    assert tuple(await session(conn, root)) == ("abhirupghosh", "platform", "cwd_heuristic")
    assert await fanout(conn, root) == {
        "platform": ("primary", "cwd_heuristic", None),
        "neura-frontend": ("secondary", "jev", 0.9),
    }
    # The filled slot gets no jev ``platform`` primary row beside its path row.
    assert tuple(await session(conn, child)) == ("abhirupghosh", "platform", "jev")
    assert await fanout(conn, child) == {
        "platform": ("extra", "path_prefix", None),
        "neura-frontend": ("secondary", "jev", 0.9),
    }


async def test_fan_out_compares_catalog_names_when_a_spelling_survives(
    conn: asyncpg.Connection,
) -> None:
    """A ``platform-worktrees`` row (not yet normalized) is ``platform`` to the fan-out."""
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
        "VALUES ($1::uuid, '', 'platform-worktrees', 'extra', 'path_prefix')",
        child,
    )
    await project_all(conn)
    prepared = await rad.prepare(
        conn,
        await rad.load_evidence(conn, root),  # type: ignore[arg-type]
        await rad.load_catalog(conn),
        rad.OwnerHistory(await rad.load_catalog(conn)),
    )
    result = JevResult(
        answer(BACKEND, 0.9)(prepared.state.text, prepared.questions),
        input_tokens=0,
        provider="test",
        request_id="test",
        cost_usd=0.0,
    )
    decision = ra.decide(result.answers, prepared.candidates)

    await replace_family_inference(
        conn,
        decision,
        InferenceAudit(
            root_id=prepared.evidence.root_id,
            question_set_version=ra.QUESTION_SET_KEY,
            user_id=prepared.evidence.user_id,
            candidates_json=json.dumps([candidate.as_dict() for candidate in prepared.candidates]),
            answers_json=json.dumps(result.answers),
            source_watermark=prepared.evidence.source_watermark,
            source_units=prepared.evidence.source_units,
            source_sessions=prepared.evidence.session_count,
            source_read_at=prepared.evidence.read_at,
            input_chars=len(prepared.state.text),
            input_tokens=result.input_tokens,
            cost_usd=result.cost_usd,
            request_id=result.request_id,
            provider=result.provider,
        ),
    )

    assert tuple(await session(conn, child)) == ("abhirupghosh", "platform", "jev")
    assert await fanout(conn, child) == {"platform-worktrees": ("extra", "path_prefix", None)}


async def test_family_write_is_atomic_and_never_restamps_facts(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await digest(conn, root)
    await _fact(seed, root, "fact-marker")
    fact_repos_before = [
        row["repo_name"]
        for row in await conn.fetch(
            "SELECT repo_name FROM telemetry_fact_events "
            "WHERE session_id = $1::uuid ORDER BY source_event_id",
            root,
        )
    ]

    catalog = await rad.load_catalog(conn)
    prepared = await rad.prepare(
        conn,
        await rad.load_evidence(conn, root),  # type: ignore[arg-type]
        catalog,
        rad.OwnerHistory(catalog),
    )
    result = JevResult(
        answer(BACKEND, 0.9)(prepared.state.text, prepared.questions),
        input_tokens=0,
        provider="test",
        request_id="test",
        cost_usd=0.0,
    )
    decision = ra.decide(result.answers, prepared.candidates)
    audit = InferenceAudit(
        root_id=prepared.evidence.root_id,
        question_set_version=ra.QUESTION_SET_KEY,
        user_id=prepared.evidence.user_id,
        candidates_json=json.dumps([candidate.as_dict() for candidate in prepared.candidates]),
        answers_json=json.dumps(result.answers),
        source_watermark=prepared.evidence.source_watermark,
        source_units=prepared.evidence.source_units,
        source_sessions=prepared.evidence.session_count,
        source_read_at=prepared.evidence.read_at,
        input_chars=len(prepared.state.text),
        input_tokens=result.input_tokens,
        cost_usd=result.cost_usd,
        request_id=result.request_id,
        provider=result.provider,
    )

    with pytest.raises(asyncpg.PostgresError):
        await replace_family_inference(conn, decision, replace(audit, answers_json="{"))

    assert tuple(await session(conn, root)) == (None, None, None)
    assert await digest_repo(conn, root) == (None, None)
    assert await inference(conn, root) is None

    await replace_family_inference(conn, decision, audit)

    assert tuple(await session(conn, root)) == ("abhirupghosh", "platform", "jev")
    assert await digest_repo(conn, root) == ("abhirupghosh", "platform")
    assert await inference(conn, root) is not None
    assert [
        row["repo_name"]
        for row in await conn.fetch(
            "SELECT repo_name FROM telemetry_fact_events "
            "WHERE session_id = $1::uuid ORDER BY source_event_id",
            root,
        )
    ] == fact_repos_before


async def test_fact_restamp_errors_keep_transition_specific_policies(
    conn: asyncpg.Connection,
) -> None:
    suffix = uuid.uuid4().hex
    function = f"fail_test_fact_restamp_{suffix}"
    trigger = f"fail_test_fact_restamp_{suffix}"
    await conn.execute(
        f"""
        CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.repo_name = 'platform' THEN
            RAISE EXCEPTION 'test fact restamp failure';
          END IF;
          RETURN NEW;
        END $$;
        """
    )
    await conn.execute(
        f"CREATE TRIGGER {trigger} BEFORE UPDATE OF repo_name ON telemetry_fact_events "
        f"FOR EACH ROW EXECUTE FUNCTION {function}()"
    )
    try:
        seed = _Seeder(conn)
        mandatory = await seed.session()
        old = ("abhirupghosh", "before", "cwd_heuristic")
        await conn.execute(
            "UPDATE telemetry_sessions SET repo_owner = $2, repo_name = $3, repo_source = $4 "
            "WHERE id = $1::uuid",
            mandatory,
            *old,
        )
        await _fact(seed, mandatory, "before")

        with pytest.raises(asyncpg.PostgresError):
            await repair_backfill_session(
                conn,
                BackfillRepair(
                    session_id=mandatory,
                    owner="abhirupghosh",
                    name="platform",
                    source="cwd_heuristic",
                    branch=None,
                    old_owner=old[0],
                    old_name=old[1],
                    old_source=old[2],
                    sync_facts=True,
                ),
            )
        assert tuple(await session(conn, mandatory)) == old
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM telemetry_session_repos WHERE session_id = $1::uuid",
                mandatory,
            )
            == 0
        )

        normalized = await seed.session()
        alias = ("abhirupghosh", "platform-worktrees", "cwd_heuristic")
        await conn.execute(
            "UPDATE telemetry_sessions SET repo_owner = $2, repo_name = $3, repo_source = $4 "
            "WHERE id = $1::uuid",
            normalized,
            *alias,
        )
        await _fact(seed, normalized, alias[1])
        await digest(conn, normalized)
        await conn.execute(
            "UPDATE telemetry_session_digests SET repo_owner = $2, repo_name = $3 "
            "WHERE family_root_session_id = $1::uuid",
            normalized,
            alias[0],
            alias[1],
        )

        stats = await rad.run_normalize(conn)

        assert stats["sessions"] == 1
        assert stats["facts_restamped"] == 0
        assert tuple(await session(conn, normalized)) == (
            "abhirupghosh",
            "platform",
            "cwd_heuristic",
        )
        assert await digest_repo(conn, normalized) == ("abhirupghosh", "platform")
        assert (
            await conn.fetchval(
                "SELECT repo_name FROM telemetry_fact_events WHERE session_id = $1::uuid",
                normalized,
            )
            == "platform-worktrees"
        )
    finally:
        await conn.execute(f"DROP TRIGGER IF EXISTS {trigger} ON telemetry_fact_events")
        await conn.execute(f"DROP FUNCTION IF EXISTS {function}()")


async def test_reinference_ignores_a_digest_written_under_jevs_answer(
    conn: asyncpg.Connection,
) -> None:
    """Review finding: the digest restated jev's earlier answer as transcript evidence.

    The digest prompt is handed the family's repositories, jev's included, so
    a digest of a family holding a jev answer must not feed the re-inference.
    """
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed, "Tidy up the request logging")
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await conn.execute(
        "INSERT INTO telemetry_session_digests (family_root_session_id, user_id, tool, "
        "title, goal, model, prompt_version, redaction_version) "
        "VALUES ($1::uuid, $2, 'claude', 'Logging cleanup', 'Quieter logs', 'm', 'p', $3)",
        root,
        USER,
        rad.REDACTION_VERSION,
    )
    first = FakeJev(answer(NEURA))
    await run(conn, first)
    # Before any jev answer the digest is independent evidence.
    ((state, _),) = first.calls
    assert "- Title: Logging cleanup" in state
    assert tuple(await session(conn, root)) == ("abhirupghosh", "neura", "jev")
    # The digest job regenerates the digest under jev's answer; new text arrives.
    await conn.execute(
        "UPDATE telemetry_session_digests SET title = 'Logging cleanup in neura', "
        "goal = 'Quieter neura logs' WHERE family_root_session_id = $1::uuid",
        root,
    )
    await seed.event(root, "user_message", m(9), c_user("Also drop the debug lines"))
    await project_all(conn)

    second = FakeJev(answer(None))
    await run(conn, second)

    ((state, qs),) = second.calls
    assert "Summary of the family" not in state
    assert "neura" not in state
    candidates = json.loads((await inference(conn, root))["candidates"])
    neura = next(c for c in candidates if c["label"] == NEURA)
    assert not any("text" in e for e in neura["evidence"]), neura


async def test_root_with_a_jev_repo_is_reinferred_but_a_deterministic_one_wins(
    conn: asyncpg.Connection,
) -> None:
    """Precedence end to end: a deterministic repo written later is never overwritten."""
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA)))
    # Ingest later learns the root's real repo (rank arbitration, then the
    # primary fan-out re-pointed — what ingest does).
    await conn.execute(
        "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', repo_name = 'repobox', "
        "repo_source = 'git_context' WHERE id = $1::uuid",
        root,
    )
    await conn.execute(
        "DELETE FROM telemetry_session_repos WHERE session_id = $1::uuid AND role = 'primary'",
        root,
    )
    await attribute_row(conn, root, "abhirupghosh", "repobox", "git_context")
    # New text arrives; the family is asked again.
    await seed.event(root, "user_message", m(9), c_user("Also bump repobox"))
    await project_all(conn)

    await run(conn, FakeJev(answer(NEURA, 0.8)))

    assert tuple(await session(conn, root)) == ("abhirupghosh", "repobox", "git_context")
    assert await fanout(conn, root) == {
        "repobox": ("primary", "git_context", None),
        "neura": ("secondary", "jev", 0.8),
    }
    assert tuple(await session(conn, child)) == ("abhirupghosh", "neura", "jev")


async def sync_primary(sid: str) -> None:
    """What every later session upsert does: re-point the ``primary`` fan-out row."""
    assert _DSN is not None
    pool = await asyncpg.create_pool(
        _DSN.replace("postgresql+asyncpg://", "postgresql://", 1), min_size=1, max_size=1
    )
    try:
        repo = TelemetrySessionRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
        await repo.sync_primary_session_repo(sid)
    finally:
        await pool.close()


async def test_session_upsert_never_relabels_an_observed_row_as_jev(
    conn: asyncpg.Connection,
) -> None:
    """jev picks a repo a path already proved: the path's row survives every later step."""
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
        "VALUES ($1::uuid, '', 'neura-frontend', 'extra', 'path_prefix')",
        child,
    )
    await project_all(conn)
    await run(conn, FakeJev(answer(FRONTEND, 0.9)))
    assert tuple(await session(conn, child)) == ("abhirupghosh", "neura-frontend", "jev")
    # The child's next upload batch upserts the session, which syncs its primary.
    await sync_primary(child)
    assert await fanout(conn, child) == {"neura-frontend": ("extra", "path_prefix", None)}

    # New text; jev now picks another repository, and the child uploads again.
    await seed.event(root, "user_message", m(9), c_user("Actually the neura repo"))
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA, 0.8)))
    await sync_primary(child)

    assert await fanout(conn, child) == {
        "neura-frontend": ("extra", "path_prefix", None),
        "neura": ("primary", "jev", 0.8),
    }


async def test_reinference_drops_stale_jev_rows_of_a_member_that_gained_a_repo(
    conn: asyncpg.Connection,
) -> None:
    """A member no longer a target still loses the secondaries a newer answer drops."""
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA, 0.9, neura_frontend=0.9)))
    assert "neura-frontend" in await fanout(conn, child)
    # Ingest later learns the child's repo from its touched paths.
    await conn.execute(
        "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', repo_name = 'repobox', "
        "repo_source = 'file_paths' WHERE id = $1::uuid",
        child,
    )
    await sync_primary(child)
    # New text; the new answer no longer says the family touched the frontend.
    await seed.event(root, "user_message", m(9), c_user("Only the neura repo after all"))
    await project_all(conn)

    await run(conn, FakeJev(answer(NEURA, 0.9)))

    # No longer a target, so nothing new is written to it — and nothing old is left.
    assert tuple(await session(conn, child)) == ("abhirupghosh", "repobox", "file_paths")
    assert await fanout(conn, child) == {"repobox": ("primary", "file_paths", None)}


async def ingest(sid: str, key: str, payload: dict[str, Any]) -> None:
    """One upload batch for *sid* through the real ingest path."""
    assert _DSN is not None
    pool = await asyncpg.create_pool(
        _DSN.replace("postgresql+asyncpg://", "postgresql://", 1), min_size=1, max_size=1
    )
    try:
        events = TelemetryEventRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
        await events.insert_batch(
            [
                EventInput(
                    session_id=sid,
                    type="user_message",
                    payload=payload,
                    occurred_at=m(8),
                    idempotency_key=key,
                )
            ]
        )
    finally:
        await pool.close()


async def test_a_cwd_confirming_jevs_repo_keeps_the_primary_row_through_reinference(
    conn: asyncpg.Connection,
) -> None:
    """Review finding: a cwd naming jev's own repo left the primary row ``jev``.

    The enrichment only re-synced the fan-out on a name change, so X -> X kept
    ``(X, primary, jev)``; the next re-inference dropped every jev row and the
    session (no longer a jev slot) was left with no primary row at all.
    """
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA, 0.9)))
    assert tuple(await session(conn, root)) == ("abhirupghosh", "neura", "jev")

    await ingest(root, "k-cwd-confirm", {"cwd": "/home/u/code/neura"})
    seed.seq[root] = await conn.fetchval(
        "SELECT max(seq) FROM telemetry_events WHERE session_id = $1::uuid", root
    )

    assert (await session(conn, root))["repo_source"] == "cwd_heuristic"
    fan = await fanout(conn, root)
    assert fan["neura"][:2] == ("primary", "cwd_heuristic")
    # New text; the family is asked again and jev's rows are rewritten.
    await seed.event(root, "user_message", m(9), c_user("Also bump the jev client"))
    await project_all(conn)

    await run(conn, FakeJev(answer(NEURA, 0.8)))

    assert (await session(conn, root))["repo_name"] == "neura"
    assert (await fanout(conn, root))["neura"] == ("primary", "cwd_heuristic", None)


async def attribute_row(
    conn: asyncpg.Connection, sid: str, owner: str, name: str, source: str
) -> None:
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
        "VALUES ($1::uuid, $2, $3, 'primary', $4)",
        sid,
        owner,
        name,
        source,
    )


# ---------------------------------------------------------------- idempotency


async def test_asks_once_per_input_and_again_for_new_text_or_a_new_version(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await digest(conn, root)
    client = FakeJev(answer(NEURA, 0.9, neura_frontend=0.9))
    await run(conn, client)
    assert len(client.calls) == 1
    assert await digest_repo(conn, root) == ("abhirupghosh", "neura")
    first_version = ra.QUESTION_SET_KEY

    # Nothing new: no call, even after the L1 restamp the repo change caused.
    await project_all(conn)
    assert (await run(conn, client))["inferred"] == 0 and len(client.calls) == 1

    # New text past the watermark: asked again, rows replaced, not duplicated.
    await seed.event(root, "user_message", m(20), c_user("Now the UI repo instead"))
    await project_all(conn)
    client.responder = answer(FRONTEND, 0.7)
    stats = await run(conn, client)
    assert stats["inferred"] == 1 and len(client.calls) == 2
    assert tuple(await session(conn, root)) == ("abhirupghosh", "neura-frontend", "jev")
    assert await fanout(conn, root) == {"neura-frontend": ("primary", "jev", 0.7)}
    assert await digest_repo(conn, root) == ("abhirupghosh", "neura-frontend")
    assert (await inference(conn, root))["source_watermark"] == m(20)

    # A new question-set version re-asks every family once; "none" clears jev's slot.
    monkeypatch.setattr(ra, "QUESTION_SET_KEY", "repo_attribution.v99")
    client.responder = answer(None, 0.8)
    assert (await run(conn, client))["inferred"] == 1 and len(client.calls) == 3
    assert tuple(await session(conn, root)) == (None, None, None)
    assert await fanout(conn, root) == {}
    # The digest (and its export feed) drops the withdrawn repository too.
    assert await digest_repo(conn, root) == (None, None)
    assert (await inference(conn, root, "repo_attribution.v99"))["primary_name"] is None
    # The earlier version's record is kept for audit.
    assert (await inference(conn, root, first_version))["primary_name"] == ("neura-frontend")
    assert (await run(conn, client))["inferred"] == 0 and len(client.calls) == 3


async def test_family_without_candidates_is_recorded_without_a_call(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root, (child,) = await family(seed, "Explain what an advisory lock is")
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    client = FakeJev(answer(NEURA))

    stats = await run(conn, client)

    assert stats["no_candidates"] == 1 and client.calls == []
    row = await inference(conn, root)
    assert row["inferred_at"] is not None and row["primary_name"] is None
    assert (await run(conn, client))["no_candidates"] == 0


# ---------------------------------------------------------------- eligibility


async def test_headless_busy_and_uncaught_families_are_not_asked(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    headless = await seed.session(tool="codex", originator="codex_exec")
    await seed.event(headless, "user_message", m(0), x_msg("user", "Review neura"))
    await seed.event(headless, "assistant_message", m(1), x_msg("assistant", "Looks fine."))
    busy, _ = await family(seed)
    await conn.execute(
        "UPDATE telemetry_sessions SET last_event_at = now() - interval '1 minute' "
        "WHERE id = $1::uuid",
        busy,
    )
    lagging, (lag_child,) = await family(seed)
    await project_all(conn)
    await seed.event(lag_child, "assistant_message", m(8), c_assistant("One more finding."))
    client = FakeJev(answer(NEURA))

    assert (await run(conn, client))["inferred"] == 0 and client.calls == []
    await project_all(conn)
    assert (await run(conn, client))["inferred"] == 1
    assert await inference(conn, lagging) is not None
    assert await inference(conn, headless) is None and await inference(conn, busy) is None


async def test_unattributed_families_come_first_and_can_be_targeted(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    attributed, _ = await family(seed)
    await attribute(conn, attributed, NEURA)
    unattributed, (kid,) = await family(seed)
    await attribute(conn, unattributed, None)
    await attribute(conn, kid, None)
    await project_all(conn)
    client = FakeJev(answer(NEURA))

    stats = await rad.run_backfill(
        conn, client, idle_minutes=120, budget_tokens=BUDGET, only_unattributed=True
    )

    assert stats["inferred"] == 1 and len(client.calls) == 1
    assert await inference(conn, unattributed) is not None
    assert await inference(conn, attributed) is None
    page = await rad.list_candidates(conn, idle_minutes=120)
    assert [c.root_id for c in page] == [attributed]


# ---------------------------------------------------------------- failures


async def test_gateway_wide_5xx_defers_without_counting_an_attempt(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    a, _ = await family(seed)
    b, _ = await family(seed)
    await project_all(conn)
    down = JevError("jev failed after 4 attempts: jev transient", status=503)
    client = FakeJev(lambda _s, _q: down)

    stats = await run(conn, client)

    assert stats["status"] == "gateway_unavailable"
    assert (stats["deferred"], stats["failed"], stats["inferred"]) == (2, 0, 0)
    for root in (a, b):
        row = await inference(conn, root)
        assert row["attempts"] == 0 and row["inferred_at"] is None
        assert "status=503" in row["last_error"]
    # Deferred: not asked again until the deferral passes.
    assert (await run(conn, client))["inferred"] == 0 and len(client.calls) == 2


async def test_a_rejected_request_is_the_familys_failure(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, _ = await family(seed)
    await project_all(conn)
    client = FakeJev(
        lambda _s, _q: JevError(
            "jev request rejected", status=400, error_type="context_length_exceeded"
        )
    )

    stats = await run(conn, client)

    assert stats["failed"] == 1 and stats["status"] == "completed"
    row = await inference(conn, root)
    assert row["attempts"] == 1 and row["next_attempt_at"] > row["last_attempt_at"]
    # Backed off; --retry-failed asks again and the answer clears the error.
    assert (await run(conn, client))["failed"] == 0
    client.responder = answer(NEURA)
    stats = await rad.run_backfill(
        conn, client, idle_minutes=120, budget_tokens=BUDGET, retry_failed=True
    )
    assert stats["inferred"] == 1
    row = await inference(conn, root)
    assert row["attempts"] == 0 and row["last_error"] is None


async def test_refused_key_records_nothing_and_stops(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, _ = await family(seed)
    await project_all(conn)
    client = FakeJev(lambda _s, _q: JevError("jev request rejected", status=401))

    stats = await run(conn, client)

    assert stats["status"] == "gateway_unavailable" and stats["failed"] == 0
    assert await inference(conn, root) is None


# ---------------------------------------------------------------- spend + dry run


async def test_budget_and_dry_run(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, _ = await family(seed)
    await project_all(conn)
    client = FakeJev(answer(NEURA))

    dry = await rad.run_backfill(conn, None, idle_minutes=120, budget_tokens=BUDGET, dry_run=True)
    assert dry["mode"] == "dry_run" and dry["planned"] == 1 and dry["estimated_tokens"] > 100
    assert client.calls == [] and await inference(conn, root) is None

    stats = await run(conn, client, budget_tokens=50)
    assert stats["status"] == "budget_exhausted" and client.calls == []

    stats = await rad.run_backfill(
        conn, client, idle_minutes=120, budget_tokens=BUDGET, max_tokens=50
    )
    assert stats["status"] == "budget_exhausted" and client.calls == []


async def test_locked_by_another_run(conn: asyncpg.Connection) -> None:
    assert _DSN is not None
    other = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        assert await rad.try_lock(other)
        assert (await run(conn, FakeJev(answer(NEURA))))["status"] == "locked"
    finally:
        await other.close()


# ---------------------------------------------------------------- evaluate


async def test_evaluate_scores_full_and_blind_and_writes_nothing(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed, "Fix the request id plumbing")
    await attribute(conn, root, NEURA, "git_remote")
    await attribute_row(conn, child, "abhirupghosh", "neura-frontend", "path_prefix")
    await conn.execute(
        "UPDATE telemetry_session_repos SET role = 'extra' WHERE session_id = $1::uuid", child
    )
    await project_all(conn)

    def respond(state: str, qs: QuestionSet) -> dict[str, Any]:
        # Right with the evidence, wrong blind.
        if "Launch directories" in state:
            return answer(NEURA, 0.9, neura_frontend=0.9)(state, qs)
        return answer(BACKEND, 0.7)(state, qs)

    client = FakeJev(respond)

    report = await rad.run_evaluate(
        conn, client, n=5, seed="t", primary_min_p=0.7, secondary_min_p=0.85
    )

    assert report["sampled"] == 1 and len(client.calls) == 2
    full, blind = report["full"], report["blind"]
    assert full["primary_top1_accuracy"] == 1.0 and full["primary_decided_precision"] == 1.0
    assert full["multi_repo_precision"] == 1.0 and full["multi_repo_recall"] == 1.0
    assert blind["primary_top1_accuracy"] == 0.0 and blind["primary_top2_accuracy"] == 0.0
    assert blind["multi_repo_recall"] == 0.0
    # The full state never states the label outright.
    full_state = next(s for s, _ in client.calls if "Launch directories" in s)
    assert "Already attributed" not in full_state
    assert report["families"][0]["labels"] == ["neura-frontend", "neura"]
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_repo_inference") == 0
    assert (
        await conn.fetchval(
            "SELECT count(*) FROM telemetry_productivity_state WHERE key LIKE 'repo_inference.%'"
        )
        == 0
    )
    capped = await rad.run_evaluate(conn, client, n=5, seed="t", max_tokens=10)
    assert capped["budget_exhausted"] and len(client.calls) == 2


# ---------------------------------------------------------------- upkeep


async def test_upkeep_clears_stale_confidence_and_orphans(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA, 0.9)))
    # A deterministic source took the jev row over (what ingest's sync does).
    await conn.execute(
        "UPDATE telemetry_session_repos SET source = 'file_paths' WHERE session_id = $1::uuid",
        child,
    )
    # The root became somebody's child.
    await conn.execute(
        "UPDATE telemetry_session_text_state SET family_root_session_id = $2::uuid "
        "WHERE session_id = $1::uuid",
        root,
        child,
    )

    stats = await rad.run_upkeep(conn)

    assert stats == {"status": "upkeep", "confidence_cleared": 1, "orphaned_deleted": 1}
    assert await fanout(conn, child) == {"neura": ("primary", "file_paths", None)}
    assert await inference(conn, root) is None


# ---------------------------------------------------------------- readers


async def test_readers_count_a_session_under_every_repo(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, None)
    await attribute(conn, child, None)
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA, 0.9, neura_frontend=0.9)))
    assert _DSN is not None
    pool = await asyncpg.create_pool(
        _DSN.replace("postgresql+asyncpg://", "postgresql://", 1), min_size=1, max_size=2
    )
    try:
        repo = TelemetrySessionRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
        facet = {r["repo_key"]: r for r in await repo.list_repos_for_user(user_id=USER)}
        # history: 1 session each; the family: 2 sessions in neura + 2 also in frontend.
        assert facet["neura"]["session_count"] == 3
        assert facet["neura-frontend"]["session_count"] == 3
        assert "__none__" not in facet
        listed = await repo.list_for_user(user_id=USER, repo_name="neura-frontend")
        assert {str(r["id"]) for r in listed} >= {root}
        also = await repo.list_session_repos(root)
        assert also == [
            {
                "repo_owner": "abhirupghosh",
                "repo_name": "neura-frontend",
                "role": "secondary",
                "source": "jev",
                "confidence": pytest.approx(0.9),
            }
        ]
    finally:
        await pool.close()


# ---------------------------------------------------------------- v2: the catalog


async def test_jev_replaces_a_non_catalog_value_and_keeps_it_for_audit(
    conn: asyncpg.Connection,
) -> None:
    """``workspace`` / ``worksheets`` are no repositories: the family counts as unattributed."""
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed, "Fix the request ids")
    await attribute(conn, root, "workspace", "cwd_heuristic")
    await attribute(conn, child, "worksheets", None)  # a legacy row with no source
    await project_all(conn)
    client = FakeJev(answer(NEURA, 0.9))

    stats = await run(conn, client)

    assert stats["inferred"] == 1 and stats["sessions_filled"] == 2
    ((state, qs),) = client.calls
    labels = list(qs.questions[ra.PRIMARY_QUESTION]["criteria"])
    # Never offered as candidates — but the raw evidence still reaches jev.
    assert not {"workspace", "worksheets"} & {label.rsplit("/", 1)[-1] for label in labels}
    assert "Launch directories" in state
    for sid in (root, child):
        assert tuple(await session(conn, sid)) == ("abhirupghosh", "neura", "jev")
    # The replaced primary row is kept as an ``extra`` record (readers hide it).
    assert await fanout(conn, root) == {
        "workspace": ("extra", "cwd_heuristic", None),
        "neura": ("primary", "jev", 0.9),
    }
    replaced = json.loads((await inference(conn, root))["decision"])["replaced"]
    assert sorted((r["session_id"], r["repo_name"], r["repo_source"]) for r in replaced) == sorted(
        [(root, "workspace", "cwd_heuristic"), (child, "worksheets", None)]
    )

    # Re-inferred on new text: jev's own answer moves, the audit keeps the originals.
    await seed.event(root, "user_message", m(9), c_user("Actually the frontend"))
    await project_all(conn)
    await run(conn, FakeJev(answer(FRONTEND, 0.9)))
    assert tuple(await session(conn, root)) == ("abhirupghosh", "neura-frontend", "jev")
    decision = json.loads((await inference(conn, root))["decision"])
    assert len(decision["replaced"]) == 2


async def test_a_git_verified_repository_outside_the_catalog_is_kept(
    conn: asyncpg.Connection,
) -> None:
    """The catalog may be stale; git's own answer is never replaced by a model's."""
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, "acme/widgets", "git_remote")
    await attribute(conn, child, "workspace", "cwd_heuristic")
    await project_all(conn)

    await run(conn, FakeJev(answer(NEURA, 0.9)))

    assert tuple(await session(conn, root)) == ("acme", "widgets", "git_remote")
    assert await fanout(conn, root) == {
        "widgets": ("primary", "git_remote", None),
        "neura": ("secondary", "jev", 0.9),
    }
    assert tuple(await session(conn, child)) == ("abhirupghosh", "neura", "jev")


async def test_none_keeps_a_non_catalog_value(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed, "Explain advisory locks")
    await attribute(conn, root, "workspace", "cwd_heuristic")
    await attribute(conn, child, None)
    await project_all(conn)

    await run(conn, FakeJev(answer(None, 0.9)))

    assert tuple(await session(conn, root)) == (None, "workspace", "cwd_heuristic")
    assert await fanout(conn, root) == {"workspace": ("primary", "cwd_heuristic", None)}
    assert json.loads((await inference(conn, root))["decision"])["replaced"] == []


async def _fact(seed: _Seeder, sid: str, repo: str) -> None:
    """One derived fact row carrying the session's repository, as ingest stamps it."""
    await seed.event(sid, "user_message", m(0), c_user("hello"))
    await seed.conn.execute(
        "INSERT INTO telemetry_fact_events (session_id, user_id, repo_name, occurred_at, "
        "event_type, provider, source_event_id) "
        "SELECT $1::uuid, $2, $3, occurred_at, 'user_message', 'claude', id "
        "FROM telemetry_events WHERE session_id = $1::uuid ORDER BY seq DESC LIMIT 1",
        sid,
        USER,
        repo,
    )


async def _facts(conn: asyncpg.Connection, sid: str) -> list[str]:
    return [
        r["repo_name"]
        for r in await conn.fetch(
            "SELECT repo_name FROM telemetry_fact_events WHERE session_id = $1::uuid", sid
        )
    ]


async def test_normalize_moves_other_spellings_onto_the_catalog_name(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    worktree = await seed.session()
    await attribute(conn, worktree, "platform-worktrees", "cwd_heuristic")
    await conn.execute(
        "UPDATE telemetry_sessions SET repo_owner = NULL WHERE id = $1::uuid", worktree
    )
    await _fact(seed, worktree, "platform-worktrees")
    await conn.execute(
        "INSERT INTO telemetry_session_digests (family_root_session_id, user_id, tool, title, "
        "model, prompt_version, redaction_version, repo_owner, repo_name) "
        "VALUES ($1::uuid, $2, 'claude', 'Work', 'm', 'p', 'r', NULL, 'platform-worktrees')",
        worktree,
        USER,
    )
    cased = await seed.session()
    await attribute(conn, cased, "abhirupghosh/ui", "git_context")
    fork = await seed.session()
    await attribute(conn, fork, "someone/pepper", "git_remote")
    junk = await seed.session()
    await attribute(conn, junk, "workspace", "cwd_heuristic")
    exact = await seed.session()
    await attribute(conn, exact, "repobox", "cwd_heuristic")
    for name, role, source in (
        ("di-worktrees", "extra", "path_prefix"),
        ("di", "extra", "file_paths"),
        ("repobox-wt", "extra", "path_prefix"),
        ("can", "extra", "path_prefix"),
    ):
        await conn.execute(
            "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
            "VALUES ($1::uuid, '', $2, $3, $4)",
            exact,
            name,
            role,
            source,
        )

    dry = await rad.run_normalize(conn, dry_run=True)

    assert dry["mode"] == "normalize_dry_run" and dry["sessions"] == 3 and dry["rows_folded"] == 3
    assert dry["renamed"] == {
        "platform-worktrees -> platform": 1,
        "ui -> UI": 1,
        "pepper -> platform": 1,
    }
    assert dry["noncanonical_remaining"] == {
        "sessions": 1,
        "distinct_names": 1,
        "eligible_for_jev": 1,
        "top": {"workspace": 1},
    }
    assert tuple(await session(conn, worktree)) == (None, "platform-worktrees", "cwd_heuristic")

    stats = await rad.run_normalize(conn)

    assert stats["status"] == "completed", stats
    assert (stats["sessions"], stats["raced"], stats["failed"]) == (3, 0, 0)
    assert (stats["facts_restamped"], stats["digests"], stats["rows_folded"]) == (1, 1, 3)
    # Name and (absent) owner normalized; the evidence's source is kept.
    assert tuple(await session(conn, worktree)) == ("abhirupghosh", "platform", "cwd_heuristic")
    assert await fanout(conn, worktree) == {"platform": ("primary", "cwd_heuristic", None)}
    assert await _facts(conn, worktree) == ["platform"]
    assert await digest_repo(conn, worktree) == ("abhirupghosh", "platform")
    assert tuple(await session(conn, cased)) == ("abhirupghosh", "UI", "git_context")
    # A fork's own owner is evidence too: only the name moves.
    assert tuple(await session(conn, fork)) == ("someone", "platform", "git_remote")
    assert tuple(await session(conn, junk)) == (None, "workspace", "cwd_heuristic")
    # Two spellings of one repository fold into one row; the session's own
    # repository is not listed again; a non-repository is left for the readers.
    assert await fanout(conn, exact) == {
        "repobox": ("primary", "cwd_heuristic", None),
        # ``di`` and ``di-worktrees`` fold into one row (the first spelling's).
        "document-intelligence": ("extra", "file_paths", None),
        "can": ("extra", "path_prefix", None),
    }
    again = await rad.run_normalize(conn)
    assert (again["sessions"], again["rows_folded"]) == (0, 0)


async def test_normalize_loses_to_a_concurrent_ingest(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await attribute(conn, sid, "platform-worktrees", "cwd_heuristic")
    row = await conn.fetchrow(
        "SELECT id::text AS id, repo_owner, repo_name, repo_source FROM telemetry_sessions "
        "WHERE id = $1::uuid",
        sid,
    )
    # Ingest moves the session between the read and the write.
    await conn.execute(
        "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', repo_name = 'repobox', "
        "repo_source = 'git_context' WHERE id = $1::uuid",
        sid,
    )
    result = rad.NormalizeResult()

    await rad._normalize_batch(conn, [row], result)

    assert (result.sessions, result.raced) == (0, 1)
    assert tuple(await session(conn, sid)) == ("abhirupghosh", "repobox", "git_context")


async def test_hourly_run_normalizes_before_inferring(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, "di-worktrees", "cwd_heuristic")
    await attribute(conn, child, None)
    await project_all(conn)
    client = FakeJev(answer("abhirupghosh/document-intelligence", 0.9))

    stats = await run(conn, client)

    assert stats["normalized_sessions"] == 1
    assert tuple(await session(conn, root)) == (
        "abhirupghosh",
        "document-intelligence",
        "cwd_heuristic",
    )
    ((_state, qs),) = client.calls
    labels = qs.questions[ra.PRIMARY_QUESTION]["criteria"]
    assert "abhirupghosh/document-intelligence" in labels
    assert tuple(await session(conn, child)) == (
        "abhirupghosh",
        "document-intelligence",
        "jev",
    )


async def test_evaluate_uses_catalog_labels_and_withholds_the_digest_label(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed, "Fix the request id plumbing")
    await attribute(conn, root, NEURA, "git_remote")
    await attribute_row(conn, child, "", "workspace", "path_prefix")
    await attribute_row(conn, child, "abhirupghosh", "neura-frontend", "path_prefix")
    await conn.execute(
        "UPDATE telemetry_session_repos SET role = 'extra' WHERE session_id = $1::uuid", child
    )
    await conn.execute(
        "INSERT INTO telemetry_session_digests (family_root_session_id, user_id, tool, title, "
        "goal, model, prompt_version, redaction_version) "
        "VALUES ($1::uuid, $2, 'claude', 'Request ids in neura', "
        "'Make every request traceable.', 'm', 'p', $3)",
        root,
        USER,
        REDACTION_VERSION,
    )
    # A root whose git repository is outside the catalog has no label: not sampled.
    other, _ = await family(seed, "Widgets")
    await attribute(conn, other, "acme/widgets", "git_remote")
    await project_all(conn)

    def respond(state: str, qs: QuestionSet) -> dict[str, Any]:
        if "Launch directories" in state:
            return answer(NEURA, 0.9, neura_frontend=0.9)(state, qs)
        return answer(BACKEND, 0.7)(state, qs)

    client = FakeJev(respond)

    report = await rad.run_evaluate(
        conn, client, n=5, seed="t", primary_min_p=0.7, secondary_min_p=0.85
    )

    assert report["sampled"] == 1 and len(client.calls) == 2
    (row,) = report["families"]
    assert row["labels"] == ["neura-frontend", "neura"]
    full_state = next(s for s, _ in client.calls if "Launch directories" in s)
    # The digest title names the label and is withheld; the goal does not and stays.
    assert "Request ids in neura" not in full_state
    assert "Make every request traceable." in full_state
    assert report["full"]["multi_repo_precision"] == 1.0
    assert report["full"]["multi_repo_recall"] == 1.0
    # The sweep covers every threshold, per mode, from the same answers.
    assert [r["p"] for r in report["sweep"]["full"]] == list(ra.SWEEP_THRESHOLDS)
    at = {r["p"]: r for r in report["sweep"]["full"]}
    assert at[0.6]["primary_decided_precision"] == 1.0 and at[0.95]["primary_decided_rate"] == 0.0
    assert at[0.95]["multi_repo_recall"] == 0.5  # the primary stays, the secondary drops
    # Re-scoring the saved answers reproduces the report without a call.
    rescored = rad.rescore(
        json.loads(json.dumps(report["families"])), primary_min_p=0.7, secondary_min_p=0.85
    )
    assert rescored["full"] == {**report["full"], "input_tokens": 0, "cost_usd": 0.0}
    assert rescored["sweep"] == report["sweep"]
    assert len(client.calls) == 2
    # Threshold overrides apply to the live run too.
    strict = await rad.run_evaluate(conn, client, n=5, seed="t", primary_min_p=0.95)
    assert strict["thresholds"]["primary_min_p"] == 0.95
    assert strict["full"]["primary_decided_rate"] == 0.0


async def test_readers_group_by_catalog_repository(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    worktree = await seed.session()
    await attribute(conn, worktree, "platform-worktrees", "cwd_heuristic")
    pepper = await seed.session()
    await attribute(conn, pepper, "pepper", "cwd_heuristic")
    junk = await seed.session()
    await attribute(conn, junk, "workspace", "cwd_heuristic")
    none = await seed.session()
    await attribute(conn, none, None)
    neura = await seed.session()
    await attribute(conn, neura, NEURA)
    for name in ("can", "neura-frontend-worktrees", "neura-worktrees"):
        await conn.execute(
            "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
            "VALUES ($1::uuid, '', $2, 'extra', 'path_prefix')",
            neura,
            name,
        )
    assert _DSN is not None
    pool = await asyncpg.create_pool(
        _DSN.replace("postgresql+asyncpg://", "postgresql://", 1), min_size=1, max_size=2
    )
    try:
        repo = TelemetrySessionRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
        facet = {r["repo_key"]: r for r in await repo.list_repos_for_user(user_id=USER)}
        assert set(facet) == {"platform", "neura", "neura-frontend", "__none__"}
        assert facet["platform"]["session_count"] == facet["platform"]["root_session_count"] == 2
        assert facet["__none__"]["session_count"] == 2  # no repo, and ``workspace``
        assert facet["neura-frontend"]["is_primary"] is False
        assert facet["neura"]["session_count"] == 1  # its own worktree row folds

        async def ids(**kw: Any) -> set[str]:
            return {str(r["id"]) for r in await repo.list_for_user(user_id=USER, **kw)}

        assert await ids(repo_name="platform") == {worktree, pepper}
        assert await ids(repo_name="pepper") == {worktree, pepper}  # an alias key too
        assert await ids(repo_name="neura-frontend") == {neura}
        assert await ids(repo_name_is_null=True) == {junk, none}
        # A key outside the catalog (an old link) still matches its spelling.
        assert await ids(repo_name="workspace") == {junk}
        # Roll-up counts agree with the rolled-up lists.
        for key, row in facet.items():
            listed = await repo.list_for_user(
                user_id=USER,
                repo_name=None if key == "__none__" else key,
                repo_name_is_null=key == "__none__",
                roll_up_children=True,
            )
            assert row["root_session_count"] == len(listed), key
        also = await repo.list_session_repos(neura)
        assert [r["repo_name"] for r in also] == ["neura-frontend"]
    finally:
        await pool.close()


async def test_sql_twins_agree_with_canonicalize(conn: asyncpg.Connection) -> None:
    from neura.telemetry import repo_catalog

    names = [
        *repo_catalog.BY_SPELLING,
        "Neura-Worktrees",
        "platform-wt-ci-cost-a",
        "neura-wt-x",
        "UI",
        ".responsive-worktrees",
        "workspace",
        "can",
        "i-n",
        "neura",
        "harness-research",
    ]
    rows = await conn.fetch(
        f"SELECT n, {repo_catalog.canonical_name_sql('n')} AS canon, "
        f"{repo_catalog.is_canonical_sql('n')} AS ok "
        "FROM unnest($1::text[]) AS t(n)",
        names,
    )
    for r in rows:
        ref = repo_catalog.canonicalize(None, r["n"])
        assert r["canon"] == (ref.name if ref else None), r["n"]
        assert r["ok"] is (ref is not None), r["n"]
    assert await conn.fetchval(
        f"SELECT {repo_catalog.canonical_name_sql('NULL::text')} IS NULL "
        f"AND NOT {repo_catalog.is_canonical_sql('NULL::text')}"
    )


# ---------------------------------------------------------------- review fixes


async def test_normalize_hands_a_jev_secondary_to_the_observed_row(
    conn: asyncpg.Connection,
) -> None:
    """Review finding: the fold dropped a ``path_prefix`` row when jev held the name.

    The copy hit the ``jev`` secondary and did nothing, the drop deleted the
    observation, and the next re-inference (which deletes every ``jev`` row)
    left the session without a repository it provably touched.
    """
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, NEURA, "git_remote")
    await attribute(conn, child, NEURA, "git_remote")
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA, 0.9, platform=0.9)))
    assert (await fanout(conn, root))["platform"] == ("secondary", "jev", 0.9)
    await conn.execute(
        "INSERT INTO telemetry_session_repos (session_id, repo_owner, repo_name, role, source) "
        "VALUES ($1::uuid, '', 'platform-worktrees', 'extra', 'path_prefix')",
        root,
    )

    stats = await rad.run_normalize(conn)

    assert stats["rows_folded"] == 1
    fan = await fanout(conn, root)
    assert "platform-worktrees" not in fan
    assert fan["platform"] == ("extra", "path_prefix", None)
    # New text; jev no longer sees the second repository. The observation stays.
    await seed.event(root, "user_message", m(9), c_user("Also bump the jev client"))
    await project_all(conn)
    await run(conn, FakeJev(answer(NEURA, 0.9)))
    assert (await fanout(conn, root))["platform"] == ("extra", "path_prefix", None)


async def test_a_touched_path_a_host_root_names_is_not_a_slot(
    conn: asyncpg.Connection,
) -> None:
    """Review finding: jev replaced a git-verified touched-path repo outside the catalog.

    Ingest and the sweep store a touch verified against the host's git roots
    as ``file_paths``; jev's answer over it was written straight back by the
    next batch, so the session alternated.
    """
    seed = _Seeder(conn)
    await history(seed, conn)
    root, (child,) = await family(seed)
    await attribute(conn, root, NEURA, "git_remote")
    await attribute(conn, child, "acme/widgets", "file_paths")
    device = await conn.fetchval(
        "INSERT INTO telemetry_devices (user_id, hostname) VALUES ($1, 'lap') RETURNING id", USER
    )
    await conn.execute(
        "UPDATE telemetry_sessions SET device_id = $2 WHERE id = $1::uuid", child, device
    )
    await conn.execute(
        "INSERT INTO telemetry_git_contexts (user_id, hostname, root_path, kind, repo_owner, "
        "repo_name) VALUES ($1, 'lap', '/code/widgets', 'touched_path', 'acme', 'widgets')",
        USER,
    )
    await project_all(conn)

    assert (await rad.noncanonical_report(conn))["eligible_for_jev"] == 0
    await run(conn, FakeJev(answer(FRONTEND, 0.9)))

    assert tuple(await session(conn, child)) == ("acme", "widgets", "file_paths")
    decision = json.loads((await inference(conn, root))["decision"])
    assert decision["replaced"] == []


async def test_repo_space_raw_event_fallback_matches_every_spelling(
    conn: asyncpg.Connection,
) -> None:
    """Review finding: the raw-events fallback matched only the stored spelling.

    ``get_repo_space`` passes the catalog name, so a session stored as
    ``platform-worktrees`` with no fact rows showed an empty space.
    """
    seed = _Seeder(conn)
    sid = await seed.session()
    await attribute(conn, sid, "platform-worktrees", "cwd_heuristic")
    cwd = "/code/platform-worktrees/fix"
    await seed.event(
        sid,
        "assistant_message",
        m(1),
        {
            "type": "assistant",
            "cwd": cwd,
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": f"{cwd}/app.py"}}
                ]
            },
        },
    )
    assert _DSN is not None
    pool = await asyncpg.create_pool(
        _DSN.replace("postgresql+asyncpg://", "postgresql://", 1), min_size=1, max_size=2
    )
    try:
        repo = TelemetrySessionRepository(_DatabasePoolAdapter(pool))  # type: ignore[arg-type]
        rows = await repo.list_space_touches(user_id=USER, repo_name="platform")
    finally:
        await pool.close()
    assert [(str(r["session_id"]), r["locator"]) for r in rows] == [(sid, "app.py")]
