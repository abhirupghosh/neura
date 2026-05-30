"""``process_coding_session`` — arq job driving one background coding session.

Project 015 (Background Coding Harness), P1 DISPATCH (NEURA-636 / NEURA-638).

Enqueued by :class:`neura.flows.coding_session.CodingSessionFlow` with a single
``code_session_id``. The job owns the session lifecycle behind two seams — the
orchestrator MCP client and the sandbox provider — so it is fully unit-testable
with mocks and performs **no real Modal call** in the default path (the real
``ModalSandboxProvider`` imports ``modal`` lazily inside ``run_session``).

Lifecycle (status transitions are persisted on the ``code_sessions`` row and
mirrored to the ticket via orchestrator ``post_progress``):

1. Load the session; bail with a structured no-op if the DB pool / row is absent.
2. ``claim_ticket(linear_issue_id)`` → persist ``claim_token``, ``status=dispatched``.
3. ``status=running`` + ``started_at`` + ``post_progress('started')``.
4. ``run_session(config)`` on the provider.
5. On success: append events, persist ``branch`` / ``pr_url``, ``post_progress(PR
   link)``, ``status=in_review``, ``release(claim_token, 'in_review')``.
6. On failure: persist ``error``, ``status=failed``, ``post_progress`` + ``release``.

See spec §Scope (dispatch + orchestrator-client rows) and ADR-0022 §3 — the
orchestrator MCP is consumed as a client and never modified.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import structlog

from neura.config import get_settings

logger = structlog.get_logger(__name__)

# Re-entry guard: a session already in one of these states must not be
# re-processed if the job is retried (e.g. arq retry after a worker crash).
_TERMINAL_STATUSES = frozenset({"in_review", "failed", "released"})


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _resolve_repo(ctx: dict[str, Any]) -> Any | None:
    """Return a :class:`CodeSessionRepository`, building one from ``db_pool``."""
    repo = ctx.get("code_session_repo")
    if repo is not None:
        return repo
    db_pool = ctx.get("db_pool")
    if db_pool is None:
        return None
    from neura.db.repositories.code_session_repo import CodeSessionRepository

    repo = CodeSessionRepository(db_pool)
    ctx["code_session_repo"] = repo
    return repo


def _resolve_codex_auth_repo(ctx: dict[str, Any]) -> Any | None:
    """Return a :class:`UserCodexAuthRepository`, building one from ``db_pool``."""
    repo = ctx.get("user_codex_auth_repo")
    if repo is not None:
        return repo
    db_pool = ctx.get("db_pool")
    if db_pool is None:
        return None
    from neura.db.repositories.user_codex_auth_repo import UserCodexAuthRepository

    repo = UserCodexAuthRepository(db_pool)
    ctx["user_codex_auth_repo"] = repo
    return repo


async def _resolve_codex_auth(ctx: dict[str, Any], actor_user_id: str) -> str | None:
    """Resolve the actor's stored Codex auth.json to plaintext (P2 / NEURA-639).

    Resolution order:

    1. An explicit ``ctx['codex_auth_json']`` (test double / manual override)
       always wins — preserves the P1 contract.
    2. Otherwise, decrypt the actor's per-user credential from the
       ``user_codex_auth`` store (spec §Per-user Codex credentials). Returns
       ``None`` when the actor has no connected credential — the caller then
       runs without injected auth (the sandbox falls back to whatever the
       image carries), exactly as in P1.

    Decryption is confined to :func:`neura.codex.auth_store.resolve_auth_json`;
    this function never logs the resolved blob.
    """
    explicit = ctx.get("codex_auth_json")
    if explicit:
        return explicit
    if not actor_user_id:
        return None
    repo = _resolve_codex_auth_repo(ctx)
    if repo is None:
        return None
    from neura.codex import auth_store

    auth_json = await auth_store.resolve_auth_json(repo, actor_user_id)
    if auth_json is None:
        logger.info("coding_session.worker.no_codex_auth", actor_user_id=actor_user_id)
    return auth_json


def _resolve_orchestrator(ctx: dict[str, Any]) -> Any:
    """Return an orchestrator MCP client (injected for tests, else default)."""
    client = ctx.get("orchestrator_client")
    if client is not None:
        return client
    from neura.sandbox import OrchestratorClient

    return OrchestratorClient()


def _resolve_provider(ctx: dict[str, Any]) -> Any:
    """Return a sandbox provider (injected for tests, else the Modal default).

    The default :class:`ModalSandboxProvider` imports ``modal`` lazily inside
    ``run_session`` — constructing it here triggers no real Modal call.
    """
    provider = ctx.get("sandbox_provider")
    if provider is not None:
        return provider
    from neura.sandbox import ModalSandboxProvider

    return ModalSandboxProvider()


async def _safe_progress(
    orchestrator: Any,
    claim_token: str | None,
    linear_issue_id: str | None,
    summary: str,
    *,
    details: str | None = None,
    evidence_refs: list[dict[str, Any]] | None = None,
) -> None:
    """Post progress, swallowing errors so a reporting blip never fails the job."""
    if not claim_token or not linear_issue_id:
        return
    try:
        await orchestrator.record_progress(
            claim_token,
            linear_issue_id,
            summary,
            details=details,
            evidence_refs=evidence_refs,
        )
    except Exception as exc:
        logger.warning("coding_session.progress_failed", summary=summary, error=str(exc))


async def _safe_release(orchestrator: Any, claim_token: str | None, reason: str) -> None:
    """Release the claim, swallowing errors (release is idempotent server-side)."""
    if not claim_token:
        return
    try:
        await orchestrator.release(claim_token, reason)
    except Exception as exc:
        logger.warning("coding_session.release_failed", reason=reason, error=str(exc))


async def process_coding_session(
    ctx: dict[str, Any],
    *,
    code_session_id: str,
) -> dict[str, Any]:
    """Drive one ``code_sessions`` row through claim → sandbox → PR → In Review."""
    settings = get_settings()
    if not settings.CODING_HARNESS_ENABLED:  # pragma: no cover - feature flag
        return {"status": "disabled", "code_session_id": code_session_id}

    repo = _resolve_repo(ctx)
    if repo is None:
        logger.warning("coding_session.worker.db_pool_missing", code_session_id=code_session_id)
        return {"status": "unavailable", "reason": "db_pool_missing"}

    session = await repo.get(code_session_id)
    if session is None:
        logger.warning("coding_session.worker.not_found", code_session_id=code_session_id)
        return {"status": "not_found", "code_session_id": code_session_id}

    # Re-entry guard: never re-run a session that already reached a terminal
    # state (defends against an arq retry re-dispatching finished work).
    existing_status = session.get("status")
    if existing_status in _TERMINAL_STATUSES:
        logger.info(
            "coding_session.worker.already_terminal",
            code_session_id=code_session_id,
            status=existing_status,
        )
        return {"status": str(existing_status), "code_session_id": code_session_id, "noop": True}

    linear_issue_id: str | None = session.get("linear_issue_id")
    actor_user_id: str = session.get("actor_user_id", "")
    repo_full_name: str = session.get("repo_full_name", "")
    branch: str | None = session.get("branch")
    runtime: str = session.get("runtime") or "codex"
    model_config = session.get("model_config") or {}
    prompt = str(model_config.get("prompt") or "Work the assigned Linear issue.")

    orchestrator = _resolve_orchestrator(ctx)
    provider = _resolve_provider(ctx)
    claim_token: str | None = session.get("claim_token")

    # Actor credentials. The per-user Codex auth store (P2 / NEURA-639) is now
    # wired: ``_resolve_codex_auth`` decrypts the actor's connected
    # credential keyed on ``actor_user_id`` (or honors an explicit ctx
    # override for tests). ``github_token`` resolution (GitHub App, keyed on
    # the same actor) remains P1-style (ctx override) until that broker lands.
    github_token: str | None = ctx.get("github_token")
    codex_auth_json: str | None = await _resolve_codex_auth(ctx, actor_user_id)

    # ------------------------------------------------------------------
    # 1) Claim the ticket (only when there is a ticket to claim).
    # ------------------------------------------------------------------
    if linear_issue_id and claim_token is None:
        from neura.sandbox import OrchestratorClientError

        # The reaper releases a claim after heartbeat silence and this job does
        # not heartbeat mid-run, so size the TTL to comfortably outlast the
        # sandbox run (reaper threshold is ~ttl/3 per the orchestrator contract).
        claim_ttl = max(1800, settings.SANDBOX_RUN_TIMEOUT_SECONDS * 3 + 300)
        try:
            claim_token = await orchestrator.claim_ticket(linear_issue_id, ttl_seconds=claim_ttl)
        except OrchestratorClientError as exc:
            if exc.code == "claim:conflict" or "conflict" in str(exc).lower():
                # Another agent already owns the ticket — back off, do not fail.
                logger.info(
                    "coding_session.worker.claim_conflict",
                    code_session_id=code_session_id,
                    linear_issue_id=linear_issue_id,
                )
                await repo.append_event(
                    code_session_id, "session.claim_conflict", {"linear_issue_id": linear_issue_id}
                )
                await repo.set_status(code_session_id, "released", finished_at=_utcnow())
                return {"status": "claim_conflict", "code_session_id": code_session_id}
            return await _fail(
                repo,
                orchestrator,
                code_session_id,
                claim_token=None,
                linear_issue_id=linear_issue_id,
                error={"stage": "claim", "message": str(exc)},
            )
        except Exception as exc:
            return await _fail(
                repo,
                orchestrator,
                code_session_id,
                claim_token=None,
                linear_issue_id=linear_issue_id,
                error={"stage": "claim", "message": str(exc)},
            )
        await repo.set_status(code_session_id, "dispatched", claim_token=claim_token)

    # ------------------------------------------------------------------
    # 2) Mark running + announce start.
    # ------------------------------------------------------------------
    await repo.set_status(code_session_id, "running", started_at=_utcnow())
    await repo.append_event(code_session_id, "session.running", {"runtime": runtime})
    await _safe_progress(
        orchestrator,
        claim_token,
        linear_issue_id,
        "Coding session started",
        details=f"runtime={runtime} repo={repo_full_name}",
    )

    # ------------------------------------------------------------------
    # 3) Run the sandbox behind the provider seam.
    # ------------------------------------------------------------------
    from neura.sandbox import SandboxConfig

    config = SandboxConfig(
        repo_full_name=repo_full_name,
        branch=branch or f"neura/code-session-{code_session_id[:8]}",
        runtime=runtime if runtime in ("codex", "opencode", "pi") else "codex",
        actor_user_id=actor_user_id,
        prompt=prompt,
        github_token=github_token,
        codex_auth_json=codex_auth_json,
    )

    try:
        result = await provider.run_session(config)
    except Exception as exc:
        # The provider contract says run_session must not raise for runtime
        # failures, only for infra errors — treat a raise as a hard failure.
        return await _fail(
            repo,
            orchestrator,
            code_session_id,
            claim_token=claim_token,
            linear_issue_id=linear_issue_id,
            error={"stage": "sandbox", "message": str(exc)},
        )

    # ------------------------------------------------------------------
    # 4) Persist the event stream from the run.
    # ------------------------------------------------------------------
    for sandbox_event in result.events:
        event_type = str(sandbox_event.get("type", "sandbox.event"))
        await repo.append_event(code_session_id, event_type, sandbox_event)

    # ------------------------------------------------------------------
    # 5) Terminal transition.
    # ------------------------------------------------------------------
    if not result.ok:
        return await _fail(
            repo,
            orchestrator,
            code_session_id,
            claim_token=claim_token,
            linear_issue_id=linear_issue_id,
            error={"stage": "runtime", "message": result.error or "sandbox run failed"},
            cost_usd=result.cost_usd,
        )

    fields: dict[str, Any] = {
        "branch": result.branch,
        "pr_url": result.pr_url,
        "finished_at": _utcnow(),
    }
    if result.cost_usd is not None:
        fields["cost_usd"] = result.cost_usd
    await repo.set_status(code_session_id, "in_review", **fields)
    await repo.append_event(
        code_session_id,
        "session.in_review",
        {"pr_url": result.pr_url, "branch": result.branch},
    )

    pr_summary = f"PR opened: {result.pr_url}" if result.pr_url else "Changes pushed"
    evidence_refs = [{"type": "pr", "url": result.pr_url}] if result.pr_url else None
    await _safe_progress(
        orchestrator,
        claim_token,
        linear_issue_id,
        pr_summary,
        details=result.last_message or result.diff_stat or None,
        evidence_refs=evidence_refs,
    )
    await _safe_release(orchestrator, claim_token, "in_review")

    logger.info(
        "coding_session.worker.complete",
        code_session_id=code_session_id,
        pr_url=result.pr_url,
        branch=result.branch,
    )
    return {
        "status": "in_review",
        "code_session_id": code_session_id,
        "pr_url": result.pr_url,
        "branch": result.branch,
    }


async def _fail(
    repo: Any,
    orchestrator: Any,
    code_session_id: str,
    *,
    claim_token: str | None,
    linear_issue_id: str | None,
    error: dict[str, Any],
    cost_usd: float | None = None,
) -> dict[str, Any]:
    """Persist ``status=failed`` + error, announce, release the claim."""
    fields: dict[str, Any] = {"error": error, "finished_at": _utcnow()}
    if cost_usd is not None:
        fields["cost_usd"] = cost_usd
    await repo.set_status(code_session_id, "failed", **fields)
    await repo.append_event(code_session_id, "session.failed", error)
    await _safe_progress(
        orchestrator,
        claim_token,
        linear_issue_id,
        "Coding session failed",
        details=f"{error.get('stage', 'unknown')}: {error.get('message', '')}",
    )
    await _safe_release(orchestrator, claim_token, "failed")
    logger.warning("coding_session.worker.failed", code_session_id=code_session_id, error=error)
    return {"status": "failed", "code_session_id": code_session_id, "error": error}
