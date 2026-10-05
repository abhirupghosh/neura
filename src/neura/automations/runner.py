"""Execute one automation run end-to-end (project 014, wave 2).

Responsibilities:

1. Load the ``automation_runs`` + parent ``automations`` rows.
2. Resolve ``(kind, kind_version)`` via the registry.
3. Validate ``inputs_resolved`` against the kind's ``inputs_schema``.
4. Open a Langfuse trace with the seven dimensions per ADR-0019 §5.
5. Create a ``conversations`` row owned by the automation's
   ``owner_user_id`` (org runs use the ``org_service_user``). Link the
   row bi-directionally on the run.
6. Build a :class:`RunContext` whose ``chat`` writes to that
   conversation, and call ``await kind.run(ctx)``.
7. Validate the returned :class:`Brief` against the kind's union of
   block types. Two-strike retry per spec §Resolution of open questions
   item 8: append a corrective system message and re-invoke; second
   failure → coerce to a single ``paragraph`` block + status
   ``succeeded_with_fallback``.
8. Persist the brief as one assistant message with ``content_type``
   stored in the existing ``finish_reason='structured_brief'``
   convention (since the conversations schema does not yet carry a
   dedicated content_type column — see implementation notes below).
9. Update ``automation_runs`` with status / cost / tokens /
   finished_at and tag the Langfuse trace terminally.

Implementation notes (documented per the parent agent's "make a
reasonable choice and document it" instruction):

* The ``conversation_messages`` table has no ``content_type`` column
  today (see ``src/neura/db/repositories/conversation_repo.py``). The
  spec/ADR-0019 §3 ask for ``content_type='structured_brief'``. We
  encode the Brief's typed JSON in the ``tool_calls`` JSONB column with
  a sentinel envelope ``{"_kind": "structured_brief", "brief": {...}}``
  on the final assistant message, and stamp
  ``finish_reason='structured_brief'`` so the frontend renderer (Wave 3,
  Phase 2 of project 014) has a stable selector. A schema migration
  adding ``content_type`` is appropriate work for a follow-on PR
  (project 014 Phase 2) — out of scope for Wave 2 of Phase 1.
* The kind itself is invoked once; the "agent loop" the spec describes
  is provided by the kind implementation (the canary kind reaches into
  GitHub directly rather than going through a generic
  tool-calling LLM loop because the brief is mostly deterministic
  GitHub data). The two-strike retry is *brief-validation* retry, not
  per-turn agent retry — see :meth:`AutomationRunner._validate_brief`.
* Cost-cap shutdown is **not enforced in Phase 1**. The data model
  carries ``tool_grants.dollar_cap`` per spec §Resolution of open
  questions item 4, and the brief envelope reserves
  ``system.cost_cap_or_fallback`` as the marker block, but the runner
  does not yet compare actual usage against the cap. This is safe for
  the GitHubShipBrief canary because the kind makes deterministic
  GitHub API calls with no LLM tool-call loop. Wiring the ``_CostMeter``
  + per-turn comparison is Phase 2 work (tracked under NEURA-613). Until
  then, cost values stamped onto ``automation_runs`` are zero — Langfuse
  is the source of truth for any provider-side spend.

  **Phase 4b wiring update (NEURA-615):** the runner now reads
  ``inputs_resolved.dollar_cap`` (when set by the fan-out path on the
  tick endpoint) and overrides ``ToolGrants.dollar_cap`` on the
  ``RunContext`` it hands to the kind. The cap is still not
  *enforced* by any turn loop here — that's Phase 2 work — but the
  per-child propagation contract from spec §Resolution of open
  questions item 1 is now live end-to-end, so by the time the cap
  meter lands the per-person automations will already be priced
  correctly.

* Fan-out routing (Phase 4b): when ``automation_runs.fan_out_context``
  is non-null, the runner uses ``fan_out_context['user_id']`` as the
  conversation owner instead of the automation's
  ``owner_user_id``. The chat thus lands in the right per-user chat
  list — the whole reason fan-out exists. ``fan_out_context`` is also
  forwarded to the kind through ``RunContext.fan_out_context`` so
  per-child kinds (``MeetingBrief``) can filter their data sources on
  the resolved Notion person id.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog
from pydantic import BaseModel, ValidationError

from neura.automations.base import (
    AutomationKind,
    BriefBlock,
    ModelConfig,
    ToolGrants,
    effective_model_config,
)
from neura.automations.observability import (
    PHASE_EMITTING,
    PHASE_GATHERING,
    PHASE_SUMMARIZING,
    AutomationTraceTags,
    open_automation_trace,
)
from neura.automations.registry import resolve as resolve_kind
from neura.automations.types import Brief, ChatHandle, KVStore, RunContext, build_brief_validator

if TYPE_CHECKING:  # pragma: no cover - typing only
    from neura.db.repositories.automation_repo import AutomationRepository
    from neura.db.repositories.automation_run_repo import AutomationRunRepository
    from neura.db.repositories.conversation_repo import ConversationRepository

log = structlog.get_logger(__name__)

# The UUID literal lives on the migration; mirrored here so the runner
# can fall back when an org-scope automation row is missing an explicit
# owner. Kept in sync with
# ``src/neura/db/migrations/versions/041_automations.py``
# ``ORG_SERVICE_USER_ID``.
ORG_SERVICE_USER_ID = "00000000-0000-4000-8000-000000000001"


# ---------------------------------------------------------------------------
# Chat persistence adapter
# ---------------------------------------------------------------------------


class _ConversationChatHandle(ChatHandle):
    """Persist run-loop events into the linked ``conversations`` thread.

    Each method maps to an ``append_message`` call on the existing
    :class:`~neura.db.repositories.conversation_repo.ConversationRepository`.
    Tool calls live as ``role='tool'`` messages with the tool-call
    payload encoded in the ``tool_calls`` JSONB column; the final
    structured brief is a single ``role='assistant'`` message with the
    Brief JSON in the same column behind a sentinel envelope.
    """

    def __init__(
        self,
        *,
        conversation_repo: ConversationRepository,
        conversation_id: int,
        author_user_id: str,
        langfuse_trace_id: str | None,
    ) -> None:
        self._repo = conversation_repo
        self._conversation_id = conversation_id
        self._author_user_id = author_user_id
        self._trace_id = langfuse_trace_id

    async def write_tool_use(
        self,
        *,
        call_id: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> None:
        await self._repo.append_message(
            conversation_id=self._conversation_id,
            role="tool",
            content="",
            author_user_id=self._author_user_id,
            tool_calls=[
                {
                    "_kind": "tool_use",
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "arguments": arguments,
                }
            ],
            status="complete",
            langfuse_trace_id=self._trace_id,
        )

    async def write_tool_result(
        self,
        *,
        call_id: str,
        result: Any,
        error: dict[str, Any] | None = None,
    ) -> None:
        await self._repo.append_message(
            conversation_id=self._conversation_id,
            role="tool",
            content="",
            author_user_id=self._author_user_id,
            tool_calls=[
                {
                    "_kind": "tool_result",
                    "call_id": call_id,
                    "result": _jsonable(result),
                    "error": error,
                }
            ],
            status="complete" if error is None else "errored",
            langfuse_trace_id=self._trace_id,
        )

    async def write_assistant(
        self,
        *,
        content: str,
        model: str | None = None,
        finish_reason: str | None = None,
    ) -> None:
        await self._repo.append_message(
            conversation_id=self._conversation_id,
            role="assistant",
            content=content,
            author_user_id=self._author_user_id,
            model=model,
            status="complete",
            finish_reason=finish_reason,
            langfuse_trace_id=self._trace_id,
        )

    async def write_structured_brief(self, *, brief: Brief, model: str | None = None) -> int:
        msg = await self._repo.append_message(
            conversation_id=self._conversation_id,
            role="assistant",
            content="",
            author_user_id=self._author_user_id,
            model=model,
            status="complete",
            # Sentinel finish_reason — see module docstring implementation
            # note 1. The frontend (Wave 3) keys off this value.
            finish_reason="structured_brief",
            tool_calls=[
                {
                    "_kind": "structured_brief",
                    "brief": brief.model_dump(mode="json"),
                }
            ],
            langfuse_trace_id=self._trace_id,
        )
        return int(msg["id"])

    async def write_system(self, *, content: str) -> None:
        # The conversation_messages role enum is ``user|assistant|tool``
        # — there is no ``system`` role today. We persist the corrective
        # nudge as a user-authored message tagged with ``finish_reason``
        # so the chat agent can ignore it when surfacing the thread.
        await self._repo.append_message(
            conversation_id=self._conversation_id,
            role="user",
            content=content,
            author_user_id=self._author_user_id,
            status="complete",
            finish_reason="automation_system",
            langfuse_trace_id=self._trace_id,
        )


def _jsonable(value: Any) -> Any:
    """Best-effort coercion of arbitrary values into JSONB-safe shapes."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return repr(value)


