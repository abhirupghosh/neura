from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("neura_review.render")

from neura.reviews.action_apply import (  # noqa: E402
    APOLOGY,
    ActionError,
    ActorContext,
    ApplyContext,
    apply_actions,
    validate_shape,
)
from neura.reviews.poster import ReviewPoster, ThreadRef  # noqa: E402

from .helpers import GOLDEN_FINGERPRINTS  # noqa: E402
from .poster_fakes import JOB_ID, RUN_ID, FakeGitHub, FakeStore  # noqa: E402

FP0, FP1 = GOLDEN_FINGERPRINTS
SHA = "c" * 40
VRUN = "44444444-4444-4444-8444-444444444444"


async def test_explicit_explain_from_pr_uses_existing_finding_thread():
    from dataclasses import replace

    store, gh, poster, ctx, calls = await setup()
    ctx = replace(ctx, current_thread=None)
    before = len(gh.issue_comments)
    result = await apply_actions(
        {
            "actions": [
                {
                    "tool": "explain",
                    "args": {
                        "fingerprint": FP0,
                        "explanation_md": "Explanation in the original thread.",
                    },
                }
            ]
        },
        ctx,
        poster,
    )
    assert not result.rejected and result.applied == 1
    assert len(gh.issue_comments) == before
    assert gh.review_comments[-1]["in_reply_to_id"] == store.by_fp(FP0)["github_comment_id"]
    assert calls["event"][0]["event"] == "explanation"


async def test_explicit_explain_overrides_a_different_incoming_thread():
    from dataclasses import replace

    store, gh, poster, ctx, _ = await setup(fp=FP1)
    ctx = replace(ctx, current_fingerprint=FP0)
    result = await apply_actions(
        {
            "actions": [
                {
                    "tool": "explain",
                    "args": {"fingerprint": FP0, "explanation_md": "Targeted explanation."},
                }
            ]
        },
        ctx,
        poster,
    )
    assert not result.rejected
    assert gh.review_comments[-1]["in_reply_to_id"] == store.by_fp(FP0)["github_comment_id"]


MAINTAINER = ActorContext(
    login="bob", association="MEMBER", is_bot=False, is_pr_author=False, inbox_id="inbox-1"
)
AUTHOR = ActorContext(
    login="amy", association="MEMBER", is_bot=False, is_pr_author=True, inbox_id="inbox-2"
)
OUTSIDER = ActorContext(login="eve", association="NONE", is_bot=False, is_pr_author=False)


async def setup(actor=MAINTAINER, source="reply_agent", fp=FP0):
    store, gh = FakeStore(), FakeGitHub()
    poster = ReviewPoster(store, gh, env={})
    await poster.publish_review(RUN_ID)
    f = store.by_fp(fp)
    calls: dict[str, list[dict[str, Any]]] = {"status": [], "event": [], "enqueue": []}

    async def set_status(**kw):
        calls["status"].append(kw)

    async def record_event(**kw):
        calls["event"].append(kw)

    async def enqueue_review(**kw):
        calls["enqueue"].append(kw)

    ctx = ApplyContext(
        repo=store.run["repo"],
        pr_number=store.run["pr_number"],
        head_sha=store.run["head_sha"],
        job_id=JOB_ID,
        source=source,
        actor=actor,
        findings=list(store.findings.values()),
        current_thread=ThreadRef(
            store.run["repo"], store.run["pr_number"], f["github_thread_id"], None
        ),
        current_fingerprint=fp,
        diff_lines={f["path"]: frozenset(range(f["start_line"], f["end_line"] + 1))},
        set_status=set_status,
        record_event=record_event,
        enqueue_review=enqueue_review,
    )
    return store, gh, poster, ctx, calls


def act(tool, **args):
    return {"tool": tool, "args": args}


@pytest.mark.parametrize(
    "action",
    [
        "x",
        {"tool": "reply"},
        act("nope", reason="x"),
        act("reply", thread="other", body_md="x"),
        act("reply", thread="current", body_md="x" * 6001),
        act("reply", thread="current", body_md="x", extra=1),
        act("dismiss", fingerprint="ZZ", reason="long enough"),
        act("dismiss", fingerprint=FP0, reason="short"),
        act("resolve_thread", fingerprint=FP0, fixed_sha="abc", verifier_run=VRUN),
        act("suggest_change", path="p", start_line=3, end_line=2, replacement="", rationale_md="r"),
        act(
            "suggest_change",
            path="p",
            start_line=1,
            end_line=1,
            replacement="```",
            rationale_md="r",
        ),
    ],
)
def test_shape_rejections(action):
    with pytest.raises(ActionError):
        validate_shape(action)


