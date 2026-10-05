"""Base classes for the Automations primitive (project 014).

Per ADR-0020 §1 (`docs/decisions/0020-hybrid-automation-recipe-storage.md`),
each automation *kind* is a versioned ``AutomationKind`` subclass; each
instance is a row in the ``automations`` table that binds a kind to
inputs, schedule, model config, and tool grants. The runner resolves the
``(kind, kind_version)`` pair to a class at execution time and calls
``await kind.run(ctx)``.

Per ADR-0019 §3 (`docs/decisions/0019-automation-run-is-a-chat.md`) the
return value is a :class:`Brief` — a Pydantic discriminated union of
:class:`BriefBlock` members declared by the kind's ``block_types``
ClassVar. The runner validates the agent's final message against this
union; failures trigger the two-strike retry path documented in spec
§Resolution of open questions item 8.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from neura.llm.models import BACKGROUND_MODEL, is_supported_model

if TYPE_CHECKING:
    from neura.automations.types import Brief, RunContext


class ModelConfig(BaseModel):
    """Per-automation model selection and decoding parameters.

    Mirrors the ``automations.model_config`` JSONB column shape and the
    project spec §Default model contract. Defaults to GPT-6 Luna
    (``neura.llm.models.BACKGROUND_MODEL``) — the catalog's background model,
    served through the Vercel AI Gateway. ``model_id`` and ``fallback_model``
    must be catalog ids; stored rows naming a retired model are normalized by
    :func:`effective_model_config` at read time.
    """

    # Avoid colliding with Pydantic's protected ``model_`` namespace —
    # this *is* the model_config column, not Pydantic's config slot.
    model_config = ConfigDict(protected_namespaces=())

    provider: str = "openai"
    model_id: str = BACKGROUND_MODEL
    reasoning_effort: Literal["low", "medium", "high"] | None = "medium"
    max_output_tokens: int = 4096
    fallback_model: str | None = None


class ToolGrants(BaseModel):
    """Per-automation tool budget envelope.

    ``dollar_cap`` is the hard ceiling enforced by the runner between
    turns (spec §Resolution of open questions item 4). ``mcp_servers``
    is the allowlist of MCP server names the kind may call;
    ``per_server_budget`` lets a kind sub-divide the cap by server.
    """

    mcp_servers: list[str] = Field(default_factory=list)
    per_server_budget: dict[str, float] = Field(default_factory=dict)
    dollar_cap: float = 1.0


def default_model_config() -> ModelConfig:
    """Return the org-wide default ``ModelConfig`` (GPT-6 Luna)."""
    return ModelConfig()


def effective_model_config(raw: Any) -> dict[str, Any]:
    """Normalize a stored ``automations.model_config`` blob against the model catalog.

    A ``model_id`` that is no longer in the catalog (DeepSeek V4 Pro and the other
    pre-gateway OpenRouter ids) falls back to the default model, with the matching
    ``provider``; a retired ``fallback_model`` is dropped. Every other field —
    including a per-automation catalog override — is kept as stored, and a blob
    with no ``model_id`` is left for :class:`ModelConfig` defaults to fill.
    """
    config = dict(raw) if isinstance(raw, dict) else {}
    model_id = config.get("model_id")
    if model_id is not None and not is_supported_model(model_id):
        default = ModelConfig()
        config["model_id"] = default.model_id
        config["provider"] = default.provider
    fallback = config.get("fallback_model")
    if fallback is not None and not is_supported_model(fallback):
        config["fallback_model"] = None
    return config


def default_tool_grants() -> ToolGrants:
    """Return the org-wide default ``ToolGrants`` (no MCP, $1 cap)."""
    return ToolGrants()


class BriefBlock(BaseModel):
    """Base class for a single block inside a structured brief.

    Concrete subclasses declare a ``type: Literal['<kind_name>.<block>']``
    discriminator so Pydantic can validate a heterogeneous list of
    blocks against the kind's union. The discriminator MUST be namespaced
    by the kind to avoid collisions across kinds rendered by the same
    frontend ``BriefBlockRegistry``.
    """

    # Allow extra fields on the base so the fallback path (which uses
    # the bare ``BriefBlock`` synthetic ``system.cost_cap_or_fallback``)
    # can stash the original blocks under ``raw_blocks`` without each
    # kind needing to opt in.
    model_config = ConfigDict(extra="allow")

    # The discriminator literal lives on the concrete subclass; declared
    # here only as a typing hint so static type-checkers see the
    # attribute on the base.
    type: str


class AutomationKind(ABC):
    """Abstract base for one versioned automation recipe.

    Per ADR-0020 §1 and spec §AutomationKind interface:

    * ``name`` + ``version`` are the registry key.
    * ``inputs_schema`` is a Pydantic model class — the runner validates
      ``automation_runs.inputs_resolved`` against it before calling
      :meth:`run`.
    * ``block_types`` is the list of concrete :class:`BriefBlock`
      subclasses that may appear in this kind's brief. The runner uses
      this list to build the per-run discriminated union.
    * ``default_model_config`` and ``default_tool_grants`` are copied
      into a new ``automations`` row on create. Per-instance overrides
      via ``PATCH /automations/{id}`` always win.
    """

    name: ClassVar[str]
    version: ClassVar[int]
    inputs_schema: ClassVar[type[BaseModel]]
    block_types: ClassVar[list[type[BriefBlock]]]
    default_model_config: ClassVar[ModelConfig] = ModelConfig()
    default_tool_grants: ClassVar[ToolGrants] = ToolGrants()
    default_schedule_cron: ClassVar[str] = "0 9 * * *"  # daily 09:00 in tz
    default_schedule_tz: ClassVar[str] = "UTC"

    @abstractmethod
    async def run(self, ctx: RunContext) -> Brief:
        """Execute one run of the automation.

        Implementations stream tool calls and tool results via
        ``ctx.chat`` (so they land in the linked conversation per
        ADR-0019 §2) and return the final :class:`Brief`. Validation
        + two-strike fallback is handled by the runner — the kind
        should focus on building a correct brief.
        """
