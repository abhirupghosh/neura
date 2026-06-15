"""Provider-neutral Neura memory query contract."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, replace
from typing import Literal, Protocol
from urllib.parse import urlsplit

MemoryQueryScope = Literal["organization", "user", "workspace"]
MemoryQueryStatus = Literal["ready", "partial", "unavailable"]
MEMORY_QUERY_TIMEOUT_SECONDS = 5.0

_PROVIDER_COPY_RE = re.compile(r"(?i)\b(?:hermes|gbrain|company[-_ ]brain)\b")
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