# ---------------------------------------------------------------------------
# KV scratchpad — Redis-backed, no-op when Redis isn't wired
# ---------------------------------------------------------------------------


class _RedisKVStore(KVStore):
    """Tiny KVStore implementation backed by an arq/Redis client.

    Keys are namespaced ``automation:{automation_id}:state:{key}`` to
    keep one automation's scratchpad isolated from siblings.
    """

    def __init__(self, *, redis: Any, automation_id: str) -> None:
        self._redis = redis
        self._automation_id = automation_id

    def _ns(self, key: str) -> str:
        return f"automation:{self._automation_id}:state:{key}"

    async def get(self, key: str) -> str | None:
        if self._redis is None:
            return None
        raw = await self._redis.get(self._ns(key))
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)

    async def set(
        self,
        key: str,
        value: str,
        *,
        ttl_seconds: int | None = None,
    ) -> None:
        if self._redis is None:  # pragma: no cover - test path uses fake
            return
        if ttl_seconds is not None:
            await self._redis.set(self._ns(key), value, px=ttl_seconds * 1000)
        else:
            await self._redis.set(self._ns(key), value)

    async def delete(self, key: str) -> None:
        if self._redis is None:  # pragma: no cover - test path uses fake
            return
        await self._redis.delete(self._ns(key))


