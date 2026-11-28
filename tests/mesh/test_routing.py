from __future__ import annotations

import pytest

from neura.mesh.routing import MeshError, choose_route, plan_thread, trust_for

_CASES = [
    (0, False, True, "idle", "wake", False, "wake"),
    (6, False, True, "idle", "wake", False, "hook"),
    (0, True, True, "idle", "wake", False, "hook"),
    (0, False, False, "idle", "wake", False, "hook"),
    (0, False, True, "busy", "wake", False, "hook"),
    (0, False, True, "waiting", "wake", False, "hook"),
    (0, False, True, "idle", "next_turn", False, "hook"),
    (0, False, True, "idle", "notify_only", False, "slack"),
    (0, False, True, "unknown", "wake", False, "slack"),
    (0, False, True, "idle", "wake", True, "slack"),
]


@pytest.mark.parametrize(("recent", "dnd", "wake", "state", "reach", "stale", "expected"), _CASES)
def test_choose_route(recent, dnd, wake, state, reach, stale, expected) -> None:
    route = choose_route(
        session={"state": state, "reach": reach},
        host_stale=stale,
        wake_requested=wake,
        dnd_active=dnd,
        recent_wakes=recent,
    )
    assert route == expected


def test_agent_reply_at_depth_9_is_rejected() -> None:
    with pytest.raises(MeshError) as raised:
        plan_thread({"thread_id": "thread-1", "depth": 8}, "agent")
    assert raised.value.code == "thread_depth_exceeded"
    assert raised.value.status_code == 422


def test_human_reply_at_depth_9_is_accepted() -> None:
    assert plan_thread({"thread_id": "thread-1", "depth": 8}, "human") == ("thread-1", 9)


def test_human_sender_who_owns_the_session_is_owner() -> None:
    assert trust_for(from_type="human", from_user_id="user-a", session_user_id="user-a") == "owner"


def test_agent_sender_with_the_same_user_is_peer() -> None:
    assert trust_for(from_type="agent", from_user_id="user-a", session_user_id="user-a") == "peer"
