"""Devin integration API router.

Provides API key connection management and proxy endpoints for Devin's REST API.
"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

devin_router = APIRouter(
    prefix="/api/devin",
    tags=["devin"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class DevinConnectionStatus(BaseModel):
    """Devin connection status for the current user."""

    connected: bool
    devin_org_id: str = ""
    devin_principal_name: str = ""
    devin_principal_type: str = ""


class DevinConnectRequest(BaseModel):
    """Request to connect a Devin API key."""

    api_key: str


class DevinConnectResponse(BaseModel):
    """Response after connecting Devin."""

    status: str
    devin_org_id: str = ""
    devin_principal_name: str = ""


class DevinSessionCreateRequest(BaseModel):
    """Request to create a Devin session."""

    prompt: str
    title: str | None = None
    tags: list[str] | None = None
    playbook_id: str | None = None
    knowledge_ids: list[str] | None = None
    secret_ids: list[str] | None = None
    repos: list[str] | None = None
    max_acu_limit: int | None = None
    structured_output_schema: dict[str, Any] | None = None


class DevinSessionMessageRequest(BaseModel):
    """Request to send a message to a Devin session."""

    message: str


class DevinKnowledgeCreateRequest(BaseModel):
    """Request to create a knowledge note."""

    name: str
    body: str
    trigger: str
    pinned_repo: str | None = None


class DevinKnowledgeUpdateRequest(BaseModel):
    """Request to update a knowledge note."""

    name: str | None = None
    body: str | None = None
    trigger: str | None = None


class DevinPlaybookCreateRequest(BaseModel):
    """Request to create a playbook."""

    title: str
    body: str
    macro: str | None = None


class DevinPlaybookUpdateRequest(BaseModel):
    """Request to update a playbook."""

    title: str | None = None
    body: str | None = None
    macro: str | None = None


class DevinSecretCreateRequest(BaseModel):
    """Request to create a secret."""

    type: str
    key: str
    value: str
    is_sensitive: bool = True
    note: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_devin_repo(request: Request):
    """Extract the Devin token repo from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    if not ctx:
        raise HTTPException(503, "Application context not available")
    repo = getattr(ctx, "user_devin_tokens_repo", None)
    if not repo:
        raise HTTPException(503, "Devin integration not configured")
    return repo


def _get_user_id(request: Request) -> str:
    """Extract the current user ID from the request state."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Not authenticated")
    if hasattr(user, "id"):
        return user.id
    if isinstance(user, dict) and "id" in user:
        return user["id"]
    raise HTTPException(401, "Not authenticated")


async def _get_devin_client(request: Request):
    """Build a DevinClient for the current user's stored API key.

    Returns the client (caller must close it). Raises 401 if not connected.
    """
    from neura.devin.client import DevinClient
    from neura.devin.crypto import decrypt_token

    repo = _get_devin_repo(request)
    user_id = _get_user_id(request)
    token_row = await repo.get_by_user(user_id)
    if not token_row:
        raise HTTPException(401, "Devin account not connected. Connect via POST /api/devin/connect")

    api_key = decrypt_token(token_row["api_key"])
    org_id = token_row.get("devin_org_id", "")
    return DevinClient(api_key, org_id=org_id)


def _handle_devin_error(exc: Exception) -> None:
    """Convert Devin client exceptions to HTTPExceptions."""
    from neura.devin.errors import DevinAPIError, DevinAuthError, DevinRateLimitError

    if isinstance(exc, DevinAuthError):
        raise HTTPException(
            401,
            "Devin authentication failed. Your API key may have been revoked. "
            "Please reconnect via POST /api/devin/connect",
        )
    if isinstance(exc, DevinRateLimitError):
        raise HTTPException(429, "Devin API rate limit exceeded. Please try again later.")
    if isinstance(exc, DevinAPIError):
        raise HTTPException(exc.status_code or 502, f"Devin API error: {exc}")
    raise HTTPException(502, f"Devin API error: {exc}")


# ---------------------------------------------------------------------------
# Connection endpoints
# ---------------------------------------------------------------------------


@devin_router.get("/status", response_model=DevinConnectionStatus)
async def devin_status(request: Request) -> DevinConnectionStatus:
    """Get the current user's Devin connection status."""
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "user_devin_tokens_repo", None) if ctx else None
    if not repo:
        return DevinConnectionStatus(connected=False)

    user_id = _get_user_id(request)
    token_row = await repo.get_by_user(user_id)
    if not token_row:
        return DevinConnectionStatus(connected=False)

    return DevinConnectionStatus(
        connected=True,
        devin_org_id=token_row.get("devin_org_id", ""),
        devin_principal_name=token_row.get("devin_principal_name", ""),
        devin_principal_type=token_row.get("devin_principal_type", ""),
    )