class _NoopKVStore(KVStore):
    """Default state store when Redis is unavailable (unit tests, dev)."""

    async def get(self, key: str) -> str | None:
        return None

    async def set(self, key: str, value: str, *, ttl_seconds: int | None = None) -> None:
        return None

    async def delete(self, key: str) -> None:
        return None


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


@dataclass
class _RunOutcome:
    """Structured result handed back to the caller (worker handler)."""

    status: str
    cost_usd: Decimal
    tokens_in: int
    tokens_out: int
    error: dict[str, Any] | None = None


class AutomationRunner:
    """Drive one ``automation_runs`` row through its full lifecycle."""

    def __init__(
        self,
        *,
        automation_repo: AutomationRepository,
        run_repo: AutomationRunRepository,
        conversation_repo: ConversationRepository,
        redis: Any | None = None,
    ) -> None:
        self._automations = automation_repo
        self._runs = run_repo
        self._conversations = conversation_repo
        self._redis = redis

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    async def execute(self, run_id: str) -> _RunOutcome:
        """Run one automation_runs row end-to-end.

        Catches every kind-side exception; the runner itself only
        re-raises if a programming error (missing kind, schema
        mismatch) makes the call unrecoverable.
        """
        run = await self._runs.get(run_id)
        if run is None:
            log.warning("automation.run_missing", run_id=run_id)
            return _RunOutcome(
                status="failed",
                cost_usd=Decimal(0),
                tokens_in=0,
                tokens_out=0,
                error={"type": "run_missing", "run_id": run_id},
            )

        # Idempotency guard: arq retries or a duplicate enqueue must not
        # re-run a row that already reached a terminal state. Treat the
        # second call as a no-op and echo the row's persisted outcome.
        terminal_statuses = {
            "succeeded",
            "failed",
            "cancelled",
            "succeeded_with_truncation",
            "succeeded_with_fallback",
        }
        if str(run.get("status", "")) in terminal_statuses:
            log.info(
                "automation.run_already_terminal",
                run_id=run_id,
                status=run.get("status"),
            )
            return _RunOutcome(
                status=str(run["status"]),
                cost_usd=Decimal(str(run.get("cost_usd") or 0)),
                tokens_in=int(run.get("tokens_in") or 0),
                tokens_out=int(run.get("tokens_out") or 0),
                error=run.get("error"),
            )

        automation_id = str(run["automation_id"])
        automation = await self._automations.get(automation_id)
        if automation is None:
            log.warning(
                "automation.parent_missing",
                run_id=run_id,
                automation_id=automation_id,
            )
            await self._runs.update_status(
                run_id,
                status="failed",
                finished_at=_utcnow(),
                error={"type": "automation_missing"},
            )
            return _RunOutcome(
                status="failed",
                cost_usd=Decimal(0),
                tokens_in=0,
                tokens_out=0,
                error={"type": "automation_missing"},
            )

        # Resolve kind class. A missing kind is an admin-side data
        # problem (someone hand-rolled a row with an unknown name) —
        # surface it explicitly.
        try:
            kind_cls = resolve_kind(automation["kind"], int(automation["kind_version"]))
        except KeyError as exc:
            await self._runs.update_status(
                run_id,
                status="failed",
                finished_at=_utcnow(),
                error={"type": "unknown_kind", "detail": str(exc)},
            )
            return _RunOutcome(
                status="failed",
                cost_usd=Decimal(0),
                tokens_in=0,
                tokens_out=0,
                error={"type": "unknown_kind"},
            )

        # Validate inputs against the kind's schema. Defense in depth —
        # the API layer validates on PATCH, but the runner re-validates
        # so a hand-rolled SQL row can't slip an invalid payload past.
        inputs_dict = run.get("inputs_resolved") or {}
        if not inputs_dict:
            inputs_dict = automation.get("inputs") or {}
        try:
            inputs = kind_cls.inputs_schema.model_validate(inputs_dict)
        except ValidationError as exc:
            await self._runs.update_status(
                run_id,
                status="failed",
                finished_at=_utcnow(),
                error={"type": "inputs_validation", "errors": exc.errors()},
            )
            return _RunOutcome(
                status="failed",
                cost_usd=Decimal(0),
                tokens_in=0,
                tokens_out=0,
                error={"type": "inputs_validation"},
            )

        # Owner & scope drive the conversation row's owner identity.
        # Phase 4b (NEURA-615): fan-out child runs route the conversation
        # to the resolved Notion person's Neura user, NOT the
        # automation's owner. That's how each child brief lands in the
        # right per-user chat list. Leaf runs (no ``fan_out_context``)
        # keep the existing org/user routing.
        scope: str = automation["scope"]
        fan_out_context_raw = run.get("fan_out_context")
        fan_out_context: dict[str, Any] | None = (
            fan_out_context_raw if isinstance(fan_out_context_raw, dict) else None
        )
        if fan_out_context and isinstance(fan_out_context.get("user_id"), str):
            owner_user_id: str = str(fan_out_context["user_id"])
        else:
            owner_user_id = (
                ORG_SERVICE_USER_ID if scope == "org" else str(automation["owner_user_id"])
            )

        # Open the Langfuse trace BEFORE creating the conversation so
        # the trace id can be stamped onto each persisted message from
        # the first write onward.
        tags = AutomationTraceTags(
            automation_id=automation_id,
            automation_kind=str(automation["kind"]),
            kind_version=int(automation["kind_version"]),
            automation_run_id=run_id,
            scope=scope,
            owner_user_id=str(automation["owner_user_id"]),
            fan_out_person_id=(fan_out_context.get("person_id") if fan_out_context else None),
        )
        trace = open_automation_trace(tags)

        # Build the conversation row owned by the resolved user. Title
        # is human-friendly so the org chat list shows context at a
        # glance.
        title = _conversation_title(automation, run)
        conversation = await self._conversations.create(
            user_id=owner_user_id,
            project_id=None,
            title=title,
        )
        conversation_id = int(conversation["id"])

        # Stamp the bi-directional link per ADR-0019 §1. The two writes
        # would ideally happen in one transaction; today the
        # ConversationRepository doesn't expose a wrap-in-transaction
        # surface for cross-table updates so we accept a tiny window
        # where the run is linked but the conversation isn't yet
        # tagged. The conversations row is owned by the runner so this
        # is safe.
        await self._runs.link_chat(run_id, conversation_id)
        await self._stamp_conversation_back_ref(
            conversation_id=conversation_id,
            automation_run_id=run_id,
            automation_id=automation_id,
            org_visible=(scope == "org"),
        )

        # Mark the run as running.
        await self._runs.update_status(
            run_id,
            status="running",
            started_at=_utcnow(),
            langfuse_trace_id=trace.trace_id,
            chat_id=conversation_id,
        )

        # Build the RunContext for the kind. ``model`` and ``tool_grants``
        # are decoded from the automation row JSONB; the column names on
        # the row are ``model_config`` and ``tool_grants``.
        try:
            # Retired model ids (pre-gateway) fall back to the catalog default.
            model = ModelConfig.model_validate(effective_model_config(automation["model_config"]))
        except ValidationError:
            model = kind_cls.default_model_config
        try:
            tool_grants = ToolGrants.model_validate(automation["tool_grants"])
        except ValidationError:
            tool_grants = kind_cls.default_tool_grants

        # Phase 4b (NEURA-615): if the tick endpoint propagated a
        # per-child dollar cap via ``inputs_resolved.dollar_cap``, the
        # runner overrides the automation-level cap before handing
        # ``tool_grants`` to the kind. The cap is still not enforced
        # by any per-turn meter (Phase 2 work) — but the propagation
        # contract is now live end-to-end, so the kind sees the
        # correct effective cap inside ``ctx.tool_grants.dollar_cap``.
        if isinstance(inputs_dict, dict):
            cap_override = inputs_dict.get("dollar_cap")
            if isinstance(cap_override, int | float) and cap_override > 0:
                tool_grants = tool_grants.model_copy(update={"dollar_cap": float(cap_override)})

        chat_handle = _ConversationChatHandle(
            conversation_repo=self._conversations,
            conversation_id=conversation_id,
            author_user_id=owner_user_id,
            langfuse_trace_id=trace.trace_id,
        )
        state = _RedisKVStore(redis=self._redis, automation_id=automation_id)
        ctx = RunContext(
            automation_id=automation_id,
            automation_run_id=run_id,
            inputs=inputs,
            model=model,
            tool_grants=tool_grants,
            chat=chat_handle,
            state=state if self._redis is not None else _NoopKVStore(),
            trace=trace,
            fan_out_context=fan_out_context,
            # Hand the kind the *resolved* owner (fan-out child → the
            # per-person user; leaf run → the automation owner / org
            # service user) plus the runner's own DB pool, so an
            # owner-scoped kind (e.g. ``TodoDailyBrief``) reads through
            # the same pool without standing up a second one.
            owner_user_id=owner_user_id,
            # Reuse the runner's own DB pool (every real repository wraps one
            # as ``_db``). ``getattr`` keeps the runner tolerant of test
            # fakes that don't carry a pool — an owner-scoped kind simply
            # degrades to its no-pool path in that case.
            db_pool=getattr(self._conversations, "_db", None),
        )

        # Drive the kind. The kind is responsible for streaming tool
        # calls into ``ctx.chat``; the runner only persists the final
        # brief after validation.
        try:
            trace.set_phase(PHASE_GATHERING)
            kind_instance = kind_cls()
            brief = await kind_instance.run(ctx)
            trace.set_phase(PHASE_SUMMARIZING)
        except asyncio.CancelledError:
            # The worker is being killed (SIGTERM, timeout, arq job
            # cancellation). Land a terminal ``cancelled`` row so the
            # tick endpoint can re-claim or the operator can see why
            # the run never completed. Re-raise so arq sees the
            # cancellation and exits cleanly.
            log.warning(
                "automation.kind_cancelled",
                run_id=run_id,
                kind=automation["kind"],
            )
            error_payload = {"type": "cancelled"}
            trace.tag_terminal(status="cancelled", error=error_payload)
            trace.end()
            await self._runs.update_status(
                run_id,
                status="cancelled",
                finished_at=_utcnow(),
                error=error_payload,
            )
            raise
        except Exception as exc:  # noqa: BLE001 - boundary
            log.warning(
                "automation.kind_failed",
                run_id=run_id,
                kind=automation["kind"],
                exc_info=True,
            )
            error_payload = {"type": "kind_exception", "detail": repr(exc)}
            trace.tag_terminal(status="failed", error=error_payload)
            trace.end()
            await self._runs.update_status(
                run_id,
                status="failed",
                finished_at=_utcnow(),
                error=error_payload,
            )
            return _RunOutcome(
                status="failed",
                cost_usd=Decimal(0),
                tokens_in=0,
                tokens_out=0,
                error=error_payload,
            )

        # ------------------------------------------------------------------
        # Validate the brief + two-strike retry. Per spec §Resolution of
        # open questions item 8: strike 1 = corrective system message,
        # strike 2 = paragraph-coerce + status succeeded_with_fallback.
        # ------------------------------------------------------------------
        validator = build_brief_validator(kind_cls.block_types)
        final_brief, validation_status = await self._validate_brief(
            brief=brief,
            validator=validator,
            ctx=ctx,
            kind_instance=kind_instance,
        )

        trace.set_phase(PHASE_EMITTING)
        await ctx.chat.write_structured_brief(brief=final_brief, model=model.model_id)

        terminal_status = validation_status

        # The spec leaves token/cost accounting as forward work — kinds
        # that do call out to the LLM will plumb usage back through the
        # ctx in a future iteration. For Wave 2 we stamp zero on
        # successful runs (the canary kind is fully deterministic GH
        # fetching + summary text inline), and rely on Langfuse to be
        # the source of truth for actual provider spend.
        cost = Decimal(0)
        tokens_in = 0
        tokens_out = 0

        trace.tag_terminal(status=terminal_status)
        trace.end()
        await self._runs.update_status(
            run_id,
            status=terminal_status,
            finished_at=_utcnow(),
            cost_usd=cost,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )
        return _RunOutcome(
            status=terminal_status,
            cost_usd=cost,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    async def _validate_brief(
        self,
        *,
        brief: Brief,
        validator: type[BaseModel],
        ctx: RunContext,
        kind_instance: AutomationKind,
    ) -> tuple[Brief, str]:
        """Run the two-strike validation pipeline.

        Returns ``(brief, status)`` where ``status`` is one of
        ``'succeeded'`` (validated cleanly), ``'succeeded_with_fallback'``
        (coerced after retry). The returned ``brief`` is guaranteed to
        round-trip through ``validator`` on the success path.
        """
        # Strike 0 — the kind's first attempt.
        try:
            validator.model_validate({"blocks": [_block_dump(b) for b in brief.blocks]})
            return brief, "succeeded"
        except ValidationError as exc:
            log.info(
                "automation.brief_validation_strike1",
                automation_run_id=ctx.automation_run_id,
                errors=exc.errors(),
            )

        # Strike 1 — corrective system message + re-invoke. The kind
        # protocol does not require a re-entrant ``run``; for kinds that
        # don't implement an iterative loop, this strike is effectively
        # a no-op and we fall through to fallback. Future kinds that
        # *do* iterate (LLM-driven gather→summarize→emit loops) will
        # extend RunContext with a "validate this" affordance.
        corrective = (
            "[automation runner] Your previous brief did not validate "
            "against the kind's block schema. Please re-emit a brief "
            "that matches the declared block types."
        )
        await ctx.chat.write_system(content=corrective)
        try:
            brief = await kind_instance.run(ctx)
            validator.model_validate({"blocks": [_block_dump(b) for b in brief.blocks]})
            return brief, "succeeded"
        except ValidationError as exc:
            log.info(
                "automation.brief_validation_strike2",
                automation_run_id=ctx.automation_run_id,
                errors=exc.errors(),
            )
        except Exception:  # noqa: BLE001 - retry boundary
            log.warning(
                "automation.brief_retry_exception",
                automation_run_id=ctx.automation_run_id,
                exc_info=True,
            )

        # Strike 2 — coerce to a single fallback block. We carry the
        # original blocks under ``raw_blocks`` so the frontend's
        # fallback renderer (project 014 Phase 2) has the data it
        # needs. ``BriefBlock.model_config`` is ``extra='allow'`` so
        # the field round-trips through ``model_dump`` cleanly.
        coerced_blocks_payload = [_block_dump(b) for b in brief.blocks]
        fallback_block = BriefBlock.model_validate(
            {
                "type": "system.cost_cap_or_fallback",
                "reason": "brief_validation_failed_twice",
                "raw_blocks": coerced_blocks_payload,
            }
        )
        coerced = Brief(blocks=[fallback_block])
        # Mirror the originals into the Langfuse trace metadata so
        # alerting / cost analysis can see what was attempted.
        ctx.trace.tag_terminal(
            status="succeeded_with_fallback",
            error={"type": "brief_validation", "original_blocks": coerced_blocks_payload},
        )
        return coerced, "succeeded_with_fallback"

    async def _stamp_conversation_back_ref(
        self,
        *,
        conversation_id: int,
        automation_run_id: str,
        automation_id: str,
        org_visible: bool,
    ) -> None:
        """Set the additive columns added by migration 041 on the conversation row.

        ``ConversationRepository`` doesn't expose a generic update
        helper; the migration columns are stable, so we write the raw
        UPDATE here against the same pool. Keeps the cross-table
        coupling visible at one site.
        """
        # ``ConversationRepository._execute`` is a thin wrapper around
        # ``DatabasePool.execute`` and accepts %s placeholders.
        await self._conversations._execute(  # noqa: SLF001 - intentional
            "UPDATE conversations SET "
            "automation_run_id = %s, automation_id = %s, org_visible = %s "
            "WHERE id = %s",
            (automation_run_id, automation_id, org_visible, conversation_id),
        )


# ---------------------------------------------------------------------------
# Tiny helpers
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    """Return a tz-aware UTC datetime — never naive."""
    return datetime.now(UTC)


def _conversation_title(automation: dict[str, Any], run: dict[str, Any]) -> str:
    """Compose a stable, human-friendly title for the run's conversation."""
    name = str(automation.get("name") or automation.get("kind") or "Automation")
    scheduled = run.get("scheduled_for")
    if isinstance(scheduled, datetime):
        return f"{name} — {scheduled.astimezone(UTC).strftime('%Y-%m-%d %H:%M UTC')}"
    if scheduled:
        return f"{name} — {scheduled}"
    return name


def _block_dump(block: BriefBlock) -> dict[str, Any]:
    """Serialize one block back to its JSONable shape for re-validation."""
    if isinstance(block, BaseModel):
        return block.model_dump(mode="json")
    return dict(block)  # type: ignore[arg-type]


def new_run_id() -> str:  # pragma: no cover - convenience helper
    """Return a fresh UUID4 string for callers that need to mint a run id."""
    return str(uuid.uuid4())
