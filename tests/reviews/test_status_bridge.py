"""Status bridge: inbox rows and polled threads onto the D12 status machine."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("neura_review")

from neura_review.feedback.events import VERIFIER, ActorKind, FixVerified  # noqa: E402

from neura.reviews.status_bridge import (  # noqa: E402
    ThreadState,
    actor_for,
    bridge,
    consume_inbox_event,
    db_source,
    event_from_inbox,
    event_from_thread,
    human_dispute_active,
    match_thread,
    state_from_row,
)

HEAD = "b" * 40


def row(**kw: Any) -> dict[str, Any]:
    base = {
        "id": "11111111-1111-1111-1111-111111111111",
        "fingerprint": "0123456789abcdef",
        "status": "open",
        "blocking": True,
        "disputed_by_human": False,
        "github_thread_id": "PRRT_1",
        "github_comment_id": 501,
    }
    base.update(kw)
    return base


def inbox(kind: str = "thread_reply", body: str | None = "ok", **kw: Any) -> dict[str, Any]:
    base = {
        "id": "22222222-2222-2222-2222-222222222222",
        "kind": kind,
        "actor_login": "alice",
        "actor_association": "MEMBER",
        "actor_is_bot": False,
        "actor_is_pr_author": True,
        "body": body,
    }
    base.update(kw)
    return base


class FakeStore:
    def __init__(self) -> None:
        self.changes: list[Any] = []

    async def apply_change(
        self, change: Any, *, run_id: str | None = None, tenant_id: str = "default"
    ) -> bool:
        self.changes.append(change)
        return True


def test_actor_kinds_and_write_access() -> None:
    assert actor_for("neura[bot]", is_bot=True).kind is ActorKind.BOT
    assert actor_for("greptile-apps[bot]", is_bot=True).kind is ActorKind.BOT
    assert actor_for("devin-ai-integration[bot]", is_bot=True).kind is ActorKind.AGENT
    a = actor_for("Bob", association="collaborator")
    assert a.kind is ActorKind.HUMAN and a.has_write_access and a.login == "bob"
    assert not actor_for("eve", association="CONTRIBUTOR").has_write_access


def test_author_dispute_moves_to_disputed_and_sets_the_sticky_flag() -> None:
    ev = event_from_inbox(inbox(body="This is intentional, it is guarded upstream."))
    change = bridge(row(), ev)  # type: ignore[arg-type]
    assert change.to_status == "disputed" and change.source == "reply"
    assert change.disputed_by_human and change.event_kind == "disputed"
    assert "defend_or_withdraw" in change.follow_ups


def test_fix_claim_does_not_clear() -> None:
    change = bridge(row(), event_from_inbox(inbox(body="Fixed in 8ddd4e6")))  # type: ignore[arg-type]
    assert change.to_status == "open" and change.event_kind == "replied"
    assert change.payload["stance"] == "fixed" and "recheck" in change.follow_ups


def test_question_is_recorded_without_status_change() -> None:
    change = bridge(
        row(), event_from_inbox(inbox(body="why is this a problem if X is never null?"))
    )  # type: ignore[arg-type]
    assert (
        not change.changed
        and change.payload["stance"] == "question"
        and not change.disputed_by_human
    )


def test_own_and_bot_comments() -> None:
    assert event_from_inbox(inbox(actor_login="neura[bot]", actor_is_bot=True)) is None
    assert event_from_inbox(inbox(body='hi <!-- neura-review:reply {"v":1} -->')) is None
    ev = event_from_inbox(
        inbox(actor_login="greptile-apps[bot]", actor_is_bot=True, body="this is wrong")
    )
    assert ev is not None and ev.stance is None  # type: ignore[union-attr]
    change = bridge(row(), ev)
    assert not change.changed and not change.disputed_by_human


def test_human_resolve_without_fix_is_resolved_unchanged_and_unresolve_reopens() -> None:
    change = bridge(row(), event_from_inbox(inbox("thread_resolved", None)))  # type: ignore[arg-type]
    assert change.to_status == "resolved_unchanged" and change.source == "resolved"
    back = bridge(
        row(status="resolved_unchanged"), event_from_inbox(inbox("thread_unresolved", None))
    )  # type: ignore[arg-type]
    assert back.to_status == "open" and back.event_kind == "unresolved"


def test_verified_fix_maps_to_verifier_recheck() -> None:
    change = bridge(row(), FixVerified(VERIFIER, HEAD, True, True))
    assert (
        change.to_status == "fixed"
        and change.source == "verifier_recheck"
        and change.event_kind == "fixed"
    )
    assert change.payload["head_sha"] == HEAD
    still = bridge(row(), FixVerified(VERIFIER, HEAD, False, False))
    assert not still.changed and still.event_kind == "reseen"
    sib = bridge(row(), FixVerified(VERIFIER, HEAD, True, False))
    assert sib.event_kind == "sibling_recheck"


def test_non_verifier_cannot_fix() -> None:
    change = bridge(row(), FixVerified(actor_for("mallory", association="OWNER"), HEAD, True, True))
    assert not change.accepted and not change.changed


def test_db_source_never_writes_an_unknown_value() -> None:
    from neura_review.feedback.status import StatusSource

    for s in StatusSource:
        assert db_source(s) in {
            "review_run",
            "verifier_recheck",
            "defend_withdraw",
            "maintainer_dismiss",
            "outdated",
            "resolved",
            "reply",
            "companion_ui",
        }
    assert db_source(None) is None


def test_state_from_row() -> None:
    st = state_from_row(row(status="resolved_unchanged", status_source="review_run"))
    assert st.thread_resolved and st.status_source is None and st.blocks_merge


def test_dispute_detection() -> None:
    assert human_dispute_active(row(disputed_by_human=True))
    assert human_dispute_active(row(status="disputed"))
    replies = [
        inbox(body="This is intentional."),
        inbox(actor_login="neura[bot]", body="I see"),
    ]
    assert human_dispute_active(row(), replies)  # the bot's reply after does not mask it
    assert not human_dispute_active(
        row(), [inbox(body="This is intentional."), inbox(body="ah you are right")]
    )
    assert not human_dispute_active(
        row(),
        [inbox(actor_login="greptile-apps[bot]", actor_is_bot=True, body="this is intentional")],
    )


def test_thread_matching_and_poll_events() -> None:
    t1 = ThreadState.from_graphql(
        {
            "id": "PRRT_1",
            "isResolved": True,
            "resolvedBy": {"login": "carol"},
            "comments": {"nodes": [{"databaseId": 501}]},
        }
    )
    t2 = ThreadState("PRRT_2", False, None, (777,))
    assert match_thread(row(), [t2, t1]) is t1
    assert match_thread(row(github_thread_id=None, github_comment_id=777), [t1, t2]) is t2
    assert match_thread(row(github_thread_id=None, github_comment_id=None), [t1, t2]) is None
    ev = event_from_thread(row(), t1)
    assert ev is not None and type(ev).__name__ == "ThreadResolved" and ev.actor.login == "carol"
    own = ThreadState("PRRT_1", True, "neura[bot]", (501,))
    assert event_from_thread(row(), own) is None
    assert event_from_thread(row(status="resolved_unchanged"), t2) is not None
    assert event_from_thread(row(status="fixed"), t1) is None


async def test_consume_inbox_event_writes_once() -> None:
    store = FakeStore()
    change = await consume_inbox_event(inbox(body="not a bug, intentional"), row(), store)
    assert change is not None and change.payload["inbox_id"] == inbox()["id"]
    assert store.changes == [change]
    assert await consume_inbox_event(inbox(), None, store) is None
    assert await consume_inbox_event(inbox("push"), row(), store) is None


async def test_consumer_does_not_report_a_conflicting_unwritten_transition() -> None:
    class ConflictStore:
        async def apply_change(self, change, **kwargs):
            return False

    with pytest.raises(RuntimeError, match="could be persisted"):
        await consume_inbox_event(
            inbox(body="This is intentional, it is guarded upstream."), row(), ConflictStore()
        )
