"""Directory read. A host quiet for more than 120 seconds is stale and its sessions read unknown.

``pending_messages`` stays 0 until the message slice fills it. The repository argument is
``mesh_repo`` so the directory filter can be named ``repo``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.mesh.models import HostOwner, HostView, SessionsResponse, SessionView

STALE_AFTER_SECONDS = 120
_SKIP = {"session_id", "state", "pending_messages"}
_FIELDS = [name for name in SessionView.model_fields if name not in _SKIP]


async def list_directory(
    mesh_repo: Any, user_repo: Any, message_repo: Any = None, **filters: Any
) -> SessionsResponse:
    now = filters.get("now") or datetime.now(UTC)
    wanted_state = filters.get("state")
    tenant_id = filters.get("tenant_id") or DEFAULT_TENANT_ID
    list_kwargs: dict[str, Any] = {
        "ticket_id": filters.get("ticket_id"),
        "repo": filters.get("repo"),
        "user_id": filters.get("user_id"),
        "tool": filters.get("tool"),
        "state": None,
        "include_gone": bool(filters.get("include_gone") or False),
    }
    if tenant_id != DEFAULT_TENANT_ID:
        list_kwargs["tenant_id"] = tenant_id
    hosts = await mesh_repo.list_hosts(**list_kwargs)
    ids = [host["user_id"] for host in hosts]
    profiles = {row["id"]: row for row in await user_repo.list_profiles(ids)}
    session_ids = [session["id"] for host in hosts for session in host["sessions"]]
    pending: dict[Any, int] = {}
    if message_repo is not None and session_ids:
        pending = await message_repo.pending_counts(session_ids, tenant_id=tenant_id)
    views: list[HostView] = []
    for host in hosts:
        stale = now - host["last_seen_at"] > timedelta(seconds=STALE_AFTER_SECONDS)
        session_views: list[SessionView] = []
        for session in host["sessions"]:
            effective_state = "unknown" if stale else session["state"]
            if wanted_state is not None and effective_state != wanted_state:
                continue
            session_views.append(
                SessionView(
                    session_id=session["id"],
                    state=effective_state,
                    pending_messages=pending.get(session["id"], 0),
                    **{key: session[key] for key in _FIELDS},
                )
            )
        if not session_views:
            continue
        profile = profiles.get(host["user_id"], {})
        views.append(
            HostView(
                host_id=host["id"],
                hostname=host["hostname"],
                kind=host["kind"],
                os=host["os"],
                owner=HostOwner(
                    user_id=host["user_id"],
                    email=profile.get("email") or "",
                    name=profile.get("name") or "",
                ),
                daemon_status="stale" if stale else "online",
                last_seen_at=host["last_seen_at"],
                capabilities=list(host["capabilities"] or []),
                sessions=session_views,
            )
        )
    return SessionsResponse(hosts=views)
