"""Organizational-knowledge adapters for the agent-workbench MCP.

Talks to two backends behind provider-neutral names:

- company agent (chat-completions HTTP) for ``ask_company_brain``
- knowledge store (HTTP MCP ``search`` / ``query`` / ``get_page``)

Never name the backing processes in this module. The product copy-guard
scans ``src/neura`` for those substrings.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, NoReturn
from urllib.parse import urljoin

import httpx
import structlog

from neura.config import Settings, get_settings
from neura.server.mcp_auth import SCOPE_KEY_AUTH, MCPToolError, current_scope

logger = structlog.get_logger(__name__)

_CONNECT_TIMEOUT_S = 2.0
_KNOWLEDGE_TIMEOUT_S = 15.0
_DEFAULT_SEARCH_LIMIT = 10
_MAX_SEARCH_LIMIT = 50
_MAX_TEXT_CHARS = 20_000
_MAX_BODY_CHARS = 80_000


def _cfg(settings: Settings | None = None) -> Settings:
    return settings if settings is not None else get_settings()


def _header_value(name: str, scope: Any | None = None) -> str | None:
    resolved = scope if scope is not None else current_scope()
    if not isinstance(resolved, dict):
        return None
    headers = resolved.get("headers") or ()
    if not isinstance(headers, (list, tuple)):
        return None
    wanted = name.lower()
    for item in headers:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        key, value = item
        key_s = key.decode("latin-1") if isinstance(key, bytes) else str(key)
        if key_s.lower() != wanted:
            continue
        raw = value.decode("latin-1") if isinstance(value, bytes) else str(value)
        return raw
    return None


def inbound_bearer_digest(scope: Any | None = None) -> str | None:
    """Return the SHA-256 hex digest of the inbound bearer, if present."""
    raw = _header_value("authorization", scope)
    if not raw or not raw.strip():
        return None
    scheme, _, token = raw.strip().partition(" ")
    bearer = token.strip() if scheme.lower() == "bearer" else raw.strip()
    if not bearer:
        return None
    return hashlib.sha256(bearer.encode("utf-8")).hexdigest()


def inbound_knowledge_hop(scope: Any | None = None) -> bool:
    """True when the caller marked this request as a knowledge-agent hop."""
    raw = _header_value("x-neura-knowledge-hop", scope)
    if raw is None:
        return False
    return raw.strip().lower() in {"1", "true", "yes"}


def _loop_blocked_error() -> MCPToolError:
    return MCPToolError(
        category="client",
        code="loop_blocked",
        message=(
            "This caller is the organizational knowledge agent. "
            "Use search_company_knowledge, query_company_knowledge, "
            "or get_company_page instead of ask_company_brain."
        ),
    )


def raise_if_company_agent_loop(settings: Settings | None = None) -> None:
    """Block the company agent from asking itself through this MCP."""
    if inbound_knowledge_hop():
        raise _loop_blocked_error()
    expected = _cfg(settings).COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH.strip().lower()
    if not expected:
        return
    digest = inbound_bearer_digest()
    if digest is None:
        return
    if hmac_compare(digest, expected):
        raise _loop_blocked_error()


def hmac_compare(left: str, right: str) -> bool:
    """Constant-time hex digest compare; lengths must match."""
    if len(left) != len(right):
        return False
    return hmac_digest_eq(left.encode("ascii"), right.encode("ascii"))


def hmac_digest_eq(left: bytes, right: bytes) -> bool:
    import hmac as hmac_mod

    return hmac_mod.compare_digest(left, right)


def _caller_client_id() -> str | None:
    scope = current_scope()
    if not isinstance(scope, dict):
        return None
    ctx = scope.get(SCOPE_KEY_AUTH)
    if not isinstance(ctx, dict):
        return None
    client_id = ctx.get("client_id")
    return client_id if isinstance(client_id, str) else None


def _clip(value: object, limit: int) -> str:
    text = value if isinstance(value, str) else ("" if value is None else str(value))
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _unavailable(message: str, *, retry_after_s: int = 15) -> MCPToolError:
    return MCPToolError(
        category="external",
        code="provider_unavailable",
        message=message,
        retry_after_s=retry_after_s,
    )


def _rejected(message: str) -> MCPToolError:
    return MCPToolError(
        category="client",
        code="provider_rejected",
        message=message,
    )


def _raise_http_status(exc: httpx.HTTPStatusError, *, what: str) -> NoReturn:
    status = exc.response.status_code
    if status in {400, 401, 403, 404, 422}:
        raise _rejected(f"{what} rejected the request.") from exc
    raise _unavailable(f"{what} is unavailable.") from exc


def _as_dict(value: object) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _as_list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _parse_jsonish(text: str) -> Any:
    stripped = text.strip()
    if not stripped:
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _is_mcp_content_block(value: object) -> bool:
    if not isinstance(value, list) or not value:
        return False
    return all(isinstance(item, dict) and ("text" in item or "type" in item) for item in value)


def extract_mcp_payload(result: Any) -> Any:
    """Unwrap an MCP ``tools/call`` result into JSON or text.

    Only treats ``content`` as an MCP envelope when it is a list of
    typed parts. A page object with string ``content`` is left intact.
    """
    if isinstance(result, dict) and _is_mcp_content_block(result.get("content")):
        chunks: list[str] = []
        for item in _as_list(result.get("content")):
            if not isinstance(item, dict):
                continue
            if item.get("type", "text") != "text":
                continue
            piece = item.get("text")
            if isinstance(piece, str) and piece.strip():
                chunks.append(piece)
        if not chunks:
            return result.get("structuredContent") or result.get("result") or {}
        joined = "\n".join(chunks)
        parsed = _parse_jsonish(joined)
        return joined if parsed is None else parsed
    if isinstance(result, dict) and "result" in result:
        return extract_mcp_payload(result["result"])
    return result


def _decode_sse(text: str) -> dict[str, Any]:
    """Parse a Streamable-HTTP event stream, skipping progress and junk lines."""
    last: dict[str, Any] | None = None
    last_result: dict[str, Any] | None = None
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        chunk = line.removeprefix("data:").strip()
        if not chunk or chunk == "[DONE]":
            continue
        try:
            parsed = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        if parsed.get("method"):
            continue
        last = parsed
        if "result" in parsed or "error" in parsed or parsed.get("isError") is True:
            last_result = parsed
    chosen = last_result if last_result is not None else last
    if chosen is None:
        raise _unavailable("Knowledge store returned an empty event stream.")
    return chosen


def _unwrap_tool_payload(payload: Any) -> Any:
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        raise _unavailable("Organizational knowledge store returned a non-object.")
    if "error" in payload:
        raise _unavailable("Organizational knowledge store returned an error.")
    inner = payload.get("result", payload)
    if isinstance(inner, dict) and inner.get("isError") is True:
        raise _unavailable("Organizational knowledge store tool returned an error.")
    return extract_mcp_payload(inner)


def normalize_search_results(payload: Any, *, limit: int) -> dict[str, Any]:
    raw_items: list[Any]
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        for key in ("results", "items", "pages", "hits"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                raw_items = candidate
                break
        else:
            raw_items = [payload] if payload else []
    else:
        raw_items = []

    results: list[dict[str, Any]] = []
    for item in raw_items[:limit]:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text" and "slug" not in item and "title" not in item:
            continue
        slug = item.get("slug") or item.get("id") or item.get("path") or ""
        title = item.get("title") or item.get("name") or slug
        snippet = (
            item.get("snippet")
            or item.get("excerpt")
            or item.get("summary")
            or item.get("text")
            or ""
        )
        score = item.get("score")
        if score is not None:
            try:
                score = float(score)
            except (TypeError, ValueError):
                score = None
        results.append(
            {
                "title": _clip(title, 300),
                "slug": _clip(slug, 400),
                "snippet": _clip(snippet, 800),
                "score": score,
            }
        )
    return {"results": results, "ranked_by": "provider"}


def normalize_query_answer(payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        return {"answer": _clip(payload, _MAX_TEXT_CHARS), "citations": []}
    data = _as_dict(payload) or {}
    answer = data.get("answer") or data.get("text") or data.get("content") or ""
    if not answer and isinstance(payload, list):
        # A query that actually returned search hits — synthesize a short list.
        hits = normalize_search_results(payload, limit=5)["results"]
        lines = [f"- {hit['title']} ({hit['slug']})" for hit in hits if hit["title"] or hit["slug"]]
        answer = "\n".join(lines)
        return {
            "answer": _clip(answer, _MAX_TEXT_CHARS),
            "citations": [
                {
                    "title": hit["title"],
                    "slug": hit["slug"],
                    "excerpt": hit["snippet"],
                }
                for hit in hits
            ],
        }
    citations: list[dict[str, Any]] = []
    for item in _as_list(data.get("citations") or data.get("sources") or data.get("results")):
        if not isinstance(item, dict):
            continue
        citations.append(
            {
                "title": _clip(item.get("title") or item.get("name") or "", 300),
                "slug": _clip(item.get("slug") or item.get("id") or "", 400),
                "excerpt": _clip(
                    item.get("excerpt") or item.get("snippet") or item.get("text") or "",
                    800,
                ),
            }
        )
    return {"answer": _clip(answer, _MAX_TEXT_CHARS), "citations": citations}


def normalize_page(payload: Any, *, slug: str) -> dict[str, Any]:
    if isinstance(payload, str):
        return {
            "slug": _clip(slug, 400),
            "title": _clip(slug, 300),
            "body": _clip(payload, _MAX_BODY_CHARS),
            "tags": None,
            "updated_at": None,
        }
    data = _as_dict(payload) or {}
    body = data.get("body") or data.get("content") or data.get("text") or data.get("markdown") or ""
    tags = data.get("tags")
    if not isinstance(tags, list):
        tags = None
    else:
        tags = [str(tag) for tag in tags if tag is not None][:50]
    updated = data.get("updated_at") or data.get("updatedAt") or data.get("mtime")
    return {
        "slug": _clip(data.get("slug") or slug, 400),
        "title": _clip(data.get("title") or data.get("name") or slug, 300),
        "body": _clip(body, _MAX_BODY_CHARS),
        "tags": tags,
        "updated_at": str(updated) if updated else None,
    }


def normalize_agent_answer(payload: Any) -> dict[str, Any]:
    data = _as_dict(payload) or {}
    choices = _as_list(data.get("choices"))
    answer = ""
    if choices and isinstance(choices[0], dict):
        message = _as_dict(choices[0].get("message")) or {}
        content = message.get("content")
        if isinstance(content, str):
            answer = content
        elif isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            answer = "\n".join(part for part in parts if part)
    if not answer:
        answer = str(data.get("output_text") or data.get("answer") or "")
    session_id = data.get("session_id") or data.get("id")
    return {
        "answer": _clip(answer, _MAX_TEXT_CHARS),
        "session_id": str(session_id) if session_id else None,
        "citations": [],
    }


class CompanyAgentClient:
    """HTTP client for the organizational knowledge agent."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = _cfg(settings)

    def _require_ready(self) -> tuple[str, str]:
        base = self._settings.COMPANY_AGENT_BASE_URL.strip().rstrip("/")
        key = self._settings.COMPANY_AGENT_API_KEY.strip()
        if not base or not key:
            raise _unavailable(
                "Organizational knowledge agent is not configured (missing COMPANY_AGENT_API_KEY)."
            )
        return base, key

    async def ask(self, question: str, *, session_id: str | None = None) -> dict[str, Any]:
        raise_if_company_agent_loop(self._settings)
        question = question.strip()
        if not question:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``question`` must be a non-empty string.",
            )
        base, key = self._require_ready()
        timeout_s = max(1, int(self._settings.COMPANY_AGENT_TIMEOUT_S or 90))
        url = urljoin(base + "/", "v1/chat/completions")
        body: dict[str, Any] = {
            "messages": [{"role": "user", "content": question}],
        }
        model = self._settings.COMPANY_AGENT_MODEL.strip()
        if model:
            body["model"] = model
        headers = {
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Neura-Knowledge-Hop": "1",
        }
        if session_id and session_id.strip():
            headers["X-Neura-Session-Id"] = session_id.strip()
        logger.info(
            "company_knowledge.ask.start",
            client_id=_caller_client_id(),
            timeout_s=timeout_s,
        )
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(timeout_s, connect=_CONNECT_TIMEOUT_S)
            ) as client:
                response = await client.post(url, json=body, headers=headers)
                response.raise_for_status()
                payload = response.json()
        except httpx.TimeoutException as exc:
            logger.warning("company_knowledge.ask.timeout", error=type(exc).__name__)
            raise _unavailable(
                "Organizational knowledge agent timed out.",
                retry_after_s=30,
            ) from exc
        except httpx.HTTPStatusError as exc:
            logger.warning("company_knowledge.ask.http_status", status=exc.response.status_code)
            _raise_http_status(exc, what="Organizational knowledge agent")
        except httpx.HTTPError as exc:
            logger.warning("company_knowledge.ask.http_error", error=type(exc).__name__)
            raise _unavailable(
                "Organizational knowledge agent is unavailable.",
            ) from exc
        except ValueError as exc:
            raise _unavailable(
                "Organizational knowledge agent returned a non-JSON body.",
            ) from exc
        return normalize_agent_answer(payload)


