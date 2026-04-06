"""Devin REST API client (v3)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import structlog

from neura.devin.errors import DevinAPIError, DevinAuthError, DevinRateLimitError

logger = structlog.get_logger(__name__)

_DEVIN_API_URL = "https://api.devin.ai/v3"
_DEFAULT_TIMEOUT = 30.0
_MAX_RETRIES = 3
_RETRY_BACKOFF = 1.0


class DevinClient:
    """Async client for the Devin REST API v3.

    Uses httpx for HTTP transport with automatic retry and rate limit handling.
    Most endpoints are scoped under ``/organizations/{org_id}/``.
    """

    def __init__(
        self,
        api_key: str,
        *,
        org_id: str = "",
        base_url: str = _DEVIN_API_URL,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> None:
        self._api_key = api_key
        self._org_id = org_id
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )

    @property
    def org_id(self) -> str:
        return self._org_id

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    async def __aenter__(self) -> DevinClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # -----------------------------------------------------------------
    # Internal request helper
    # -----------------------------------------------------------------

    def _url(self, path: str) -> str:
        """Build full URL. Paths starting with ``/`` are absolute from base_url."""
        return f"{self._base_url}{path}"

    def _org_url(self, path: str) -> str:
        """Build org-scoped URL: ``/organizations/{org_id}/{path}``."""
        return self._url(f"/organizations/{self._org_id}{path}")

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any] | list[Any]:
        """Execute an HTTP request with retry and rate limit handling."""
        # Strip None values from params
        if params:
            params = {k: v for k, v in params.items() if v is not None}

        last_exc: Exception | None = None

        for attempt in range(_MAX_RETRIES):
            try:
                response = await self._client.request(method, url, json=json, params=params)

                # Rate limiting
                if response.status_code == 429:
                    retry_after = float(response.headers.get("Retry-After", "60"))
                    if retry_after > 10:
                        raise DevinRateLimitError(retry_after=retry_after)
                    wait = min(retry_after, 10)
                    logger.warning(
                        "devin.rate_limited",
                        attempt=attempt + 1,
                        wait_seconds=wait,
                    )
                    if attempt < _MAX_RETRIES - 1:
                        await asyncio.sleep(wait)
                        continue
                    raise DevinRateLimitError(retry_after=retry_after)

                # Auth errors
                if response.status_code in (401, 403):
                    raise DevinAuthError()

                # No content (successful DELETE)
                if response.status_code == 204:
                    return {}

                # Other HTTP errors
                if response.status_code >= 400:
                    raise DevinAPIError(
                        f"Devin API error: {response.text}",
                        status_code=response.status_code,
                    )

                return response.json()

            except (DevinRateLimitError, DevinAuthError):
                raise
            except DevinAPIError:
                raise
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < _MAX_RETRIES - 1:
                    logger.warning(
                        "devin.request_retry",
                        attempt=attempt + 1,
                        error=str(exc),
                    )
                    await asyncio.sleep(_RETRY_BACKOFF * (attempt + 1))
                    continue
                raise DevinAPIError(
                    f"Devin API request failed: {exc}",
                    status_code=0,
                ) from exc

        msg = f"Devin API request failed after {_MAX_RETRIES} retries"
        raise DevinAPIError(msg) if last_exc is None else DevinAPIError(msg) from last_exc

    # -----------------------------------------------------------------
    # Identity
    # -----------------------------------------------------------------

    async def get_self(self) -> dict[str, Any]:
        """Get info about the authenticated principal.

        Returns org_id, principal name/type. Used to validate API keys.
        """
        result = await self._request("GET", self._url("/self"))
        return result if isinstance(result, dict) else {}

    # -----------------------------------------------------------------
    # Sessions
    # -----------------------------------------------------------------

    async def create_session(
        self,
        prompt: str,
        *,
        title: str | None = None,
        tags: list[str] | None = None,
        playbook_id: str | None = None,
        knowledge_ids: list[str] | None = None,
        secret_ids: list[str] | None = None,
        repos: list[str] | None = None,
        max_acu_limit: int | None = None,
        structured_output_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a new Devin session."""
        body: dict[str, Any] = {"prompt": prompt}
        if title is not None:
            body["title"] = title
        if tags is not None:
            body["tags"] = tags
        if playbook_id is not None:
            body["playbook_id"] = playbook_id
        if knowledge_ids is not None:
            body["knowledge_ids"] = knowledge_ids
        if secret_ids is not None:
            body["secret_ids"] = secret_ids
        if repos is not None:
            body["repos"] = repos
        if max_acu_limit is not None:
            body["max_acu_limit"] = max_acu_limit
        if structured_output_schema is not None:
            body["structured_output_schema"] = structured_output_schema
        result = await self._request("POST", self._org_url("/sessions"), json=body)
        return result if isinstance(result, dict) else {}

    async def list_sessions(
        self,
        *,
        limit: int = 50,
        status: str | None = None,
        tags: list[str] | None = None,
        created_after: str | None = None,
        created_before: str | None = None,
    ) -> dict[str, Any]:
        """List sessions with optional filters."""
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        if tags:
            params["tags"] = ",".join(tags)
        if created_after:
            params["created_after"] = created_after
        if created_before:
            params["created_before"] = created_before
        result = await self._request("GET", self._org_url("/sessions"), params=params)
        return result if isinstance(result, dict) else {}

    async def get_session(self, session_id: str) -> dict[str, Any]:
        """Get session details."""
        result = await self._request("GET", self._org_url(f"/sessions/{session_id}"))
        return result if isinstance(result, dict) else {}

    async def terminate_session(self, session_id: str, *, archive: bool = False) -> dict[str, Any]:
        """Terminate (delete) a session."""
        params: dict[str, Any] = {}
        if archive:
            params["archive"] = "true"
        result = await self._request(
            "DELETE", self._org_url(f"/sessions/{session_id}"), params=params or None
        )
        return result if isinstance(result, dict) else {}

    async def send_message(self, session_id: str, message: str) -> dict[str, Any]:
        """Send a message to a session (auto-resumes if suspended)."""
        result = await self._request(
            "POST",
            self._org_url(f"/sessions/{session_id}/messages"),
            json={"message": message},
        )
        return result if isinstance(result, dict) else {}

    async def get_messages(self, session_id: str, *, limit: int = 100) -> dict[str, Any]:
        """Get messages for a session."""
        result = await self._request(
            "GET",
            self._org_url(f"/sessions/{session_id}/messages"),
            params={"limit": limit},
        )
        return result if isinstance(result, dict) else {}

    async def get_attachments(self, session_id: str) -> dict[str, Any]:
        """Get attachments for a session."""
        result = await self._request("GET", self._org_url(f"/sessions/{session_id}/attachments"))
        return result if isinstance(result, dict) else {}

    async def archive_session(self, session_id: str) -> dict[str, Any]:
        """Archive a session."""
        result = await self._request("POST", self._org_url(f"/sessions/{session_id}/archive"))
        return result if isinstance(result, dict) else {}

    async def get_session_tags(self, session_id: str) -> dict[str, Any]:
        """Get tags for a session."""
        result = await self._request("GET", self._org_url(f"/sessions/{session_id}/tags"))
        return result if isinstance(result, dict) else {}

    async def set_session_tags(self, session_id: str, tags: list[str]) -> dict[str, Any]:
        """Replace all tags on a session."""
        result = await self._request(
            "PUT",
            self._org_url(f"/sessions/{session_id}/tags"),
            json={"tags": tags},
        )
        return result if isinstance(result, dict) else {}

    # -----------------------------------------------------------------
    # Knowledge Notes
    # -----------------------------------------------------------------

    async def list_knowledge(self) -> dict[str, Any]:
        """List knowledge notes."""
        result = await self._request("GET", self._org_url("/knowledge/notes"))
        return result if isinstance(result, dict) else {}

    async def create_knowledge(
        self,
        *,
        name: str,
        body: str,
        trigger: str,
        pinned_repo: str | None = None,
    ) -> dict[str, Any]:
        """Create a knowledge note."""
        payload: dict[str, Any] = {"name": name, "body": body, "trigger": trigger}
        if pinned_repo is not None:
            payload["pinned_repo"] = pinned_repo
        result = await self._request("POST", self._org_url("/knowledge/notes"), json=payload)
        return result if isinstance(result, dict) else {}

    async def update_knowledge(
        self,
        note_id: str,
        *,
        name: str | None = None,
        body: str | None = None,
        trigger: str | None = None,
    ) -> dict[str, Any]:
        """Update a knowledge note."""
        payload: dict[str, Any] = {}
        if name is not None:
            payload["name"] = name
        if body is not None:
            payload["body"] = body
        if trigger is not None:
            payload["trigger"] = trigger
        result = await self._request(
            "PUT", self._org_url(f"/knowledge/notes/{note_id}"), json=payload
        )
        return result if isinstance(result, dict) else {}

    async def delete_knowledge(self, note_id: str) -> dict[str, Any]:
        """Delete a knowledge note."""
        result = await self._request("DELETE", self._org_url(f"/knowledge/notes/{note_id}"))
        return result if isinstance(result, dict) else {}

    # -----------------------------------------------------------------
    # Playbooks
    # -----------------------------------------------------------------

    async def list_playbooks(self) -> dict[str, Any]:
        """List playbooks."""
        result = await self._request("GET", self._org_url("/playbooks"))
        return result if isinstance(result, dict) else {}

    async def get_playbook(self, playbook_id: str) -> dict[str, Any]:
        """Get a playbook by ID."""
        result = await self._request("GET", self._org_url(f"/playbooks/{playbook_id}"))
        return result if isinstance(result, dict) else {}

    async def create_playbook(
        self,
        *,
        title: str,
        body: str,
        macro: str | None = None,
    ) -> dict[str, Any]:
        """Create a playbook."""
        payload: dict[str, Any] = {"title": title, "body": body}
        if macro is not None:
            payload["macro"] = macro
        result = await self._request("POST", self._org_url("/playbooks"), json=payload)
        return result if isinstance(result, dict) else {}

    async def update_playbook(
        self,
        playbook_id: str,
        *,
        title: str | None = None,
        body: str | None = None,
        macro: str | None = None,
    ) -> dict[str, Any]:
        """Update a playbook."""
        payload: dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if body is not None:
            payload["body"] = body
        if macro is not None:
            payload["macro"] = macro
        result = await self._request(
            "PUT", self._org_url(f"/playbooks/{playbook_id}"), json=payload
        )
        return result if isinstance(result, dict) else {}

    async def delete_playbook(self, playbook_id: str) -> dict[str, Any]:
        """Delete a playbook."""
        result = await self._request("DELETE", self._org_url(f"/playbooks/{playbook_id}"))
        return result if isinstance(result, dict) else {}

    # -----------------------------------------------------------------
    # Secrets
    # -----------------------------------------------------------------

    async def list_secrets(self) -> dict[str, Any]:
        """List secrets (metadata only, no values)."""
        result = await self._request("GET", self._org_url("/secrets"))
        return result if isinstance(result, dict) else {}

    async def create_secret(
        self,
        *,
        type: str,
        key: str,
        value: str,
        is_sensitive: bool = True,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Create a secret."""
        payload: dict[str, Any] = {
            "type": type,
            "key": key,
            "value": value,
            "is_sensitive": is_sensitive,
        }
        if note is not None:
            payload["note"] = note
        result = await self._request("POST", self._org_url("/secrets"), json=payload)
        return result if isinstance(result, dict) else {}

    async def delete_secret(self, secret_id: str) -> dict[str, Any]:
        """Delete a secret."""
        result = await self._request("DELETE", self._org_url(f"/secrets/{secret_id}"))
        return result if isinstance(result, dict) else {}

    # -----------------------------------------------------------------
    # Consumption
    # -----------------------------------------------------------------

    async def get_consumption(
        self,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        """Get daily consumption data."""
        params: dict[str, Any] = {}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        result = await self._request(
            "GET", self._org_url("/consumption/daily"), params=params or None
        )
        return result if isinstance(result, dict) else {}
