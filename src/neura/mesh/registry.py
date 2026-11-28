"""Directory read. A host quiet for more than 120 seconds is stale and its sessions read unknown.

``pending_messages`` stays 0 until the message slice fills it. The repository argument is
``mesh_repo`` so the directory filter can be named ``repo``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from neura.mesh.models import HostOwner, HostView, SessionsResponse, SessionView

STALE_AFTER_SECONDS = 120
_SKIP = {"session_id", "state", "pending_messages"}
_FIELDS = [name for name in SessionView.model_fields if name not in _SKIP]


async def list_directory(mesh_repo: Any, user_repo: Any, **filters: Any) -> SessionsResponse:
    now = filters.get("now") or datetime.now(UTC)
    hosts = await mesh_repo.list_hosts(
        ticket_id=filters.get("ticket_id"),
        repo=filters.get("repo"),
        user_id=filters.get("user_id"),
        tool=filters.get("tool"),
        state=filters.get("state"),
        include_gone=bool(filters.get("include_gone") or False),
    )
    ids = [host["user_id"] for host in hosts]
    profiles = {row["id"]: row for row in await user_repo.list_profiles(ids)}
    views: list[HostView] = []
    for host in hosts:
        stale = now - host["last_seen_at"] > timedelta(seconds=STALE_AFTER_SECONDS)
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
                sessions=[
                    SessionView(
                        session_id=session["id"],
                        state="unknown" if stale else session["state"],
                        pending_messages=0,
                        **{key: session[key] for key in _FIELDS},
                    )
                    for session in host["sessions"]
                ],
            )
        )
    return SessionsResponse(hosts=views)