class KnowledgeStoreClient:
    """HTTP MCP client for curated organizational knowledge reads."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = _cfg(settings)

    def _require_ready(self) -> tuple[str, str, str, str, str]:
        if not self._settings.NEURA_MEMORY_QUERY_ENABLED:
            raise _unavailable("Organizational knowledge reads are disabled.")
        url = self._settings.NEURA_MEMORY_MCP_URL.strip()
        token_url = self._settings.NEURA_MEMORY_MCP_TOKEN_URL.strip()
        client_id = self._settings.NEURA_MEMORY_MCP_CLIENT_ID.strip()
        client_secret = self._settings.NEURA_MEMORY_MCP_CLIENT_SECRET.strip()
        scope = self._settings.NEURA_MEMORY_MCP_SCOPE.strip() or "read"
        if not url or not token_url or not client_id or not client_secret:
            raise _unavailable(
                "Organizational knowledge store is not configured "
                "(missing OAuth client credentials)."
            )
        return url, token_url, client_id, client_secret, scope

    async def _oauth_token(self, client: httpx.AsyncClient) -> str:
        _url, token_url, client_id, client_secret, scope = self._require_ready()
        form = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope,
        }
        try:
            response = await client.post(
                token_url,
                data=form,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.TimeoutException as exc:
            raise _unavailable(
                "Organizational knowledge store token request timed out.",
            ) from exc
        except httpx.HTTPStatusError as exc:
            _raise_http_status(exc, what="Organizational knowledge store token request")
        except httpx.HTTPError as exc:
            raise _unavailable(
                "Organizational knowledge store token request failed.",
            ) from exc
        except ValueError as exc:
            raise _unavailable(
                "Organizational knowledge store token response was not JSON.",
            ) from exc
        if not isinstance(payload, dict):
            raise _unavailable("Organizational knowledge store token response was not an object.")
        access = payload.get("access_token")
        if not isinstance(access, str) or not access.strip():
            raise _unavailable(
                "Organizational knowledge store token response missing access_token."
            )
        return access.strip()

    async def _call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        url, _token_url, _cid, _secret, _scope = self._require_ready()
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        timeout = httpx.Timeout(_KNOWLEDGE_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                token = await self._oauth_token(client)
                response = await client.post(
                    url,
                    json=request,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/json, text/event-stream",
                        "Content-Type": "application/json",
                    },
                )
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                if "text/event-stream" in content_type:
                    payload = _decode_sse(response.text)
                else:
                    payload = response.json()
        except MCPToolError:
            raise
        except httpx.TimeoutException as exc:
            logger.warning("company_knowledge.store.timeout", tool=name)
            raise _unavailable(
                "Organizational knowledge store timed out.",
                retry_after_s=20,
            ) from exc
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "company_knowledge.store.http_status",
                tool=name,
                status=exc.response.status_code,
            )
            _raise_http_status(exc, what="Organizational knowledge store")
        except httpx.HTTPError as exc:
            logger.warning(
                "company_knowledge.store.http_error",
                tool=name,
                error=type(exc).__name__,
            )
            raise _unavailable("Organizational knowledge store is unavailable.") from exc
        except (ValueError, json.JSONDecodeError) as exc:
            raise _unavailable("Organizational knowledge store returned invalid JSON.") from exc
        return _unwrap_tool_payload(payload)

    async def search(self, query: str, *, limit: int = _DEFAULT_SEARCH_LIMIT) -> dict[str, Any]:
        query = query.strip()
        if not query:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``query`` must be a non-empty string.",
            )
        bounded = max(1, min(int(limit), _MAX_SEARCH_LIMIT))
        logger.info(
            "company_knowledge.search.start",
            client_id=_caller_client_id(),
            limit=bounded,
        )
        payload = await self._call_tool("search", {"query": query, "limit": bounded})
        return normalize_search_results(payload, limit=bounded)

    async def query(self, question: str) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``question`` must be a non-empty string.",
            )
        logger.info("company_knowledge.query.start", client_id=_caller_client_id())
        payload = await self._call_tool("query", {"question": question})
        return normalize_query_answer(payload)

    async def get_page(self, slug: str) -> dict[str, Any]:
        slug = slug.strip()
        if not slug:
            raise MCPToolError(
                category="client",
                code="invalid_input",
                message="``slug`` must be a non-empty string.",
            )
        logger.info("company_knowledge.get_page.start", client_id=_caller_client_id())
        payload = await self._call_tool("get_page", {"slug": slug})
        return normalize_page(payload, slug=slug)