async def test_reply_and_explain_apply():
    store, gh, poster, ctx, calls = await setup()
    res = await apply_actions(
        {
            "actions": [
                act("reply", thread="current", body_md="Because."),
                act("explain", fingerprint=FP0, explanation_md="Long explanation."),
            ],
            "notes": "",
        },
        ctx,
        poster,
    )
    assert not res.rejected and res.applied == 2 and len(res.posted) == 2
    replied, explained = calls["event"]
    assert explained["event"] == "explanation"
    assert explained["finding_id"] == store.by_fp(FP0)["id"]
    # The bot's own reply on the finding thread is recorded for the Reviews panel.
    assert replied["event"] == "replied" and replied["actor"] == "neura[bot]"
    assert replied["finding_id"] == store.by_fp(FP0)["id"]
    assert replied["payload"]["body_md"] == "Because."
    assert replied["payload"]["comment_id"] == res.posted[0]
    assert replied["payload"]["source"] == "bot" and replied["payload"]["tool"] == "reply"


async def test_reply_on_the_pr_conversation_is_not_a_finding_reply():
    _, _, poster, ctx, calls = await setup()
    res = await apply_actions(
        {"actions": [act("reply", thread="pr", body_md="Overall fine.")]}, ctx, poster
    )
    assert res.applied == 1 and res.posted
    assert calls["event"] == []


async def test_bot_reply_recording_failure_does_not_fail_the_turn():
    _, _, poster, ctx, _ = await setup()

    async def broken(**kw):
        raise RuntimeError("db down")

    ctx.record_event = broken
    res = await apply_actions(
        {"actions": [act("reply", thread="current", body_md="Because.")]}, ctx, poster
    )
    assert not res.rejected and res.applied == 1 and res.posted


async def test_rejected_turn_records_the_apology_once():
    store, _, poster, ctx, calls = await setup()
    await apply_actions(
        {"actions": [act("resolve_thread", fingerprint=FP0, fixed_sha=SHA, verifier_run=VRUN)]},
        ctx,
        poster,
    )
    assert [(e["event"], e["payload"]["tool"]) for e in calls["event"]] == [("replied", "apology")]
    assert calls["event"][0]["payload"]["body_md"] == APOLOGY


async def test_reply_agent_may_not_resolve_and_whole_turn_rejected_with_apology():
    store, gh, poster, ctx, _ = await setup()
    res = await apply_actions(
        {
            "actions": [
                act("reply", thread="current", body_md="ok"),
                act("resolve_thread", fingerprint=FP0, fixed_sha=SHA, verifier_run=VRUN),
            ]
        },
        ctx,
        poster,
    )
    assert res.rejected and res.applied == 0
    bodies = [c["body"] for c in gh.review_comments]
    assert sum(APOLOGY in b for b in bodies) == 1 and not any("ok\n" in b for b in bodies)


async def test_too_many_actions_rejected():
    _, _, poster, ctx, _ = await setup()
    res = await apply_actions({"actions": [act("noop", reason="x")] * 7}, ctx, poster)
    assert res.rejected


async def test_verifier_resolves_unless_disputed():
    store, gh, poster, ctx, _ = await setup(actor=None, source="verifier")
    res = await apply_actions(
        {"actions": [act("resolve_thread", fingerprint=FP0, fixed_sha=SHA, verifier_run=VRUN)]},
        ctx,
        poster,
    )
    assert res.applied == 1 and gh.resolved[store.by_fp(FP0)["github_thread_id"]]

    store, gh, poster, ctx, _ = await setup(actor=None, source="verifier", fp=FP1)
    ctx.findings = [{**f, "disputed_by_human": f["fingerprint"] == FP1} for f in ctx.findings]
    res = await apply_actions(
        {"actions": [act("resolve_thread", fingerprint=FP1, fixed_sha=SHA, verifier_run=VRUN)]},
        ctx,
        poster,
    )
    assert res.rejected and "resolve_thread" not in gh.calls
    # The verifier never gets an apology reply.
    assert not any(APOLOGY in c["body"] for c in gh.review_comments)


async def test_verifier_cannot_reply():
    _, _, poster, ctx, _ = await setup(actor=None, source="verifier")
    res = await apply_actions({"actions": [act("reply", thread="pr", body_md="x")]}, ctx, poster)
    assert res.rejected


async def test_dismiss_needs_the_humans_command():
    _, _, poster, ctx, calls = await setup()
    res = await apply_actions(
        {"actions": [act("dismiss", fingerprint=FP0, reason="not reachable here")]}, ctx, poster
    )
    assert res.rejected and not calls["status"]


async def test_dismiss_blocking_by_maintainer_ok_by_author_refused():
    store, _, poster, ctx, calls = await setup(
        actor=ActorContext(**{**MAINTAINER.__dict__, "command_verb": "dismiss"})
    )
    assert store.by_fp(FP0)["severity"] in {"P0", "P1"}
    res = await apply_actions(
        {"actions": [act("dismiss", fingerprint=FP0, reason="not reachable here")]}, ctx, poster
    )
    assert res.applied == 1 and calls["status"][0]["status"] == "dismissed"
    assert calls["status"][0]["inbox_id"] == "inbox-1"

    _, _, poster, ctx, calls = await setup(
        actor=ActorContext(**{**AUTHOR.__dict__, "command_verb": "dismiss"})
    )
    res = await apply_actions(
        {"actions": [act("dismiss", fingerprint=FP0, reason="not reachable here")]}, ctx, poster
    )
    assert res.rejected and not calls["status"]


