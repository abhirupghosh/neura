"""Structured-output to-do extraction over a Slack thread (project 016).

The capture flow (spec §Capture flow (@mention), step 3) passes the rendered
text of a Slack thread to a Vercel AI Gateway model with a **structured-output**
prompt and expects a list of candidate commitments back:

    [{title, owner_hint, due_hint, confidence, source_excerpt}]

This module owns that single LLM call. It is deliberately isolated from the
streaming :mod:`neura.agents.gateway_chat` path so that:

* the extraction is a one-shot, non-streaming JSON completion (cheaper to mock,
  deterministic to test, no tool loop), and
* the LLM output is treated as an **untrusted boundary** — every item is
  re-validated and coerced into :class:`ExtractedTodo` before it can reach the
  database. A malformed item is dropped, never persisted half-formed.

No persistence happens here; :mod:`neura.slack.todo_capture` owns the write +
owner-resolution + idempotency.
"""

from __future__ import annotations

import json
from typing import Any

import openai
import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from neura.config import get_settings
from neura.llm.gateway import gateway_client, request_options
from neura.llm.models import BACKGROUND_MODEL, resolve_model

logger = structlog.get_logger(__name__)

# Confidence is reported on a 0..1 scale by the model; clamp defensively.
_MIN_CONFIDENCE = 0.0
_MAX_CONFIDENCE = 1.0

_SYSTEM_PROMPT = (
    "You extract concrete, actionable commitments (to-dos) from a Slack thread. "
    "A commitment is something a specific person agreed to DO. Ignore questions, "
    "FYIs, opinions, and completed work. For each commitment, capture who it is "
    "for (owner_hint: the Slack display name or @-handle mentioned in the thread, "
    "or null if unclear), any deadline phrasing (due_hint: the verbatim time "
    "phrase like 'by Friday' or null), a confidence in [0,1], and the verbatim "
    "source_excerpt (the exact span of thread text the commitment was inferred "
    "from). Respond with ONLY a JSON object of the form "
    '{"items": [{"title": str, "owner_hint": str|null, "due_hint": str|null, '
    '"confidence": number, "source_excerpt": str}]}. '
    'If there are no commitments, return {"items": []}. Do not invent owners.'
)


class ExtractedTodo(BaseModel):
    """One candidate commitment returned by the extractor (untrusted → validated)."""

    model_config = ConfigDict(extra="ignore")

    title: str
    owner_hint: str | None = None
    due_hint: str | None = None
    confidence: float = 0.0
    source_excerpt: str = ""

    @field_validator("title", "source_excerpt", mode="before")
    @classmethod
    def _coerce_str(cls, v: Any) -> str:
        return "" if v is None else str(v)

    @field_validator("owner_hint", "due_hint", mode="before")
    @classmethod
    def _coerce_optional_str(cls, v: Any) -> str | None:
        if v is None:
            return None
        text = str(v).strip()
        return text or None

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_confidence(cls, v: Any) -> float:
        try:
            value = float(v)
        except (TypeError, ValueError):
            return 0.0
        return max(_MIN_CONFIDENCE, min(_MAX_CONFIDENCE, value))


class TodoExtractionResult(BaseModel):
    """Wrapper to give the model a stable top-level object shape."""

    items: list[ExtractedTodo] = Field(default_factory=list)


def _parse_items(content: str) -> list[ExtractedTodo]:
    """Parse + validate the model's JSON content into ``ExtractedTodo`` items.

    The model output is an untrusted boundary: a parse failure, a non-object
    root, a non-list ``items``, or any individual item that fails validation is
    dropped (logged), never raised. A title-less item is also dropped — a
    commitment with no title is not actionable.
    """
    text = (content or "").strip()
    if not text:
        return []
    # Tolerate a stray ```json fence the model sometimes emits.
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("todo_extraction.parse_failed", preview=text[:200])
        return []

    raw_items: Any
    if isinstance(parsed, dict):
        raw_items = parsed.get("items", [])
    elif isinstance(parsed, list):
        raw_items = parsed
    else:
        return []
    if not isinstance(raw_items, list):
        return []

    out: list[ExtractedTodo] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        try:
            item = ExtractedTodo.model_validate(raw)
        except ValidationError:
            logger.warning("todo_extraction.item_invalid")
            continue
        if not item.title.strip():
            continue
        out.append(item)
    return out


async def extract_todos(
    thread_text: str,
    *,
    model: str | None = None,
    api_key: str | None = None,
) -> list[ExtractedTodo]:
    """Run the structured-output extraction over rendered thread text.

    Returns the validated list of candidate commitments (possibly empty). Any
    gateway API error is swallowed and surfaced as an empty list — capture is
    best-effort and must never break the @mention answer path.
    """
    if not thread_text.strip():
        return []
    settings = get_settings()
    chat_model = resolve_model(model or settings.TODO_CAPTURE_MODEL, BACKGROUND_MODEL)

    try:
        response = await gateway_client(api_key).chat.completions.create(
            model=chat_model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": thread_text[:12000]},
            ],
            response_format={"type": "json_object"},
            stream=False,
            **request_options(reasoning_effort="low"),
        )
    except openai.APIError as exc:
        logger.warning("todo_extraction.api_error", error=str(exc))
        return []

    choices = getattr(response, "choices", None) or []
    if not choices:
        return []
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", "") if message is not None else ""
    items = _parse_items(content if isinstance(content, str) else "")
    logger.info("todo_extraction.done", model=chat_model, count=len(items))
    return items
