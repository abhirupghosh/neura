"""Provider-neutral Neura memory query contract."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, replace
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

MemoryQueryScope = Literal["organization", "user", "workspace"]
MemoryQueryStatus = Literal["ready", "partial", "unavailable"]
MEMORY_QUERY_TIMEOUT_SECONDS = 5.0

_PROVIDER_COPY_RE = re.compile(
    r"(?i)(?<![a-z0-9])"
    r"(?:mcp[-_]+)*(?:hermes|gbrain|company[-_ ]brain)(?:[-_]+mcp)*"
    r"(?![a-z0-9])"
)
_LOCAL_PATH_RE = re.compile(r"/home/[^\s,;)]*")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:"
    r"access[-_]?token|refresh[-_]?token|client[-_]?secret|"
    r"token|secret|password|passwd|api[-_ ]?key|bearer|authorization"
    r")\b\s*[:=]\s*[^\s,;)]*"
)
_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(?:"
    r"gh[pousr]_[A-Za-z0-9_]{8,}|"
    r"sk-(?:proj-)?[A-Za-z0-9_-]{8,}|"
    r"xox[baprs]-[A-Za-z0-9-]{8,}|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r")\b"
)
_SENSITIVE_WORD_RE = re.compile(
    r"(?i)\b(?:"
    r"access[-_]?token|refresh[-_]?token|client[-_]?secret|"
    r"token|secret|password|passwd|api[-_ ]?key|bearer|authorization"
    r")\b"
)


class MemoryQueryError(Exception):
    """Raised when a memory provider cannot answer safely."""


@dataclass(frozen=True)
class MemoryQueryRequest:
    """A scoped Neura memory question."""

    question: str
    scope: MemoryQueryScope
    owner_user_id: str
    actor_user_id: str
    limit: int = 5


@dataclass(frozen=True)
class MemoryCitation:
    """One sanitized citation returned with a Neura memory answer."""

    title: str
    source: str
    scope: MemoryQueryScope
    url: str | None = None


@dataclass(frozen=True)
class MemoryQueryResult:
    """A provider-neutral Neura memory answer."""

    status: MemoryQueryStatus
    answer: str
    scope: MemoryQueryScope
    citations: tuple[MemoryCitation, ...] = ()
    confidence: float | None = None
    latency_ms: int | None = None


class MemoryQueryProvider(Protocol):
    """Provider interface for answering Neura memory questions."""

    async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
        """Return a scoped answer for the request."""


class MemoryQueryService:
    """Thin timeout and sanitization wrapper around a memory provider."""

    def __init__(
        self,
        provider: MemoryQueryProvider,
        *,
        timeout_seconds: float = MEMORY_QUERY_TIMEOUT_SECONDS,
    ) -> None:
        self._provider = provider
        self._timeout_seconds = timeout_seconds

    async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
        started = time.monotonic()
        try:
            result = await asyncio.wait_for(
                self._provider.query(request),
                timeout=self._timeout_seconds,
            )
        except TimeoutError as exc:
            raise MemoryQueryError("Memory answers timed out") from exc
        except MemoryQueryError:
            raise
        except Exception as exc:
            raise MemoryQueryError("Memory answers are unavailable") from exc

        if result.latency_ms is None:
            result = replace(result, latency_ms=int((time.monotonic() - started) * 1000))
        return sanitize_memory_query_result(result)


class DisabledMemoryQueryProvider:
    """Default provider used by tests and dormant environments."""

    async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
        return MemoryQueryResult(
            status="unavailable",
            answer="Memory answers are not configured.",
            scope=request.scope,
        )


class MCPMemoryQueryProvider:
    """Memory provider backed by a configured MCP tool.

    The tool contract is intentionally Neura-native and provider-neutral. The
    configured MCP server receives scoped request metadata and may return either
    a structured payload with ``answer``/``citations`` fields or standard MCP
    text content.
    """

    def __init__(self, *, mcp_manager: Any, server_name: str, tool_name: str) -> None:
        self._mcp_manager = mcp_manager
        self._server_name = server_name
        self._tool_name = tool_name

    async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
        if not self._server_name or not self._tool_name:
            raise MemoryQueryError("Memory MCP provider is not configured")
        try:
            raw = await self._mcp_manager.call_tool(
                self._server_name,
                self._tool_name,
                _mcp_tool_arguments(request),
            )
        except MemoryQueryError:
            raise
        except Exception as exc:
            raise MemoryQueryError("Memory MCP provider is unavailable") from exc
        return _memory_result_from_mcp_response(raw, request=request)


def sanitize_memory_query_result(result: MemoryQueryResult) -> MemoryQueryResult:
    """Strip provider implementation names and obvious secret material."""

    citations = tuple(
        MemoryCitation(
            title=_safe_text(citation.title) or "Untitled source",
            source=_safe_text(citation.source) or "source",
            scope=citation.scope,
            url=_safe_url(citation.url),
        )
        for citation in result.citations
    )
    return replace(
        result,
        answer=_safe_text(result.answer) or "Memory answers are unavailable.",
        citations=citations,
    )


def unavailable_memory_result(scope: MemoryQueryScope) -> MemoryQueryResult:
    """Return a generic unavailable response for product surfaces."""

    return MemoryQueryResult(
        status="unavailable",
        answer="Memory answers are temporarily unavailable.",
        scope=scope,
    )


def _mcp_tool_arguments(request: MemoryQueryRequest) -> dict[str, Any]:
    return {
        "question": request.question,
        "query": request.question,
        "scope": request.scope,
        "limit": request.limit,
        "context": {
            "owner_user_id": request.owner_user_id,
            "actor_user_id": request.actor_user_id,
        },
    }


def _memory_result_from_mcp_response(
    raw: Any,
    *,
    request: MemoryQueryRequest,
) -> MemoryQueryResult:
    if isinstance(raw, dict) and bool(raw.get("isError")):
        raise MemoryQueryError("Memory MCP provider returned an error")

    payload = _structured_mcp_payload(raw) or _structured_json_payload_from_content(raw)
    if payload is None:
        search_result = _memory_result_from_search_content(raw, request=request)
        if search_result is not None:
            return search_result
        text = _text_from_mcp_content(raw)
        if not text:
            raise MemoryQueryError("Memory MCP provider returned no answer")
        if _is_unsupported_json_content(text):
            raise MemoryQueryError("Memory MCP provider returned unsupported JSON content")
        return MemoryQueryResult(status="ready", answer=text, scope=request.scope)

    answer = _first_string_field(payload, ("answer", "text", "summary", "result"))
    if answer is None:
        answer = _text_from_mcp_content(payload)
    if not answer:
        raise MemoryQueryError("Memory MCP provider returned no answer")

    return MemoryQueryResult(
        status=_safe_status(payload.get("status")),
        answer=answer,
        scope=request.scope,
        citations=_citations_from_payload(payload.get("citations"), fallback_scope=request.scope),
        confidence=_safe_confidence(payload.get("confidence")),
        latency_ms=_safe_latency(payload.get("latency_ms")),
    )


def _structured_mcp_payload(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        structured = raw.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        if any(key in raw for key in ("answer", "text", "summary", "result", "citations")):
            return raw
        if "content" in raw:
            return None
    return None


def _structured_json_payload_from_content(raw: Any) -> dict[str, Any] | None:
    text = _text_from_mcp_content(raw)
    if not text:
        return None
    try:
        decoded = json.loads(text)
    except ValueError:
        return None
    if not isinstance(decoded, dict):
        return None
    if any(key in decoded for key in ("answer", "text", "summary", "result", "citations")):
        return decoded
    return None


def _text_from_mcp_content(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()
    content = (
        raw
        if isinstance(raw, (list, tuple))
        else raw.get("content")
        if isinstance(raw, dict)
        else None
    )
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "\n".join(part.strip() for part in parts if part.strip()).strip()


def _memory_result_from_search_content(
    raw: Any,
    *,
    request: MemoryQueryRequest,
) -> MemoryQueryResult | None:
    results = _search_results_from_content(raw)
    if results is None:
        return None
    if not results:
        return MemoryQueryResult(
            status="partial",
            answer="I did not find relevant memory for this question.",
            scope=request.scope,
            citations=(),
        )

    top = results[0]
    title = _first_string_field(top, ("title", "name", "slug"))
    snippet = _memory_snippet_from_search_result(top)
    if title and snippet:
        answer = f"I found relevant memory in {title}: {snippet}"
    elif title:
        answer = f"I found relevant memory in {title}."
    elif snippet:
        answer = snippet
    else:
        answer = "I found relevant memory, but it did not include a readable summary."

    return MemoryQueryResult(
        status="ready",
        answer=answer,
        scope=request.scope,
        citations=_citations_from_search_results(results, fallback_scope=request.scope),
        confidence=_safe_confidence(_first_present_field(top, ("score", "base_score"))),
    )


def _search_results_from_content(raw: Any) -> list[dict[str, Any]] | None:
    text = _text_from_mcp_content(raw)
    if not text:
        return None
    try:
        decoded = json.loads(text)
    except ValueError:
        return None
    if not isinstance(decoded, list):
        return None
    if not decoded:
        return []
    results: list[dict[str, Any]] = []
    for item in decoded[:10]:
        if not isinstance(item, dict):
            continue
        if _has_search_result_shape(item):
            results.append(item)
    return results or None


def _is_unsupported_json_content(text: str) -> bool:
    rendered = text.strip()
    if not rendered.startswith(("{", "[")):
        return False
    try:
        decoded = json.loads(rendered)
    except ValueError:
        return True
    return isinstance(decoded, (dict, list))


def _memory_snippet_from_search_result(result: dict[str, Any]) -> str:
    text = _first_string_field(result, ("answer", "summary", "chunk_text", "text", "content"))
    if not text:
        return ""
    normalized = " ".join(text.split())
    if len(normalized) <= 600:
        return normalized
    return f"{normalized[:597].rstrip()}..."


def _citations_from_search_results(
    results: list[dict[str, Any]],
    *,
    fallback_scope: MemoryQueryScope,
) -> tuple[MemoryCitation, ...]:
    citations: list[MemoryCitation] = []
    for item in results[:5]:
        title = _first_string_field(item, ("title", "name", "slug"))
        if not title:
            continue
        citations.append(
            MemoryCitation(
                title=title,
                source=_citation_source_or_default(
                    _first_present_field(item, ("source", "type")),
                    default="memory",
                ),
                scope=_safe_scope(item.get("scope"), fallback=fallback_scope),
                url=_safe_url(_string_field_or_none(item.get("url"))),
            )
        )
    return tuple(citations)


def _citations_from_payload(
    raw: Any,
    *,
    fallback_scope: MemoryQueryScope,
) -> tuple[MemoryCitation, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    citations: list[MemoryCitation] = []
    for item in raw[:10]:
        if isinstance(item, str):
            citations.append(
                MemoryCitation(
                    title=item,
                    source="source",
                    scope=fallback_scope,
                )
            )
            continue
        if not isinstance(item, dict):
            continue
        title = _first_string_field(item, ("title", "name")) or "Untitled source"
        source = _citation_source_or_default(
            _first_present_field(item, ("source", "type")),
            default="source",
        )
        citations.append(
            MemoryCitation(
                title=title,
                source=source,
                scope=_safe_scope(item.get("scope"), fallback=fallback_scope),
                url=_safe_url(_string_field_or_none(item.get("url"))),
            )
        )
    return tuple(citations)


def _safe_status(value: Any) -> MemoryQueryStatus:
    return value if value in {"ready", "partial", "unavailable"} else "ready"


def _safe_scope(value: Any, *, fallback: MemoryQueryScope) -> MemoryQueryScope:
    return value if value in {"organization", "user", "workspace"} else fallback


def _safe_confidence(value: Any) -> float | None:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return None
    if confidence < 0 or confidence > 1:
        return None
    return confidence


def _safe_latency(value: Any) -> int | None:
    try:
        latency = int(value)
    except (TypeError, ValueError):
        return None
    return latency if latency >= 0 else None


def _string_field_or_none(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    rendered = value.strip()
    return rendered or None


def _first_string_field(mapping: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = _string_field_or_none(mapping.get(key))
        if value:
            return value
    return None


def _first_present_field(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _has_search_result_shape(item: dict[str, Any]) -> bool:
    return bool(
        _first_string_field(
            item,
            ("title", "name", "slug", "answer", "summary", "chunk_text", "text", "content"),
        )
    )


def _citation_source_or_default(value: Any, *, default: str) -> str:
    source = _string_field_or_none(value)
    if not source:
        return default
    if (
        _PROVIDER_COPY_RE.search(source)
        or _LOCAL_PATH_RE.search(source)
        or _SENSITIVE_WORD_RE.search(source)
        or _SECRET_VALUE_RE.search(source)
    ):
        return default

    normalized = source.lower().replace("_", "-")
    collapsed = re.sub(r"[^a-z0-9]+", "", normalized)
    if (
        "hermes" in collapsed
        or "gbrain" in collapsed
        or "companybrain" in collapsed
        or normalized.startswith("mcp-")
        or "-mcp" in normalized
    ):
        return default

    known_sources = (
        ("github", "GitHub"),
        ("linear", "Linear"),
        ("notion", "Notion"),
        ("slack", "Slack"),
        ("calendar", "Calendar"),
        ("circleback", "Circleback"),
        ("document", "Document"),
        ("meeting", "Meeting"),
    )
    for prefix, label in known_sources:
        if normalized == prefix or normalized.startswith(f"{prefix}-"):
            return label
    if normalized.endswith("-source") or normalized.endswith("-sources"):
        return default
    return source


def _safe_text(value: str) -> str:
    rendered = str(value or "").strip()
    if not rendered:
        return ""
    rendered = _PROVIDER_COPY_RE.sub("Neura memory", rendered)
    rendered = _LOCAL_PATH_RE.sub("[local path]", rendered)
    rendered = _SECRET_ASSIGNMENT_RE.sub("[redacted]", rendered)
    rendered = _SECRET_VALUE_RE.sub("[redacted]", rendered)
    rendered = _SENSITIVE_WORD_RE.sub("[redacted]", rendered)
    return rendered


def _safe_url(value: str | None) -> str | None:
    rendered = str(value or "").strip()
    if not rendered:
        return None
    if _PROVIDER_COPY_RE.search(rendered) or _LOCAL_PATH_RE.search(rendered):
        return None
    if _SENSITIVE_WORD_RE.search(rendered):
        return None
    if not rendered.startswith(("https://", "http://")):
        return None
    try:
        parsed = urlsplit(rendered)
    except ValueError:
        return None
    if parsed.username or parsed.password:
        return None
    query_and_fragment = f"{parsed.query} {parsed.fragment}"
    if _SENSITIVE_WORD_RE.search(query_and_fragment) or _SECRET_VALUE_RE.search(query_and_fragment):
        return None
    return rendered


__all__ = [
    "DisabledMemoryQueryProvider",
    "MCPMemoryQueryProvider",
    "MemoryCitation",
    "MemoryQueryError",
    "MemoryQueryProvider",
    "MemoryQueryRequest",
    "MemoryQueryResult",
    "MemoryQueryScope",
    "MemoryQueryService",
    "MemoryQueryStatus",
    "MEMORY_QUERY_TIMEOUT_SECONDS",
    "sanitize_memory_query_result",
    "unavailable_memory_result",
]
