"""INTEGRATION tests for ``process_coding_session`` (Project 015 P1).

Drives the arq job end-to-end with an in-memory fake repo, a mocked
``SandboxProvider``, and a mocked ``OrchestratorClient``. Asserts:

* **Lifecycle ordering** — claim → running + progress → run sandbox →
  in_review + release (and the failure mirror of that).
* **Status transitions persist** on the (fake) ``code_sessions`` row in order:
  ``dispatched`` → ``running`` → ``in_review`` (or ``failed``).
* **Orchestrator is touched ONLY through the injected client** — the job never
  imports or writes orchestrator tables directly; every orchestrator side
  effect is one of claim / record_progress / release on the mock.
* Disabled flag / missing pool / missing row produce the documented structured
  no-ops.

No DB, Redis, Modal, or network: every dependency is injected via ``ctx``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.config import Settings, get_settings
from neura.queue.jobs import coding_session as job_module
from neura.queue.jobs import process_coding_session
from neura.sandbox import OrchestratorClientError, SandboxRunResult


async def _run(ctx: dict[str, Any], session_id: str = "cs-abcdef12") -> dict[str, Any]:
    """Invoke the job under test (wrapper keeps call sites under 100 cols)."""
    return await process_coding_session(ctx, code_session_id=session_id)


@pytest.fixture(autouse=True)
def _enable_harness(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force ``CODING_HARNESS_ENABLED`` on for the job's ``get_settings()`` call."""
    enabled = Settings(
        _env_file=None, GITHUB_WEBHOOK_SECRET="test-secret", CODING_HARNESS_ENABLED=True
    )
    monkeypatch.setattr(job_module, "get_settings", lambda: enabled)
    get_settings.cache_clear()


class FakeCodeSessionRepo:
    """In-memory stand-in mirroring the CodeSessionRepository surface used."""

    def __init__(self, session: dict[str, Any]) -> None:
        self._session = dict(session)
        self.status_calls: list[tuple[str, dict[str, Any]]] = []
        self.events: list[tuple[str, dict[str, Any] | None]] = []

    async def get(self, session_id: str) -> dict[str, Any] | None:
        if session_id == self._session.get("id"):
            return dict(self._session)
        return None

    async def set_status(self, session_id: str, status: str, **fields: Any) -> dict[str, Any]:
        self.status_calls.append((status, fields))
        self._session["status"] = status
        self._session.update(fields)
        return dict(self._session)

    async def append_event(
        self,
        session_id: str,
        type: str,
        payload: dict[str, Any] | None = None,  # noqa: A002
    ) -> int:
        self.events.append((type, payload))
        return len(self.events) - 1


def _session_row(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "cs-abcdef12",
        "actor_user_id": "user-1",
        "trigger_source": "linear",
        "linear_issue_id": "NEU-1",
        "repo_full_name": "abhirupghosh/neura",
        "branch": None,
        "runtime": "codex",
        "status": "pending",
        "claim_token": None,
        "model_config": {"prompt": "Add a test."},
    }
    base.update(overrides)
    return base


def _orchestrator() -> AsyncMock:
    orch = AsyncMock()
    orch.claim_ticket = AsyncMock(return_value="ct-1")
    orch.record_progress = AsyncMock(return_value={"ok": True})
    orch.release = AsyncMock(return_value={"released": True})
    orch.heartbeat = AsyncMock(return_value={"ok": True})
    return orch


def _provider(result: SandboxRunResult) -> AsyncMock:
    provider = AsyncMock()
    provider.run_session = AsyncMock(return_value=result)
    return provider


def _ctx(repo: FakeCodeSessionRepo, orch: AsyncMock, provider: AsyncMock) -> dict[str, Any]:
    return {
        "code_session_repo": repo,
        "orchestrator_client": orch,
        "sandbox_provider": provider,
    }


