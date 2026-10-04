"""Tests for :class:`AutomationRunner`.

Drives a real ``AutomationRunner`` instance over in-memory fakes for the
three repos and assertions on the bi-directional chat link, validation
fallback, error handling, and the seven-tagged Langfuse trace.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar, Literal

import pytest
from pydantic import BaseModel

from neura.automations.base import AutomationKind, BriefBlock  # noqa: E402
from neura.automations.registry import KIND_REGISTRY, register  # noqa: E402
from neura.automations.runner import AutomationRunner  # noqa: E402
from neura.automations.types import Brief, RunContext  # noqa: E402

# Side-effect: patch KVStore to runtime_checkable.
from tests._automation_helpers import rebuild_run_context

# Resolve forward refs so the runner can instantiate RunContext.
rebuild_run_context()


# ---------------------------------------------------------------------------
# Test kind helpers
# ---------------------------------------------------------------------------


class _OkInputs(BaseModel):
    pass


class _OkBlock(BriefBlock):
    type: str = "test_ok.block"


_VALID_BLOCK_TYPE_LITERAL_NAME = "test_ok.block_v1"


# Make a versioned block whose ``type`` literal is unique so the runner
# discriminated-union builds a single-member union we can validate.
class _UniqueBlock(BriefBlock):
    type: Literal["test_unique.block_v1"] = "test_unique.block_v1"


def _register_test_kind(
    *,
    name: str,
    runner_callable,
    block_types: list[type[BriefBlock]] | None = None,
):
    """Register a dummy ``AutomationKind`` that delegates ``run`` to a callable."""
    _blocks = block_types or [_UniqueBlock]

    class _Kind(AutomationKind):
        inputs_schema: ClassVar[type[BaseModel]] = _OkInputs

        async def run(self, ctx: RunContext) -> Brief:
            return await runner_callable(ctx)

    _Kind.name = name  # type: ignore[misc]
    _Kind.version = 1  # type: ignore[misc]
    _Kind.block_types = _blocks  # type: ignore[misc]
    register(_Kind)
    return _Kind


# ---------------------------------------------------------------------------
# Fakes for the three repositories
# ---------------------------------------------------------------------------


class _FakeAutomationRepo:
    def __init__(self, rows: dict[str, dict] | None = None) -> None:
        self.rows = rows or {}

    async def get(self, automation_id: str) -> dict | None:
        return self.rows.get(automation_id)


class _FakeRunRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.updates: list[dict] = []
        self.links: list[tuple[str, int]] = []

    async def get(self, run_id: str) -> dict | None:
        return self.rows.get(run_id)

    async def update_status(self, run_id: str, **fields) -> None:
        row = self.rows.get(run_id, {})
        row.update({"status": fields.get("status", row.get("status"))})
        for k, v in fields.items():
            if v is not None:
                row[k] = v
        self.rows[run_id] = row
        self.updates.append({"run_id": run_id, **fields})

    async def link_chat(self, run_id: str, chat_id: int) -> None:
        self.links.append((run_id, chat_id))
        row = self.rows.get(run_id, {})
        row["chat_id"] = chat_id
        self.rows[run_id] = row


class _FakeConversationRepo:
    """Fake the small slice of ConversationRepository the runner touches."""

    def __init__(self) -> None:
        self.conversations: list[dict] = []
        self.messages: list[dict] = []
        self.execs: list[tuple[str, tuple]] = []
        self._next_conv_id = 100
        self._next_msg_id = 1

    async def create(self, *, user_id: str, project_id: str | None, title: str) -> dict:
        row = {
            "id": self._next_conv_id,
            "user_id": user_id,
            "project_id": project_id,
            "title": title,
        }
        self._next_conv_id += 1
        self.conversations.append(row)
        return row

    async def append_message(self, **kwargs) -> dict:
        msg = {"id": self._next_msg_id, **kwargs}
        self._next_msg_id += 1
        self.messages.append(msg)
        return msg

    async def _execute(self, sql: str, args: tuple) -> list[dict]:
        # The runner uses single-underscore _execute directly to write the
        # bi-directional back-ref UPDATE on the conversations row.
        self.execs.append((sql, args))
        return []


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def _cleanup_test_kinds():
    """Drop any test kinds we register during the test."""
    added: list[tuple[str, int]] = []
    yield added
    for key in added:
        KIND_REGISTRY.pop(key, None)


def _make_automation_row(automation_id: str, *, kind: str, kind_version: int = 1) -> dict:
    return {
        "id": automation_id,
        "kind": kind,
        "kind_version": kind_version,
        "scope": "org",
        "owner_user_id": "user-1",
        "name": "Test Automation",
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "next_run_at": datetime(2026, 5, 28, 9, 0, tzinfo=UTC),
        "paused": False,
        "inputs": {},
        "model_config": {"provider": "deepseek", "model_id": "deepseek/deepseek-v4-pro"},
        "tool_grants": {"mcp_servers": [], "dollar_cap": 1.0},
        "fan_out": None,
    }


def _make_run_row(run_id: str, automation_id: str) -> dict:
    return {
        "id": run_id,
        "automation_id": automation_id,
        "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC),
        "status": "queued",
        "inputs_resolved": {},
        "fan_out_context": None,
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestRunnerHappyPath:
    async def test_creates_chat_and_persists_brief(self, _cleanup_test_kinds) -> None:
        async def _run(ctx: RunContext) -> Brief:
            return Brief(blocks=[_UniqueBlock()])

        kind_name = f"test_happy_{uuid.uuid4().hex[:8]}"
        _register_test_kind(name=kind_name, runner_callable=_run)
        _cleanup_test_kinds.append((kind_name, 1))

        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())

        auto_repo = _FakeAutomationRepo(
            {automation_id: _make_automation_row(automation_id, kind=kind_name)}
        )
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)
        conv_repo = _FakeConversationRepo()

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=conv_repo,
        )

        outcome = await runner.execute(run_id)

        assert outcome.status == "succeeded"
        # Conversation was created and linked back.
        assert len(conv_repo.conversations) == 1
        assert run_repo.links == [(run_id, conv_repo.conversations[0]["id"])]
        # _execute was called for the bi-directional back-ref UPDATE.
        update_sqls = [sql for sql, _ in conv_repo.execs]
        assert any(
            "UPDATE conversations" in sql and "automation_run_id" in sql for sql in update_sqls
        )

        # The brief was persisted with the sentinel envelope and the
        # structured_brief finish_reason.
        brief_messages = [
            m for m in conv_repo.messages if m.get("finish_reason") == "structured_brief"
        ]
        assert len(brief_messages) == 1
        tool_calls = brief_messages[0]["tool_calls"]
        assert tool_calls[0]["_kind"] == "structured_brief"
        assert "brief" in tool_calls[0]

        # Status transitions: running → succeeded (terminal).
        status_writes = [u["status"] for u in run_repo.updates]
        assert "running" in status_writes
        assert status_writes[-1] == "succeeded"

    async def test_org_scope_uses_service_user_for_conversation(self, _cleanup_test_kinds) -> None:
        from neura.automations.runner import ORG_SERVICE_USER_ID

        async def _run(ctx: RunContext) -> Brief:
            return Brief(blocks=[_UniqueBlock()])

        kind_name = f"test_org_{uuid.uuid4().hex[:8]}"
        _register_test_kind(name=kind_name, runner_callable=_run)
        _cleanup_test_kinds.append((kind_name, 1))

        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        auto_repo = _FakeAutomationRepo(
            {automation_id: _make_automation_row(automation_id, kind=kind_name)}
        )
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)
        conv_repo = _FakeConversationRepo()

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=conv_repo,
        )
        await runner.execute(run_id)
        assert conv_repo.conversations[0]["user_id"] == ORG_SERVICE_USER_ID


class TestRunnerValidationFallback:
    async def test_invalid_brief_falls_back_to_paragraph(self, _cleanup_test_kinds) -> None:
        """A brief whose blocks fail the kind's union → corrective system
        message + (since the canary kind doesn't iterate) coerce to a
        single fallback block + status `succeeded_with_fallback`.
        """

        # Build a kind whose declared block_types are ``_UniqueBlock``
        # but whose ``run`` returns a block with a different ``type``
        # discriminator, forcing validation failure.
        class _WrongBlock(BriefBlock):
            type: str = "this.does.not.match"

        async def _run(ctx: RunContext) -> Brief:
            return Brief(blocks=[_WrongBlock()])

        kind_name = f"test_invalid_{uuid.uuid4().hex[:8]}"
        _register_test_kind(name=kind_name, runner_callable=_run)
        _cleanup_test_kinds.append((kind_name, 1))

        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        auto_repo = _FakeAutomationRepo(
            {automation_id: _make_automation_row(automation_id, kind=kind_name)}
        )
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)
        conv_repo = _FakeConversationRepo()

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=conv_repo,
        )
        outcome = await runner.execute(run_id)

        assert outcome.status == "succeeded_with_fallback"

        # Strike 1 emitted a corrective system message
        # (role='user', finish_reason='automation_system').
        system_msgs = [
            m for m in conv_repo.messages if m.get("finish_reason") == "automation_system"
        ]
        assert len(system_msgs) >= 1
        assert system_msgs[0]["role"] == "user"

        # A structured_brief message was still persisted with the
        # coerced fallback shape.
        brief_msgs = [m for m in conv_repo.messages if m.get("finish_reason") == "structured_brief"]
        assert len(brief_msgs) == 1


class TestRunnerErrors:
    async def test_missing_run_returns_failed_outcome(self) -> None:
        runner = AutomationRunner(
            automation_repo=_FakeAutomationRepo(),
            run_repo=_FakeRunRepo(),
            conversation_repo=_FakeConversationRepo(),
        )
        outcome = await runner.execute("does-not-exist")
        assert outcome.status == "failed"
        assert outcome.error is not None
        assert outcome.error["type"] == "run_missing"

    async def test_missing_parent_automation_marks_failed(self) -> None:
        run_id = str(uuid.uuid4())
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, "orphan-automation")
        runner = AutomationRunner(
            automation_repo=_FakeAutomationRepo(),
            run_repo=run_repo,
            conversation_repo=_FakeConversationRepo(),
        )
        outcome = await runner.execute(run_id)
        assert outcome.status == "failed"
        assert outcome.error == {"type": "automation_missing"}
        # The run row was updated to failed.
        assert run_repo.rows[run_id]["status"] == "failed"

    async def test_unknown_kind_marks_failed(self, _cleanup_test_kinds) -> None:
        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        auto_row = _make_automation_row(automation_id, kind="nope_unknown_kind", kind_version=99)
        auto_repo = _FakeAutomationRepo({automation_id: auto_row})
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=_FakeConversationRepo(),
        )
        outcome = await runner.execute(run_id)
        assert outcome.status == "failed"
        assert outcome.error == {"type": "unknown_kind"}

    async def test_kind_exception_marks_failed_and_closes_trace(self, _cleanup_test_kinds) -> None:
        async def _boom(ctx: RunContext) -> Brief:
            raise RuntimeError("kapow")

        kind_name = f"test_boom_{uuid.uuid4().hex[:8]}"
        _register_test_kind(name=kind_name, runner_callable=_boom)
        _cleanup_test_kinds.append((kind_name, 1))

        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        auto_repo = _FakeAutomationRepo(
            {automation_id: _make_automation_row(automation_id, kind=kind_name)}
        )
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)
        conv_repo = _FakeConversationRepo()

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=conv_repo,
        )
        outcome = await runner.execute(run_id)
        assert outcome.status == "failed"
        assert outcome.error is not None
        assert outcome.error["type"] == "kind_exception"
        # The terminal update must include the failure JSON.
        final = run_repo.updates[-1]
        assert final["status"] == "failed"
        assert "error" in final
        assert final["error"]["type"] == "kind_exception"

    async def test_invalid_inputs_short_circuits(self, _cleanup_test_kinds) -> None:
        """A row whose ``inputs_resolved`` doesn't validate against the
        kind's schema must terminate as ``failed`` with type
        ``inputs_validation``.
        """

        class _StrictInputs(BaseModel):
            required_field: str

        class _Kind(AutomationKind):
            inputs_schema: ClassVar[type[BaseModel]] = _StrictInputs
            block_types: ClassVar[list[type[BriefBlock]]] = [_UniqueBlock]

            async def run(self, ctx: RunContext) -> Brief:  # pragma: no cover
                return Brief(blocks=[_UniqueBlock()])

        kind_name = f"test_strict_{uuid.uuid4().hex[:8]}"
        _Kind.name = kind_name  # type: ignore[misc]
        _Kind.version = 1  # type: ignore[misc]
        register(_Kind)
        _cleanup_test_kinds.append((kind_name, 1))

        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        auto_repo = _FakeAutomationRepo(
            {automation_id: _make_automation_row(automation_id, kind=kind_name)}
        )
        run_repo = _FakeRunRepo()
        # Empty inputs → required_field missing → validation fails.
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=_FakeConversationRepo(),
        )
        outcome = await runner.execute(run_id)
        assert outcome.status == "failed"
        assert outcome.error == {"type": "inputs_validation"}


class TestRunnerIdempotency:
    """Calling execute twice on a terminal row must be a no-op."""

    async def test_second_execute_on_terminal_row_is_noop(self, _cleanup_test_kinds) -> None:
        invoked = 0

        async def _run(ctx: RunContext) -> Brief:
            nonlocal invoked
            invoked += 1
            return Brief(blocks=[_UniqueBlock()])

        kind_name = f"test_idem_{uuid.uuid4().hex[:8]}"
        _register_test_kind(name=kind_name, runner_callable=_run)
        _cleanup_test_kinds.append((kind_name, 1))

        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        auto_repo = _FakeAutomationRepo(
            {automation_id: _make_automation_row(automation_id, kind=kind_name)}
        )
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)
        conv_repo = _FakeConversationRepo()

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=conv_repo,
        )
        first = await runner.execute(run_id)
        second = await runner.execute(run_id)
        # First call runs the kind and reaches `succeeded`. Second call
        # sees the row's terminal status and returns the persisted
        # outcome without re-invoking the kind.
        assert first.status == "succeeded"
        assert second.status == "succeeded"
        assert invoked == 1
        # Only one conversation created — the second call is a no-op.
        assert len(conv_repo.conversations) == 1


class TestRunnerTraceTags:
    async def test_tags_carry_seven_dimensions(self, _cleanup_test_kinds) -> None:
        # Capture the trace's tag dimensions by reaching into the
        # AutomationTraceHandle the kind sees via ctx.
        captured: dict[str, Any] = {}

        async def _run(ctx: RunContext) -> Brief:
            md = ctx.trace._tags.as_metadata(phase="gathering")
            captured.update(md)
            return Brief(blocks=[_UniqueBlock()])

        kind_name = f"test_tags_{uuid.uuid4().hex[:8]}"
        _register_test_kind(name=kind_name, runner_callable=_run)
        _cleanup_test_kinds.append((kind_name, 1))

        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        auto_repo = _FakeAutomationRepo(
            {automation_id: _make_automation_row(automation_id, kind=kind_name)}
        )
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)
        conv_repo = _FakeConversationRepo()

        runner = AutomationRunner(
            automation_repo=auto_repo,
            run_repo=run_repo,
            conversation_repo=conv_repo,
        )
        await runner.execute(run_id)
        # Seven dimensions per ADR-0019 §5.
        for key in (
            "automation_id",
            "automation_kind",
            "kind_version",
            "automation_run_id",
            "scope",
            "owner_user_id",
            "fan_out_person_id",
            "phase",
        ):
            assert key in captured, key


class TestRunnerModelCatalogFallback:
    """Stored model configs naming retired (pre-gateway) models fall back to Luna."""

    async def _run_with_model_config(
        self, model_config: dict, cleanup: list[tuple[str, int]]
    ) -> tuple[RunContext, _FakeConversationRepo]:
        seen: list[RunContext] = []

        async def _run(ctx: RunContext) -> Brief:
            seen.append(ctx)
            return Brief(blocks=[_UniqueBlock()])

        kind_name = f"test_model_{uuid.uuid4().hex[:8]}"
        _register_test_kind(name=kind_name, runner_callable=_run)
        cleanup.append((kind_name, 1))
        run_id = str(uuid.uuid4())
        automation_id = str(uuid.uuid4())
        row = _make_automation_row(automation_id, kind=kind_name)
        row["model_config"] = model_config
        run_repo = _FakeRunRepo()
        run_repo.rows[run_id] = _make_run_row(run_id, automation_id)
        conv_repo = _FakeConversationRepo()
        runner = AutomationRunner(
            automation_repo=_FakeAutomationRepo({automation_id: row}),
            run_repo=run_repo,
            conversation_repo=conv_repo,
        )

        outcome = await runner.execute(run_id)

        assert outcome.status == "succeeded"
        return seen[0], conv_repo

    async def test_retired_model_falls_back_to_luna(self, _cleanup_test_kinds) -> None:
        ctx, conv_repo = await self._run_with_model_config(
            {
                "provider": "deepseek",
                "model_id": "deepseek/deepseek-v4-pro",
                "reasoning_effort": "low",
                "fallback_model": "z-ai/glm-4.7:nitro",
            },
            _cleanup_test_kinds,
        )

        assert ctx.model.model_id == "openai/gpt-6-luna"
        assert ctx.model.provider == "openai"
        assert ctx.model.reasoning_effort == "low"
        assert ctx.model.fallback_model is None
        brief = next(m for m in conv_repo.messages if m.get("finish_reason") == "structured_brief")
        assert brief["model"] == "openai/gpt-6-luna"

    async def test_catalog_override_is_kept(self, _cleanup_test_kinds) -> None:
        ctx, _ = await self._run_with_model_config(
            {"provider": "openai", "model_id": "openai/gpt-6.1-sol", "reasoning_effort": "high"},
            _cleanup_test_kinds,
        )

        assert ctx.model.model_id == "openai/gpt-6.1-sol"
        assert ctx.model.reasoning_effort == "high"
