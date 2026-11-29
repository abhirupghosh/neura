from __future__ import annotations

from typing import Any

from neura.mesh.models import Route, Trust


class MeshError(Exception):
    def __init__(self, code: str, status_code: int) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def plan_thread(parent: dict | None, from_type: str) -> tuple[Any, int]:
    if parent is None:
        return None, 0
    depth = int(parent["depth"]) + 1
    if from_type == "agent" and depth > 8:
        raise MeshError("thread_depth_exceeded", 422)
    return parent["thread_id"], depth


def choose_route(
    *,
    session: dict,
    host_stale: bool,
    wake_requested: bool,
    dnd_active: bool,
    recent_wakes: int,
) -> Route:
    reach, state = session["reach"], session["state"]
    if host_stale or reach == "notify_only" or state in ("unknown", "gone"):
        return "slack"
    ok = reach == "wake" and state == "idle" and wake_requested
    if ok and not dnd_active and recent_wakes < 6:
        return "wake"
    return "hook"


def trust_for(*, from_type: str, from_user_id: str, session_user_id: str | None) -> Trust:
    if from_type == "human" and from_user_id == session_user_id:
        return "owner"
    return "peer"