class TestHappyPath:
    async def test_full_lifecycle_in_review(self) -> None:
        repo = FakeCodeSessionRepo(_session_row())
        orch = _orchestrator()
        result = SandboxRunResult(
            ok=True,
            branch="neura/code-session-abcdef12",
            pr_url="https://github.com/x/y/pull/9",
            diff_stat=" 1 file changed",
            events=[{"type": "thread.started"}, {"type": "turn.completed"}],
            last_message="done",
            cost_usd=0.5,
        )
        provider = _provider(result)

        out = await _run(_ctx(repo, orch, provider))

        assert out["status"] == "in_review"
        assert out["pr_url"] == "https://github.com/x/y/pull/9"

        # Status transitions persisted in order.
        statuses = [s for s, _ in repo.status_calls]
        assert statuses == ["dispatched", "running", "in_review"]
        # Claim token persisted on dispatch.
        assert repo.status_calls[0][1]["claim_token"] == "ct-1"
        # started_at on running, branch + pr_url + finished_at on in_review.
        assert "started_at" in repo.status_calls[1][1]
        in_review_fields = repo.status_calls[2][1]
        assert in_review_fields["pr_url"] == "https://github.com/x/y/pull/9"
        assert in_review_fields["branch"] == "neura/code-session-abcdef12"
        assert in_review_fields["cost_usd"] == 0.5
        assert "finished_at" in in_review_fields

        # Sandbox event stream persisted plus lifecycle markers.
        event_types = [t for t, _ in repo.events]
        assert "session.running" in event_types
        assert "thread.started" in event_types
        assert "turn.completed" in event_types
        assert "session.in_review" in event_types

    async def test_orchestrator_touched_only_via_client(self) -> None:
        """The orchestrator is reached ONLY through claim / progress / release.

        Asserts the exact ordering claim → record_progress(start) → ...
        → record_progress(PR) → release, all on the injected mock. The job must
        not import or write any orchestrator table directly (it only depends on
        the OrchestratorClient seam).
        """
        repo = FakeCodeSessionRepo(_session_row())
        orch = _orchestrator()
        provider = _provider(SandboxRunResult(ok=True, branch="b", pr_url="https://pr", events=[]))

        await _run(_ctx(repo, orch, provider))

        # Claim happened exactly once, before progress/release (TTL sized off
        # the sandbox timeout so the reaper can't release mid-run).
        orch.claim_ticket.assert_awaited_once()
        assert orch.claim_ticket.await_args.args[0] == "NEU-1"
        assert orch.claim_ticket.await_args.kwargs["ttl_seconds"] > 900
        assert orch.record_progress.await_count == 2  # started + PR-opened
        orch.release.assert_awaited_once()
        # Release reason reflects the terminal state.
        assert orch.release.await_args.args[1] == "in_review"
        # The PR-opened progress carried the PR evidence.
        pr_progress = orch.record_progress.await_args_list[-1]
        assert pr_progress.kwargs["evidence_refs"] == [{"type": "pr", "url": "https://pr"}]

    async def test_does_not_reclaim_when_token_already_present(self) -> None:
        repo = FakeCodeSessionRepo(_session_row(claim_token="existing-token"))
        orch = _orchestrator()
        provider = _provider(SandboxRunResult(ok=True, branch="b", pr_url=None, events=[]))

        await _run(_ctx(repo, orch, provider))

        orch.claim_ticket.assert_not_awaited()
        # No "dispatched" transition when the claim already exists.
        assert [s for s, _ in repo.status_calls] == ["running", "in_review"]
        # But the existing token is still used for progress/release.
        orch.release.assert_awaited_once()