@devin_router.post("/connect", response_model=DevinConnectResponse)
async def devin_connect(body: DevinConnectRequest, request: Request) -> DevinConnectResponse:
    """Connect a Devin API key to the current user's profile.

    Validates the key by calling GET /v3/self, then encrypts and stores it.
    """
    from neura.devin.client import DevinClient
    from neura.devin.crypto import encrypt_token
    from neura.devin.errors import DevinAPIError

    repo = _get_devin_repo(request)
    user_id = _get_user_id(request)

    api_key = body.api_key.strip()
    if not api_key:
        raise HTTPException(400, "API key is required")

    # Validate key by calling /v3/self
    client = DevinClient(api_key)
    try:
        self_info = await client.get_self()
    except DevinAPIError as exc:
        _handle_devin_error(exc)
    finally:
        await client.close()

    # Extract org and principal info from the response
    # The /v3/self response structure may vary; extract what we can.
    org_id = ""
    principal_name = ""
    principal_type = ""

    if isinstance(self_info, dict):
        org_id = self_info.get("org_id", "") or self_info.get("organization_id", "")
        principal_name = self_info.get("name", "") or self_info.get("display_name", "")
        principal_type = self_info.get("type", "") or self_info.get("principal_type", "")

        # Check nested structures
        if not org_id and "organization" in self_info:
            org_id = self_info["organization"].get("id", "")
        if not principal_name and "user" in self_info:
            principal_name = self_info["user"].get("name", "")

    # Encrypt and store
    encrypted_key = encrypt_token(api_key)
    await repo.upsert(
        user_id=user_id,
        devin_org_id=org_id,
        api_key=encrypted_key,
        devin_principal_name=principal_name,
        devin_principal_type=principal_type,
    )

    logger.info(
        "devin.connected",
        user_id=user_id,
        org_id=org_id,
        principal_type=principal_type,
    )

    return DevinConnectResponse(
        status="connected",
        devin_org_id=org_id,
        devin_principal_name=principal_name,
    )


@devin_router.delete("/disconnect")
async def devin_disconnect(request: Request) -> dict[str, str]:
    """Disconnect the current user's Devin account."""
    repo = _get_devin_repo(request)
    user_id = _get_user_id(request)
    await repo.delete(user_id)
    logger.info("devin.disconnected", user_id=user_id)
    return {"status": "disconnected"}


# ---------------------------------------------------------------------------
# Session proxy endpoints
# ---------------------------------------------------------------------------


@devin_router.post("/sessions")
async def create_session(body: DevinSessionCreateRequest, request: Request) -> dict[str, Any]:
    """Create a new Devin session."""
    client = await _get_devin_client(request)
    try:
        return await client.create_session(
            body.prompt,
            title=body.title,
            tags=body.tags,
            playbook_id=body.playbook_id,
            knowledge_ids=body.knowledge_ids,
            secret_ids=body.secret_ids,
            repos=body.repos,
            max_acu_limit=body.max_acu_limit,
            structured_output_schema=body.structured_output_schema,
        )
    except Exception as exc:
        _handle_devin_error(exc)
        return {}  # unreachable
    finally:
        await client.close()


@devin_router.get("/sessions")
async def list_sessions(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    status: str | None = Query(None),
    tags: str | None = Query(None, description="Comma-separated tags"),
    created_after: str | None = Query(None),
    created_before: str | None = Query(None),
) -> dict[str, Any]:
    """List Devin sessions."""
    client = await _get_devin_client(request)
    try:
        tag_list = tags.split(",") if tags else None
        return await client.list_sessions(
            limit=limit,
            status=status,
            tags=tag_list,
            created_after=created_after,
            created_before=created_before,
        )
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.get("/sessions/{session_id}")
async def get_session(session_id: str, request: Request) -> dict[str, Any]:
    """Get Devin session details."""
    client = await _get_devin_client(request)
    try:
        return await client.get_session(session_id)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.delete("/sessions/{session_id}")
async def terminate_session(
    session_id: str,
    request: Request,
    archive: bool = Query(False),
) -> dict[str, Any]:
    """Terminate a Devin session."""
    client = await _get_devin_client(request)
    try:
        return await client.terminate_session(session_id, archive=archive)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.post("/sessions/{session_id}/messages")
async def send_message(
    session_id: str, body: DevinSessionMessageRequest, request: Request
) -> dict[str, Any]:
    """Send a message to a Devin session."""
    client = await _get_devin_client(request)
    try:
        return await client.send_message(session_id, body.message)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.get("/sessions/{session_id}/messages")
async def get_messages(
    session_id: str,
    request: Request,
    limit: int = Query(100, ge=1, le=200),
) -> dict[str, Any]:
    """Get messages for a Devin session."""
    client = await _get_devin_client(request)
    try:
        return await client.get_messages(session_id, limit=limit)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.get("/sessions/{session_id}/attachments")