async def test_wrong_by_author_is_a_dispute():
    _, _, poster, ctx, calls = await setup(
        actor=ActorContext(**{**AUTHOR.__dict__, "command_verb": "wrong"})
    )
    res = await apply_actions(
        {"actions": [act("wrong", fingerprint=FP0, reason="guarded upstream")]}, ctx, poster
    )
    assert res.applied == 1 and calls["status"][0]["status"] == "disputed"


async def test_command_for_other_finding_refused():
    _, _, poster, ctx, _ = await setup(
        actor=ActorContext(
            **{**MAINTAINER.__dict__, "command_verb": "defer", "command_fingerprint": FP1}
        )
    )
    res = await apply_actions(
        {"actions": [act("defer", fingerprint=FP0, reason="next sprint plz")]}, ctx, poster
    )
    assert res.rejected


async def test_unresolve_and_rereview_need_trusted_human():
    _, _, poster, ctx, calls = await setup(actor=OUTSIDER)
    for a in (
        act("unresolve", fingerprint=FP0, reason="still broken here"),
        act("request_rereview", reason="please"),
    ):
        assert (await apply_actions({"actions": [a]}, ctx, poster)).rejected
    _, _, poster, ctx, calls = await setup()
    res = await apply_actions(
        {"actions": [act("request_rereview", reason="big change")]}, ctx, poster
    )
    assert res.applied == 1 and calls["enqueue"][0]["mode"] == "full"


async def test_suggestion_inside_diff_posts_suggestion_block_in_thread():
    store, gh, poster, ctx, calls = await setup()
    f = store.by_fp(FP0)
    res = await apply_actions(
        {
            "actions": [
                act(
                    "suggest_change",
                    path=f["path"],
                    start_line=f["start_line"],
                    end_line=f["end_line"],
                    replacement="fixed()",
                    rationale_md="Use this.",
                )
            ]
        },
        ctx,
        poster,
    )
    assert res.applied == 1
    posted = next(c for c in gh.review_comments if c["id"] == res.posted[0])
    assert "```suggestion\nfixed()\n```" in posted["body"]
    assert posted["in_reply_to_id"] == f["github_comment_id"]
    (event,) = calls["event"]
    assert event["event"] == "replied" and event["payload"]["tool"] == "suggest_change"
    assert "```suggestion\nfixed()\n```" in event["payload"]["body_md"]


async def test_suggestion_outside_diff_refused():
    store, _, poster, ctx, _ = await setup()
    f = store.by_fp(FP0)
    res = await apply_actions(
        {
            "actions": [
                act(
                    "suggest_change",
                    path=f["path"],
                    start_line=f["end_line"] + 50,
                    end_line=f["end_line"] + 51,
                    replacement="x",
                    rationale_md="r",
                )
            ]
        },
        ctx,
        poster,
    )
    assert res.rejected


async def test_bot_actor_cannot_act():
    _, _, poster, ctx, _ = await setup(
        actor=ActorContext(
            login="greptile-apps[bot]", association="NONE", is_bot=True, is_pr_author=False
        )
    )
    res = await apply_actions({"actions": [act("reply", thread="pr", body_md="x")]}, ctx, poster)
    assert res.rejected


async def test_command_without_fingerprint_only_targets_current_finding():
    _, _, poster, ctx, calls = await setup(
        actor=ActorContext(**{**MAINTAINER.__dict__, "command_verb": "dismiss"})
    )
    res = await apply_actions(
        {"actions": [act("dismiss", fingerprint=FP1, reason="not reachable here")]}, ctx, poster
    )
    assert res.rejected and not calls["status"]


async def test_withdraw_only_the_finding_under_discussion():
    _, _, poster, ctx, calls = await setup(actor=OUTSIDER)
    res = await apply_actions(
        {"actions": [act("withdraw", fingerprint=FP1, reason="a comment said so")]}, ctx, poster
    )
    assert res.rejected and not calls["status"]
    res = await apply_actions(
        {"actions": [act("withdraw", fingerprint=FP0, reason="guarded upstream, agreed")]},
        ctx,
        poster,
    )
    assert res.applied == 1 and calls["status"][0]["status"] == "withdrawn"


async def test_fallback_note_posts_once_per_thread_across_jobs_and_retries():
    """Live e2e 2026-11-01: each failed turn posted the fallback again in the same thread."""
    import dataclasses

    store, gh, poster, ctx, _ = await setup()
    bad = {"actions": None, "notes": "no_output"}
    for job in ("job-a", "job-a", "job-b", "job-c"):  # a retry, then two later failed turns
        res = await apply_actions(bad, dataclasses.replace(ctx, job_id=job), poster)
        assert res.rejected
    notes = [c for c in gh.review_comments if APOLOGY in c["body"]]
    assert len(notes) == 1
    assert "maintainer has been notified" not in APOLOGY