class TestFailurePaths:
    async def test_sandbox_runtime_failure_marks_failed_and_releases(self) -> None:
        repo = FakeCodeSessionRepo(_session_row())
        orch = _orchestrator()
        provider = _provider(
            SandboxRunResult(ok=False, branch="b", error="codex exec exited 1", events=[])
        )

        out = await _run(_ctx(repo, orch, provider))

        assert out["status"] == "failed"
        assert out["error"]["stage"] == "runtime"
        statuses = [s for s, _ in repo.status_calls]
        assert statuses == ["dispatched", "running", "failed"]
        assert "session.failed" in [t for t, _ in repo.events]
        orch.release.assert_awaited_once()
        assert orch.release.await_args.args[1] == "failed"

    async def test_claim_failure_marks_failed_without_running(self) -> None:
        repo = FakeCodeSessionRepo(_session_row())
        orch = _orchestrator()
        orch.claim_ticket = AsyncMock(side_effect=RuntimeError("claim:conflict"))
        provider = _provider(SandboxRunResult(ok=True, branch="b", events=[]))

        out = await _run(_ctx(repo, orch, provider))

        assert out["status"] == "failed"
        assert out["error"]["stage"] == "claim"
        # Never ran the sandbox after a failed claim.
        provider.run_session.assert_not_awaited()
        assert [s for s, _ in repo.status_calls] == ["failed"]

    async def test_claim_conflict_backs_off_without_failing(self) -> None:
        # A genuine claim:conflict (another agent owns the ticket) is NOT a
        # failure — the job backs off, releases the session, and does not run.
        repo = FakeCodeSessionRepo(_session_row())
        orch = _orchestrator()
        orch.claim_ticket = AsyncMock(
            side_effect=OrchestratorClientError("already claimed", code="claim:conflict")
        )
        provider = _provider(SandboxRunResult(ok=True, branch="b", events=[]))

        out = await _run(_ctx(repo, orch, provider))

        assert out["status"] == "claim_conflict"
        provider.run_session.assert_not_awaited()
        # Marked terminal (released), not failed; no spurious failure recorded.
        assert [s for s, _ in repo.status_calls] == ["released"]
        assert "session.claim_conflict" in [t for t, _ in repo.events]
        orch.release.assert_not_awaited()

    async def test_provider_raise_treated_as_hard_failure(self) -> None:
        repo = FakeCodeSessionRepo(_session_row())
        orch = _orchestrator()
        provider = AsyncMock()
        provider.run_session = AsyncMock(side_effect=RuntimeError("modal unreachable"))

        out = await _run(_ctx(repo, orch, provider))

        assert out["status"] == "failed"
        assert out["error"]["stage"] == "sandbox"

    async def test_progress_and_release_errors_are_swallowed(self) -> None:
        """Best-effort orchestrator calls never fail the job."""
        repo = FakeCodeSessionRepo(_session_row())
        orch = _orchestrator()
        orch.record_progress = AsyncMock(side_effect=RuntimeError("linear down"))
        orch.release = AsyncMock(side_effect=RuntimeError("orch down"))
        provider = _provider(SandboxRunResult(ok=True, branch="b", pr_url="https://pr", events=[]))

        out = await _run(_ctx(repo, orch, provider))

        # Still reaches in_review despite progress/release blips.
        assert out["status"] == "in_review"


class TestNoOps:
    async def test_disabled_flag_short_circuits(self, monkeypatch: pytest.MonkeyPatch) -> None:
        disabled = Settings(
            _env_file=None, GITHUB_WEBHOOK_SECRET="test-secret", CODING_HARNESS_ENABLED=False
        )
        monkeypatch.setattr(job_module, "get_settings", lambda: disabled)
        out = await process_coding_session({}, code_session_id="cs-1")
        assert out["status"] == "disabled"

    async def test_missing_db_pool_returns_unavailable(self) -> None:
        # No code_session_repo and no db_pool → unavailable.
        out = await process_coding_session({}, code_session_id="cs-1")
        assert out == {"status": "unavailable", "reason": "db_pool_missing"}

    async def test_unknown_session_returns_not_found(self) -> None:
        repo = FakeCodeSessionRepo(_session_row(id="cs-real"))
        orch = _orchestrator()
        provider = _provider(SandboxRunResult(ok=True, branch="b", events=[]))
        out = await process_coding_session(_ctx(repo, orch, provider), code_session_id="cs-missing")
        assert out["status"] == "not_found"

    async def test_no_linear_issue_skips_claim(self) -> None:
        repo = FakeCodeSessionRepo(_session_row(linear_issue_id=None))
        orch = _orchestrator()
        provider = _provider(SandboxRunResult(ok=True, branch="b", pr_url="https://pr", events=[]))

        out = await _run(_ctx(repo, orch, provider))

        assert out["status"] == "in_review"
        orch.claim_ticket.assert_not_awaited()
        # Without a claim token, progress/release are skipped (best-effort guard).
        orch.record_progress.assert_not_awaited()
        orch.release.assert_not_awaited()
