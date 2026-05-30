"""Runtime types shared across the automations runner and kinds.

* :class:`Brief` — the typed structured payload returned by an
  :class:`~neura.automations.base.AutomationKind`. Stored as a single
  assistant message with ``content_type='structured_brief'`` per
  ADR-0019 §3.
* :class:`RunContext` — what every kind sees inside ``run(ctx)``: the
  validated inputs, the resolved model config, the chat handle, a
  KV scratchpad, and the langfuse macro-span identifiers.
* :class:`ChatHandle` — narrow protocol the runner injects into the
  kind so tool calls and final messages persist to the linked
  conversation without the kind needing to know about the repository.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from neura.automations.base import BriefBlock, ModelConfig, ToolGrants

if TYPE_CHECKING:
    from neura.automations.observability import AutomationTraceHandle


@runtime_checkable
class ChatHandle(Protocol):
    """Narrow surface the runner gives to a kind for writing messages.

    Implementations live in :mod:`neura.automations.runner` and wrap
    the :class:`~neura.db.repositories.conversation_repo.ConversationRepository`.
    Each method is async and silently no-ops if persistence isn't
    configured (e.g. unit tests with the in-memory fake) — this is the
    same posture the existing chat agent takes when the repo is None.
    """

    async def write_tool_use(
        self,
        *,
        call_id: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> None: ...

    async def write_tool_result(
        self,
        *,
        call_id: str,
        result: Any,
        error: dict[str, Any] | None = None,
    ) -> None: ...

    async def write_assistant(
        self,
        *,
        content: str,
        model: str | None = None,
        finish_reason: str | None = None,
    ) -> None: ...

    async def write_structured_brief(self, *, brief: Brief, model: str | None = None) -> int:
        """Persist the final brief and return the message_id."""
        ...

    async def write_system(self, *, content: str) -> None:
        """Persist a system-level message (e.g. the two-strike retry guidance)."""
        ...


@runtime_checkable
class KVStore(Protocol):
    """Tiny key/value scratchpad scoped to one automation.

    Implementations are backed by Redis with the
    ``automation:{automation_id}:state`` namespace. The runner injects
    a configured instance into ``RunContext.state``. Values are JSON
    strings; callers must serialize themselves.
    """

    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, *, ttl_seconds: int | None = None) -> None: ...
    async def delete(self, key: str) -> None: ...


class RunContext(BaseModel):
    """Everything an :meth:`AutomationKind.run` invocation needs.

    Constructed by the runner just before the kind is invoked. The kind
    treats this object as read-mostly: ``inputs``, ``model``, and
    ``tool_grants`` are the validated config; ``chat``, ``state``, and
    ``trace`` are the side-effect surfaces.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    automation_id: str
    automation_run_id: str
    inputs: BaseModel
    model: ModelConfig
    tool_grants: ToolGrants
    chat: ChatHandle
    state: KVStore
    trace: AutomationTraceHandle
    fan_out_context: dict[str, Any] | None = None
    # The Neura user the run's brief belongs to — the *resolved* owner
    # (fan-out child → the per-person ``user_id``; leaf run → the
    # automation owner or the org-service user). Kinds that read
    # owner-scoped data (e.g. the to-do layer) gate every query on this.
    # Optional + ``None`` default so it is purely additive: existing
    # kinds that never touch owner-scoped storage ignore it.
    owner_user_id: str | None = None
    # The shared ``DatabasePool`` the runner is already using for its own
    # repositories. Threaded through (additively, ``None`` default) so a
    # kind that reads from Postgres — like ``TodoDailyBrief`` — can build
    # its repository without standing up a second pool. Typed ``Any`` to
    # avoid a hard import of the DB layer into this runtime-types module
    # (``arbitrary_types_allowed`` already covers the chat/state/trace
    # handles the same way).
    db_pool: Any | None = None


# ---------------------------------------------------------------------------
# Brief container — typed JSON payload returned by every kind.
# ---------------------------------------------------------------------------


class Brief(BaseModel):
    """A structured automation brief.

    ``blocks`` is a heterogeneous list whose member types are declared
    by the kind via ``AutomationKind.block_types``. The runner builds
    a per-run validator over those types so a kind's brief can be
    validated end-to-end even though the static type is just
    ``list[BriefBlock]`` here. See ADR-0019 §3 for the rationale.
    """

    blocks: list[BriefBlock] = Field(default_factory=list)


def build_brief_validator(block_types: list[type[BriefBlock]]) -> type[BaseModel]:
    """Build a Pydantic validator model for a kind's union of block types.

    The returned model has a single ``blocks`` field typed as a
    discriminated union over the kind's ``block_types``. The runner
    calls ``model_validate`` on this dynamic class to enforce the
    contract spec §Brief blocks lays out — without the union the
    framework cannot tell one kind's ``ship_summary`` block from
    another kind's ``ship_summary`` block.

    The discriminator MUST be the field named ``type`` on every block.
    """
    if not block_types:
        # Degenerate case: a kind with no declared block types accepts
        # only an empty brief. Useful for unit tests of the runner
        # itself.
        union_type: Any = BriefBlock
    elif len(block_types) == 1:
        union_type = block_types[0]
    else:
        # Build the discriminated union dynamically.
        # ``Annotated[Union[...], Field(discriminator='type')]`` is the
        # canonical Pydantic v2 way to validate this shape.
        union_inner: Any = block_types[0]
        for cls in block_types[1:]:
            union_inner = union_inner | cls
        union_type = Annotated[union_inner, Field(discriminator="type")]

    class _BriefValidator(BaseModel):
        blocks: list[union_type]  # type: ignore[valid-type]

    return _BriefValidator