async def get_attachments(session_id: str, request: Request) -> dict[str, Any]:
    """Get attachments for a Devin session."""
    client = await _get_devin_client(request)
    try:
        return await client.get_attachments(session_id)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.post("/sessions/{session_id}/archive")
async def archive_session(session_id: str, request: Request) -> dict[str, Any]:
    """Archive a Devin session."""
    client = await _get_devin_client(request)
    try:
        return await client.archive_session(session_id)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# Knowledge proxy endpoints
# ---------------------------------------------------------------------------


@devin_router.get("/knowledge")
async def list_knowledge(request: Request) -> dict[str, Any]:
    """List Devin knowledge notes."""
    client = await _get_devin_client(request)
    try:
        return await client.list_knowledge()
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.post("/knowledge")
async def create_knowledge(body: DevinKnowledgeCreateRequest, request: Request) -> dict[str, Any]:
    """Create a Devin knowledge note."""
    client = await _get_devin_client(request)
    try:
        return await client.create_knowledge(
            name=body.name,
            body=body.body,
            trigger=body.trigger,
            pinned_repo=body.pinned_repo,
        )
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.put("/knowledge/{note_id}")
async def update_knowledge(
    note_id: str, body: DevinKnowledgeUpdateRequest, request: Request
) -> dict[str, Any]:
    """Update a Devin knowledge note."""
    client = await _get_devin_client(request)
    try:
        return await client.update_knowledge(
            note_id, name=body.name, body=body.body, trigger=body.trigger
        )
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.delete("/knowledge/{note_id}")
async def delete_knowledge(note_id: str, request: Request) -> dict[str, Any]:
    """Delete a Devin knowledge note."""
    client = await _get_devin_client(request)
    try:
        return await client.delete_knowledge(note_id)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# Playbook proxy endpoints
# ---------------------------------------------------------------------------


@devin_router.get("/playbooks")
async def list_playbooks(request: Request) -> dict[str, Any]:
    """List Devin playbooks."""
    client = await _get_devin_client(request)
    try:
        return await client.list_playbooks()
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.get("/playbooks/{playbook_id}")
async def get_playbook(playbook_id: str, request: Request) -> dict[str, Any]:
    """Get a Devin playbook."""
    client = await _get_devin_client(request)
    try:
        return await client.get_playbook(playbook_id)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.post("/playbooks")
async def create_playbook(body: DevinPlaybookCreateRequest, request: Request) -> dict[str, Any]:
    """Create a Devin playbook."""
    client = await _get_devin_client(request)
    try:
        return await client.create_playbook(title=body.title, body=body.body, macro=body.macro)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.put("/playbooks/{playbook_id}")
async def update_playbook(
    playbook_id: str, body: DevinPlaybookUpdateRequest, request: Request
) -> dict[str, Any]:
    """Update a Devin playbook."""
    client = await _get_devin_client(request)
    try:
        return await client.update_playbook(
            playbook_id, title=body.title, body=body.body, macro=body.macro
        )
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.delete("/playbooks/{playbook_id}")
async def delete_playbook(playbook_id: str, request: Request) -> dict[str, Any]:
    """Delete a Devin playbook."""
    client = await _get_devin_client(request)
    try:
        return await client.delete_playbook(playbook_id)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# Secrets proxy endpoints
# ---------------------------------------------------------------------------


@devin_router.get("/secrets")
async def list_secrets(request: Request) -> dict[str, Any]:
    """List Devin secrets (metadata only)."""
    client = await _get_devin_client(request)
    try:
        return await client.list_secrets()
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.post("/secrets")
async def create_secret(body: DevinSecretCreateRequest, request: Request) -> dict[str, Any]:
    """Create a Devin secret."""
    client = await _get_devin_client(request)
    try:
        return await client.create_secret(
            type=body.type,
            key=body.key,
            value=body.value,
            is_sensitive=body.is_sensitive,
            note=body.note,
        )
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


@devin_router.delete("/secrets/{secret_id}")
async def delete_secret(secret_id: str, request: Request) -> dict[str, Any]:
    """Delete a Devin secret."""
    client = await _get_devin_client(request)
    try:
        return await client.delete_secret(secret_id)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# Consumption endpoint
# ---------------------------------------------------------------------------


@devin_router.get("/consumption")
async def get_consumption(
    request: Request,
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
) -> dict[str, Any]:
    """Get Devin daily consumption data."""
    client = await _get_devin_client(request)
    try:
        return await client.get_consumption(start_date=start_date, end_date=end_date)
    except Exception as exc:
        _handle_devin_error(exc)
        return {}
    finally:
        await client.close()
