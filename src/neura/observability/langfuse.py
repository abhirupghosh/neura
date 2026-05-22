"""Langfuse client boundary and masking helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

import structlog

from neura.config import Settings, get_settings
from neura.llm_usage import LLMUsage

log = structlog.get_logger(__name__)
REDACTION_PLACEHOLDER = "[REDACTED]"
MAX_REDACTION_DEPTH = 8
LANGFUSE_APPLICATION_NAME = "neura"
LANGFUSE_APPLICATION_TAGS = ("app:neura", "project:neura")
LANGFUSE_USER_THUMBS_SCORE_NAME = "user-thumbs"
_CLIENTS: dict[tuple[Any, ...], Any] = {}

_SAFE_KEY_NAMES = {
    "cached_tokens",
    "completion_tokens",
    "input_tokens",
    "observation_id",
    "output_tokens",
    "prompt_tokens",
    "public_key",
    "reasoning_tokens",
    "session_id",
    "total_tokens",
    "trace_id",
}

_SECRET_KEY_NAMES = {
    "api_key",
    "apikey",
    "authorization",
    "client_secret",
    "cookie",
    "id_token",
    "password",
    "private_key",
    "refresh_token",
    "secret",
    "secret_access_key",
    "set_cookie",
    "signing_secret",
    "webhook_secret",
}

_SECRET_KEY_SUFFIXES = (
    "api_key",
    "auth_token",
    "private_key",
    "secret",
    "secret_key",
    "signing_secret",
    "token",
    "webhook_secret",
)

_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(bearer|basic)\s+[a-z0-9._~+/=-]{12,}"),
    re.compile(r"\b(sk|pk)-(?:or|lf|proj|ant|live|test)-[A-Za-z0-9._-]{12,}\b"),
    re.compile(r"\b(?:xox[baprs]-|gh[pousr]_|github_pat_)[A-Za-z0-9._-]{12,}\b"),
)


def get_langfuse_client(settings: Settings | None = None) -> Any | None:
    """Return a configured Langfuse client, or None when tracing is disabled."""
    settings = settings or get_settings()
    if not settings.langfuse_configured:
        return None
    cache_key = (
        settings.LANGFUSE_PUBLIC_KEY,
        settings.LANGFUSE_SECRET_KEY,
        settings.langfuse_base_url,
        settings.LANGFUSE_TRACING_ENVIRONMENT,
        settings.LANGFUSE_RELEASE,
        settings.LANGFUSE_SAMPLE_RATE,
        settings.LANGFUSE_TIMEOUT_SECONDS,
    )
    if cache_key in _CLIENTS:
        return _CLIENTS[cache_key]

    try:
        from langfuse import Langfuse

        client = Langfuse(
            public_key=settings.LANGFUSE_PUBLIC_KEY,
            secret_key=settings.LANGFUSE_SECRET_KEY,
            base_url=settings.langfuse_base_url,
            environment=settings.LANGFUSE_TRACING_ENVIRONMENT,
            release=settings.LANGFUSE_RELEASE or None,
            sample_rate=settings.LANGFUSE_SAMPLE_RATE,
            timeout=settings.LANGFUSE_TIMEOUT_SECONDS,
            mask=mask_langfuse_payload,
        )
        _CLIENTS[cache_key] = client
        return client
    except Exception:
        log.warning("langfuse.client_init_failed", exc_info=True)
        return None


def flush_langfuse(settings: Settings | None = None) -> None:
    """Flush queued Langfuse events if the SDK is configured."""
    client = get_langfuse_client(settings)
    if client is not None:
        client.flush()


def start_langfuse_observation(
    owner: Any | None,
    *,
    name: str,
    as_type: str = "span",
    input: Any | None = None,
    output: Any | None = None,
    metadata: Any | None = None,
    model: str | None = None,
    model_parameters: dict[str, str | int | float | bool | list[str] | None] | None = None,
    usage_details: dict[str, int] | None = None,
    cost_details: dict[str, float] | None = None,
) -> Any | None:
    """Start a Langfuse observation and return None on telemetry failures."""
    if owner is None:
        return None
    try:
        return owner.start_observation(
            name=name,
            as_type=as_type,
            input=input,
            output=output,
            metadata=with_neura_langfuse_metadata(metadata),
            model=model,
            model_parameters=model_parameters,
            usage_details=usage_details,
            cost_details=cost_details,
        )
    except Exception:
        log.warning("langfuse.observation_start_failed", name=name, exc_info=True)
        return None


def update_langfuse_observation(observation: Any | None, **fields: Any) -> None:
    """Update a Langfuse observation without letting telemetry break app flow."""
    if observation is None:
        return
    try:
        if "metadata" in fields:
            fields = {**fields, "metadata": with_neura_langfuse_metadata(fields["metadata"])}
        observation.update(**{key: value for key, value in fields.items() if value is not None})
    except Exception:
        log.warning("langfuse.observation_update_failed", exc_info=True)


def end_langfuse_observation(observation: Any | None) -> None:
    """End a Langfuse observation without letting telemetry break app flow."""
    if observation is None:
        return
    try:
        observation.end()
    except Exception:
        log.warning("langfuse.observation_end_failed", exc_info=True)


def observation_ids(observation: Any | None) -> tuple[str | None, str | None]:
    """Return (trace_id, observation_id) for a Langfuse observation."""
    if observation is None:
        return None, None
    trace_id = getattr(observation, "trace_id", None)
    observation_id = getattr(observation, "id", None)
    return (
        str(trace_id) if trace_id is not None else None,
        str(observation_id) if observation_id is not None else None,
    )


def usage_details_from_llm_usage(usage: LLMUsage | None) -> dict[str, int] | None:
    """Convert Neura usage counters to Langfuse usage_details."""
    if usage is None:
        return None
    return {
        "input_tokens": usage.prompt_tokens,
        "output_tokens": usage.completion_tokens,
        "total_tokens": usage.total_tokens,
        "reasoning_tokens": usage.reasoning_tokens,
        "cached_tokens": usage.cached_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
    }


def cost_details_from_llm_usage(usage: LLMUsage | None) -> dict[str, float] | None:
    """Convert Neura cost counters to Langfuse cost_details."""
    if usage is None or usage.cost_credits is None:
        return None
    return {"total": usage.cost_credits}


def feedback_value_to_score(value: str) -> int:
    """Map a thumbs value to Neura's signed feedback score."""
    if value == "thumbs_up":
        return 1
    if value == "thumbs_down":
        return -1
    raise ValueError("Feedback value must be thumbs_up or thumbs_down")


