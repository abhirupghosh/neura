"""PostHog query-API client for the website-inquiry interaction pull.

Project 030 / ADR-0028. Reads only: given the ``posthogDistinctId`` and
``posthogSessionId`` a marketing-form submission carried, fetch a
bounded summary of what that person did before submitting, so a
salesperson opening the lead sees the visit rather than a name and an
email.

Everything goes through ``POST {host}/api/projects/{project}/query/``
with a ``HogQLQuery``. Constraints that shaped this module:

* **Personal API keys reject ``OFFSET``.** Pagination is keyset on
  ``timestamp``: each page asks for rows strictly older than the last
  row of the previous page. :meth:`PostHogClient.fetch_person_events`
  implements that.
* **Every query carries a ``name``.** PostHog records it in
  ``query_log``, which is the only way to attribute cost/latency back
  to a caller once the key is shared across the team.
* **HogQL placeholders, never string interpolation.** ``distinct_id`` /
  ``session_id`` arrive inside client-controlled JSON on a public
  webhook. They are bound through the query's ``values`` map, and
  :func:`is_safe_posthog_token` gates them *before* they get anywhere
  near a query — belt and braces, because a placeholder map that a
  future API version silently ignores would otherwise turn into
  injection.
* **The query endpoint has a ~10s execution limit.** Pages are small
  and the HTTP timeout is set above the server-side limit so a server
  timeout surfaces as a PostHog error rather than a client disconnect.
* **Session-recording lookups default to ``date_from=-3d``.** That
  default silently hides older sessions, so
  :meth:`PostHogClient.session_recording_exists` always passes an
  explicit ``date_from`` (``-90d`` by default).
* **429 is expected.** The key is team-shared and PostHog's query API
  is rate-limited per project; retries are bounded and honour
  ``Retry-After``.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
import structlog

from neura.errors import NeuraError

log = structlog.get_logger(__name__)

DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1.0
MAX_RETRY_AFTER_SECONDS = 30.0

# PostHog's query endpoint caps execution at roughly 10 seconds. Keep
# pages small enough that a page reliably lands inside that window.
DEFAULT_EVENT_PAGE_SIZE = 200
DEFAULT_MAX_EVENTS = 1000

# The session-recordings list API defaults to ``date_from=-3d``, which
# silently hides anything older. Always send an explicit window.
DEFAULT_RECORDING_DATE_FROM = "-90d"

# ``distinct_id`` / ``session_id`` are opaque tokens minted by
# posthog-js — UUIDv7-ish by default, but a site may set a custom id.
# Accept URL-safe opaque tokens only; anything with quotes, braces,
# whitespace or control characters is rejected outright.
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@+-]{0,199}$")


class PostHogError(NeuraError):
    """Error from the PostHog query API."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        code: str = "",
        details: dict | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details)
        self.status_code = status_code


class PostHogRateLimitError(PostHogError):
    """Rate limit exceeded on the PostHog query API."""

    def __init__(
        self,
        message: str = "PostHog API rate limit exceeded",
        *,
        retry_after: float = 0,
    ) -> None:
        super().__init__(message, status_code=429, code="rate_limited")
        self.retry_after = retry_after


class PostHogAuthError(PostHogError):
    """The personal API key was rejected."""

    def __init__(self, message: str = "PostHog authentication failed") -> None:
        super().__init__(message, status_code=401, code="auth_error")


def is_safe_posthog_token(value: Any) -> bool:
    """Return whether ``value`` is a safe opaque PostHog identifier.

    Called on ``posthogDistinctId`` / ``posthogSessionId`` *before* they
    are used in any query. These arrive from client-controlled JSON on a
    public webhook, so the gate is an allowlist of URL-safe token
    characters rather than a denylist of dangerous ones.
    """
    return isinstance(value, str) and bool(_SAFE_TOKEN_RE.fullmatch(value))


