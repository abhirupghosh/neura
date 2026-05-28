"""Native async client for the Parallel.ai Search API.

Gives the chat agent a real-time internet search tool. Wraps a single
endpoint:

- search   (POST /v1beta/search)

The agent picks search *depth* per call: a fast single-shot pass for
latency-sensitive lookups, or a deeper agentic pass when freshness and
coverage matter. Responses are trimmed to LLM-friendly shapes
(url + title + excerpts + publish_date) rather than the raw envelope.
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog

log = structlog.get_logger(__name__)

PARALLEL_API_BASE = "https://api.parallel.ai/v1beta"
DEFAULT_TIMEOUT_SECONDS = 60.0

# Maps the agent-facing "depth" onto Parallel search modes. "quick" is a
# fast single-shot web pass (~1s); "deep" runs the agentic pass that
# reads more sources and favours freshness (~3-5s).
DEPTH_TO_MODE = {"quick": "fast", "deep": "agentic"}
DEFAULT_DEPTH = "quick"

# Parallel caps: at most 5 search_queries, each <= 200 chars.
MAX_SEARCH_QUERIES = 5
MAX_QUERY_CHARS = 200


class ParallelError(Exception):
    """Raised when the Parallel REST API returns a non-2xx response."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ParallelClient:
    """Thin async wrapper around the Parallel Search API.

    A single client instance is bound to one API key. Pass a shared
    ``httpx.AsyncClient`` to reuse connections across calls; otherwise a
    per-call client is created.
    """

    def __init__(
        self,
        api_key: str,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not api_key:
            raise ValueError("Parallel client requires a non-empty API key")
        self._api_key = api_key
        self._timeout = timeout
        self._external_client = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self._api_key,
            "Content-Type": "application/json",
        }

    async def _request(self, path: str, *, json: dict[str, Any]) -> dict[str, Any]:
        url = f"{PARALLEL_API_BASE}{path}"
        client = self._external_client or httpx.AsyncClient(timeout=self._timeout)
        try:
            response = await client.request("POST", url, headers=self._headers(), json=json)
        finally:
            if self._external_client is None:
                await client.aclose()
        if response.status_code >= 400:
            body_text = response.text[:500]
            log.warning(
                "parallel.request_failed",
                path=path,
                status=response.status_code,
                body=body_text,
            )
            raise ParallelError(
                f"Parallel API {response.status_code}: {body_text}",
                status_code=response.status_code,
            )
        return response.json()

    async def search(
        self,
        query: str,
        *,
        depth: str = DEFAULT_DEPTH,
        max_results: int = 5,
        max_chars_per_result: int = 1500,
    ) -> dict[str, Any]:
        """Run a real-time web search and return trimmed results.

        ``query`` is sent both as the natural-language ``objective`` and as
        the single search query. ``depth`` is ``"quick"`` (fast pass) or
        ``"deep"`` (agentic pass); unknown values fall back to quick.
        """
        objective = query.strip()
        if not objective:
            return {"query": query, "depth": depth, "results": []}
        mode = DEPTH_TO_MODE.get(depth, DEPTH_TO_MODE[DEFAULT_DEPTH])
        body: dict[str, Any] = {
            "objective": objective[:5000],
            "search_queries": [objective[:MAX_QUERY_CHARS]],
            "mode": mode,
            "max_results": max(1, min(int(max_results), 10)),
            "excerpts": {"max_chars_per_result": max(100, int(max_chars_per_result))},
        }
        raw = await self._request("/search", json=body)
        results = [_trim_result(item) for item in raw.get("results", [])]
        return {
            "query": objective,
            "depth": depth if depth in DEPTH_TO_MODE else DEFAULT_DEPTH,
            "results": results,
        }


def _trim_result(item: dict[str, Any]) -> dict[str, Any]:
    excerpts = item.get("excerpts")
    if isinstance(excerpts, list):
        text_excerpts = [str(e) for e in excerpts if e]
    elif excerpts:
        text_excerpts = [str(excerpts)]
    else:
        text_excerpts = []
    return {
        "url": item.get("url", ""),
        "title": item.get("title", ""),
        "publish_date": item.get("publish_date"),
        "excerpts": text_excerpts,
    }


__all__ = ["ParallelClient", "ParallelError", "DEPTH_TO_MODE"]