def feedback_value_to_langfuse_boolean(value: str) -> int:
    """Map a thumbs value to Langfuse's BOOLEAN score representation."""
    if value == "thumbs_up":
        return 1
    if value == "thumbs_down":
        return 0
    raise ValueError("Feedback value must be thumbs_up or thumbs_down")


def feedback_score_id(
    *,
    source: str,
    message_id: int,
    user_key: str,
) -> str:
    """Build a stable Langfuse score id for idempotent feedback updates."""
    return f"neura:{source}:{message_id}:{user_key}"


def submit_langfuse_user_thumbs_score(
    *,
    trace_id: str | None,
    observation_id: str | None = None,
    value: str,
    score_id: str | None = None,
    comment: str | None = None,
    metadata: dict[str, Any] | None = None,
    settings: Settings | None = None,
) -> bool:
    """Submit response thumbs feedback to Langfuse as a non-fatal score."""
    if not trace_id:
        return False
    client = get_langfuse_client(settings)
    if client is None:
        return False
    try:
        client.create_score(
            name=LANGFUSE_USER_THUMBS_SCORE_NAME,
            value=feedback_value_to_langfuse_boolean(value),
            trace_id=trace_id,
            observation_id=observation_id,
            score_id=score_id,
            data_type="BOOLEAN",
            comment=comment,
            metadata=with_neura_langfuse_metadata(metadata),
        )
        client.flush()
        return True
    except Exception:
        log.warning("langfuse.score_create_failed", trace_id=trace_id, exc_info=True)
        return False


def with_neura_langfuse_metadata(metadata: Any | None) -> dict[str, Any]:
    """Attach Neura-wide identifiers used to filter traces across shared Langfuse."""
    defaults: dict[str, Any] = {
        "application": LANGFUSE_APPLICATION_NAME,
        "neura_app": LANGFUSE_APPLICATION_NAME,
        "langfuse_project": LANGFUSE_APPLICATION_NAME,
        "langfuse_tags": list(LANGFUSE_APPLICATION_TAGS),
    }
    if metadata is None:
        return defaults
    if not isinstance(metadata, Mapping):
        return {**defaults, "original_metadata": metadata}

    merged = dict(metadata)
    for key, value in defaults.items():
        if key != "langfuse_tags":
            merged.setdefault(key, value)
    merged["langfuse_tags"] = _merge_langfuse_tags(metadata.get("langfuse_tags"))
    return merged


def _merge_langfuse_tags(existing: Any | None) -> list[str]:
    tags = list(LANGFUSE_APPLICATION_TAGS)
    if isinstance(existing, str):
        candidates: list[Any] = [existing]
    elif isinstance(existing, Sequence) and not isinstance(existing, bytes | bytearray):
        candidates = list(existing)
    else:
        candidates = []

    for tag in candidates:
        tag_value = str(tag)
        if tag_value not in tags:
            tags.append(tag_value)
    return tags


def mask_langfuse_payload(data: Any, **_: Any) -> Any:
    """Mask credentials while preserving regular chat inputs and outputs."""
    return redact_secrets(data)


def redact_secrets(data: Any, *, _depth: int = 0) -> Any:
    """Recursively redact secret-looking keys and token-shaped string values."""
    if _depth > MAX_REDACTION_DEPTH:
        return data

    if isinstance(data, Mapping):
        redacted: dict[Any, Any] = {}
        for key, value in data.items():
            if _is_secret_key(key):
                redacted[key] = REDACTION_PLACEHOLDER
            else:
                redacted[key] = redact_secrets(value, _depth=_depth + 1)
        return redacted

    if isinstance(data, str):
        return _redact_secret_strings(data)

    if isinstance(data, Sequence) and not isinstance(data, bytes | bytearray):
        return [redact_secrets(item, _depth=_depth + 1) for item in data]

    return data


def _is_secret_key(key: Any) -> bool:
    normalized = str(key).lower().replace("-", "_")
    if normalized in _SAFE_KEY_NAMES:
        return False
    return normalized in _SECRET_KEY_NAMES or any(
        normalized == suffix or normalized.endswith(f"_{suffix}") for suffix in _SECRET_KEY_SUFFIXES
    )


def _redact_secret_strings(value: str) -> str:
    redacted = value
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(REDACTION_PLACEHOLDER, redacted)
    return redacted