class PostHogClient:
    """Async read client for the PostHog query + session-recording APIs.

    One instance is bound to one personal API key and project. Pass a
    shared ``httpx.AsyncClient`` to reuse connections; otherwise the
    client owns one and :meth:`close` disposes of it.
    """

    def __init__(
        self,
        api_key: str,
        *,
        project_id: str,
        api_host: str = "https://us.posthog.com",
        http_client: httpx.AsyncClient | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if not api_key:
            raise ValueError("PostHog client requires a non-empty personal API key")
        if not project_id:
            raise ValueError("PostHog client requires a project id")
        self._api_key = api_key
        self._project_id = project_id
        self._api_host = api_host.rstrip("/")
        self._timeout = timeout
        self._external_client = http_client
        self._client = http_client or httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        """Close the underlying HTTP client if this instance owns it."""
        if self._external_client is None:
            await self._client.aclose()

    async def __aenter__(self) -> PostHogClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # -----------------------------------------------------------------
    # Transport
    # -----------------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    def _project_url(self, path: str) -> str:
        return f"{self._api_host}/api/projects/{self._project_id}{path}"

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute one request with bounded 429 / transport retries."""
        last_exc: Exception | None = None

        for attempt in range(MAX_RETRIES):
            try:
                response = await self._client.request(
                    method,
                    url,
                    headers=self._headers(),
                    json=json,
                    params=params,
                )
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < MAX_RETRIES - 1:
                    log.warning("posthog.request_retry", attempt=attempt + 1, error=str(exc))
                    await asyncio.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
                    continue
                raise PostHogError(f"PostHog request failed: {exc}") from exc

            if response.status_code == 429:
                retry_after = _retry_after_seconds(response)
                if attempt < MAX_RETRIES - 1 and retry_after <= MAX_RETRY_AFTER_SECONDS:
                    log.warning(
                        "posthog.rate_limited",
                        attempt=attempt + 1,
                        wait_seconds=retry_after,
                    )
                    await asyncio.sleep(retry_after)
                    continue
                raise PostHogRateLimitError(retry_after=retry_after)

            if response.status_code in (401, 403):
                raise PostHogAuthError()

            if response.status_code >= 400:
                raise PostHogError(
                    f"PostHog API error: {response.text[:500]}",
                    status_code=response.status_code,
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise PostHogError("PostHog returned a non-JSON body") from exc
            return payload if isinstance(payload, dict) else {"results": payload}

        msg = f"PostHog request failed after {MAX_RETRIES} attempts"
        raise PostHogError(msg) from last_exc

    # -----------------------------------------------------------------
    # HogQL
    # -----------------------------------------------------------------

    async def run_hogql(
        self,
        query: str,
        *,
        name: str,
        values: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one HogQL query and return the raw ``/query/`` response.

        ``name`` is mandatory, not optional-with-a-default: PostHog
        surfaces it in ``query_log``, and an unnamed query from a
        shared personal API key is unattributable when someone asks
        which integration burned the project's query budget.

        ``values`` is the HogQL placeholder map — the ``{key}`` tokens
        in ``query`` are substituted server-side. Callers must never
        build ``query`` with f-strings over untrusted input.
        """
        body: dict[str, Any] = {
            "query": {
                "kind": "HogQLQuery",
                "query": query,
                "name": name,
            }
        }
        if values:
            body["query"]["values"] = values
        return await self._request("POST", self._project_url("/query/"), json=body)

    async def fetch_person_events(
        self,
        distinct_id: str,
        *,
        page_size: int = DEFAULT_EVENT_PAGE_SIZE,
        max_events: int = DEFAULT_MAX_EVENTS,
        before: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return a bounded, newest-first event list for ``distinct_id``.

        Keyset-paginated on ``timestamp``: personal API keys are
        rejected when a query uses ``OFFSET``, so each page asks for
        rows strictly older than the previous page's last timestamp.
        Bounded by ``max_events`` so a bot with 50k pageviews can't turn
        one lead into a multi-minute crawl.
        """
        if not is_safe_posthog_token(distinct_id):
            raise ValueError("distinct_id is not a safe PostHog token")

        collected: list[dict[str, Any]] = []
        cursor = before
        while len(collected) < max_events:
            limit = min(page_size, max_events - len(collected))
            values: dict[str, Any] = {"distinct_id": distinct_id, "limit": limit}
            clause = ""
            if cursor is not None:
                clause = "AND timestamp < {before} "
                values["before"] = cursor
            page = await self.run_hogql(
                "SELECT uuid, event, timestamp, "
                "properties.$current_url, properties.$pathname, "
                "properties.$session_id "
                "FROM events "
                "WHERE distinct_id = {distinct_id} "
                f"{clause}"
                "ORDER BY timestamp DESC "
                "LIMIT {limit}",
                name="neura.website_inquiry.person_events",
                values=values,
            )
            rows = _rows(page)
            collected.extend(_event_row_to_dict(row) for row in rows)
            if len(rows) < limit:
                break
            cursor = collected[-1]["timestamp"]
            if not cursor:
                break
        return collected

    async def fetch_session_events(
        self,
        session_id: str,
        *,
        page_size: int = DEFAULT_EVENT_PAGE_SIZE,
        max_events: int = DEFAULT_MAX_EVENTS,
    ) -> list[dict[str, Any]]:
        """Return the submitting session's events, oldest-first.

        The session is the part a salesperson actually reads, so it is
        fetched in full (up to ``max_events``) rather than summarized.
        Same keyset-on-``timestamp`` pagination as
        :meth:`fetch_person_events`, ascending here so the list reads
        as a story.
        """
        if not is_safe_posthog_token(session_id):
            raise ValueError("session_id is not a safe PostHog token")

        collected: list[dict[str, Any]] = []
        cursor: str | None = None
        while len(collected) < max_events:
            limit = min(page_size, max_events - len(collected))
            values: dict[str, Any] = {"session_id": session_id, "limit": limit}
            clause = ""
            if cursor is not None:
                clause = "AND timestamp > {after} "
                values["after"] = cursor
            page = await self.run_hogql(
                "SELECT uuid, event, timestamp, "
                "properties.$current_url, properties.$pathname, "
                "properties.$session_id "
                "FROM events "
                "WHERE properties.$session_id = {session_id} "
                f"{clause}"
                "ORDER BY timestamp ASC "
                "LIMIT {limit}",
                name="neura.website_inquiry.session_events",
                values=values,
            )
            rows = _rows(page)
            collected.extend(_event_row_to_dict(row) for row in rows)
            if len(rows) < limit:
                break
            cursor = collected[-1]["timestamp"]
            if not cursor:
                break
        return collected

    async def session_recording_exists(
        self,
        session_id: str,
        *,
        date_from: str = DEFAULT_RECORDING_DATE_FROM,
    ) -> bool:
        """Return whether a replay exists for ``session_id``.

        ``date_from`` is always sent explicitly. The API's own default
        is ``-3d``, which silently reports "no recording" for a session
        four days old — an easy way to record a false negative on a
        lead that sat in the queue over a long weekend.
        """
        if not is_safe_posthog_token(session_id):
            raise ValueError("session_id is not a safe PostHog token")
        payload = await self._request(
            "GET",
            self._project_url("/session_recordings/"),
            params={
                "session_ids": f'["{session_id}"]',
                "date_from": date_from,
                "limit": 1,
            },
        )
        results = payload.get("results")
        return bool(isinstance(results, list) and results)


# ---------------------------------------------------------------------------
# Response shaping
# ---------------------------------------------------------------------------

_EVENT_COLUMNS = ("uuid", "event", "timestamp", "url", "pathname", "session_id")


def _rows(payload: dict[str, Any]) -> list[Any]:
    """Extract the row list from a ``/query/`` response."""
    results = payload.get("results")
    return results if isinstance(results, list) else []


def _event_row_to_dict(row: Any) -> dict[str, Any]:
    """Map a positional HogQL row onto the summary field names.

    HogQL returns ``results`` as arrays positioned by the SELECT list,
    not objects, so the column order here must track the SELECT in
    :meth:`PostHogClient.fetch_person_events` /
    :meth:`PostHogClient.fetch_session_events`. A dict row (some API
    versions, and every test double that finds it more readable) is
    passed through with only the known keys kept.
    """
    if isinstance(row, dict):
        return {key: row.get(key) for key in _EVENT_COLUMNS}
    if not isinstance(row, list | tuple):
        return dict.fromkeys(_EVENT_COLUMNS)
    padded = list(row) + [None] * (len(_EVENT_COLUMNS) - len(row))
    return {key: _stringify(value) for key, value in zip(_EVENT_COLUMNS, padded, strict=False)}


def _stringify(value: Any) -> Any:
    """Normalize datetimes to ISO strings; pass everything else through."""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _retry_after_seconds(response: httpx.Response) -> float:
    """Parse ``Retry-After``, defaulting to 60s when absent or malformed."""
    raw = response.headers.get("Retry-After", "")
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 60.0


__all__ = [
    "DEFAULT_RECORDING_DATE_FROM",
    "PostHogAuthError",
    "PostHogClient",
    "PostHogError",
    "PostHogRateLimitError",
    "is_safe_posthog_token",
]
