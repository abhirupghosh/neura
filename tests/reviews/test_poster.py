from __future__ import annotations

import pytest

pytest.importorskip("neura_review.render")

from neura.reviews import render_bridge as rb  # noqa: E402
from neura.reviews.poster import ReviewPoster, ThreadRef, posting_globally_enabled  # noqa: E402

from .helpers import GOLDEN_FINGERPRINTS  # noqa: E402
from .poster_fakes import JOB_ID, RUN_ID, FakeGitHub, FakeStore  # noqa: E402

SHA = "b" * 40


def make(env=None, sessions=None):
    store, gh = FakeStore(), FakeGitHub()
    return store, gh, ReviewPoster(store, gh, env=env or {}, sessions=sessions)


_SESSION = {
    "session_id": "11111111-1111-1111-1111-111111111111",
    "digest_title": "Refresh the connections UI",
    "kind": "session",
    "source": "url",
    "evidence": "gh_pr_create",
    "confidence": "high",
    "session_count": 1,
}


async def test_publish_posts_one_review_summary_and_neutral_check():
    store, gh, poster = make()
    result = await poster.publish_review(RUN_ID)
    # Golden review has 1 P1 (inline) and 1 P2 (summary-only under default P0+P1 inline contract).
    assert result.posted and result.inline_posted == 1
    assert gh.calls.count("create_review") == 1
    body = gh.review_comments[0]["body"]
    assert body.startswith("**neura-review** · [P")
    assert rb.finding_fingerprint_of(body) == GOLDEN_FINGERPRINTS[0]
    assert gh.issue_comments[0]["body"].startswith("<!-- neura-review:summary ")
    (check,) = gh.checks.values()
    assert check["conclusion"] == "neutral" and check["title"].startswith("neura-review")
    p1 = store.by_fp(GOLDEN_FINGERPRINTS[0])
    p2 = store.by_fp(GOLDEN_FINGERPRINTS[1])
    assert p1["github_comment_id"] and p1["github_thread_id"].startswith("PRRT_")
    assert not p2["github_comment_id"]
    assert store.run["posted_at"] and store.run["github_review_id"] == result.review_id


async def test_summary_names_the_coding_session_and_links_its_transcript():
    async def sessions(repo, pr):
        assert repo and pr
        return [_SESSION]

    _, gh, poster = make(sessions=sessions)
    result = await poster.publish_review(RUN_ID)
    body = gh.issue_comments[0]["body"]
    assert result.posted
    assert body.startswith("<!-- neura-review:summary ")
    assert "`11111111-1111-1111-1111-111111111111`" in body
    assert "https://neura.abhirupghosh.com/transcripts/11111111-1111-1111-1111-111111111111" in body
    assert "Refresh the connections UI" in body
    assert "opened the pull request" in body


async def test_summary_still_posts_when_the_session_lookup_fails():
    async def sessions(repo, pr):
        raise RuntimeError("telemetry down")

    _, gh, poster = make(sessions=sessions)
    result = await poster.publish_review(RUN_ID)
    assert result.posted
    assert "Coding sessions" not in gh.issue_comments[0]["body"]


async def test_routed_poster_names_the_session_from_the_shared_lookup():
    from neura.reviews.poster import InstallationRoutingPoster

    async def sessions(repo, pr):
        return [_SESSION]

    async def installation_for(repo):
        return 4

    store, gh = FakeStore(), FakeGitHub()

    def make_poster(inner_store, installation):
        return ReviewPoster(inner_store, gh, env={})

    router = InstallationRoutingPoster(store, installation_for, make=make_poster, sessions=sessions)
    await router.publish_review(RUN_ID)
    assert "11111111-1111-1111-1111-111111111111" in gh.issue_comments[0]["body"]


async def test_publish_is_idempotent():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    again = await poster.publish_review(RUN_ID)
    assert again.inline_posted == 0 and again.inline_skipped == 1
    assert gh.calls.count("create_review") == 1
    assert gh.calls.count("create_issue_comment") == 1 and "update_issue_comment" in gh.calls
    assert gh.calls.count("create_check_run") == 1 and "update_check_run" in gh.calls


async def test_oversized_without_review_doc_posts_one_sticky_advisory():
    store, gh, poster = make()
    store.run.update(review_doc=None, status="cancelled", status_reason="oversized")
    result = await poster.publish_review(RUN_ID)
    assert result.posted and result.reason == "oversized"
    assert not gh.reviews and not gh.review_comments and not gh.checks
    assert len(gh.issue_comments) == 1
    body = gh.issue_comments[0]["body"]
    assert "too large to review" in body
    assert rb.summary_locator_of(body) == rb.summary_locator(
        store.run["repo"], store.run["pr_number"]
    )
    again = await poster.publish_review(RUN_ID)
    assert again.summary_comment_id == result.summary_comment_id
    assert len(gh.issue_comments) == 1


@pytest.mark.parametrize("flag", ["repo", "env"])
async def test_oversized_summary_obeys_posting_flags(flag):
    store, gh, poster = make(env={"REVIEW_POSTING": "off"} if flag == "env" else None)
    store.run.update(review_doc=None, status="cancelled", status_reason="oversized")
    store.posting = flag != "repo"
    result = await poster.publish_review(RUN_ID)
    assert not result.posted and result.reason == "posting_disabled" and not gh.calls


async def test_publish_finds_existing_comments_by_marker_when_db_lost_ids():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    for f in store.findings.values():
        f["github_comment_id"] = None
    store.run["sticky_comment_id"] = None
    again = await poster.publish_review(RUN_ID)
    assert again.inline_posted == 0
    assert gh.calls.count("create_issue_comment") == 1
    assert store.by_fp(GOLDEN_FINGERPRINTS[0])["github_comment_id"]
    assert not store.by_fp(GOLDEN_FINGERPRINTS[1])["github_comment_id"]


@pytest.mark.parametrize("flag", ["repo", "env"])
async def test_posting_disabled_is_a_logged_noop(flag):
    store, gh, poster = make(env={"REVIEW_POSTING": "off"} if flag == "env" else None)
    store.posting = flag != "repo"
    result = await poster.publish_review(RUN_ID)
    assert not result.posted and result.reason == "posting_disabled"
    assert result.payload["inline"] and gh.calls == []
    assert store.run["post_error"] == {"reason": "posting_disabled"}
    assert (
        await poster.reply(
            ThreadRef("a/b", 1, None, None), "hi", job_id=JOB_ID, finding_fp=None, tool="reply"
        )
        == 0
    )
    assert await poster.set_check(RUN_ID, "in_progress", None) == 0
    assert gh.calls == []


def test_env_flag_parsing():
    assert posting_globally_enabled({})
    assert not posting_globally_enabled({"REVIEW_POSTING": "OFF"})


async def test_check_never_fails():
    store, gh, poster = make()
    cid = await poster.set_check(RUN_ID, "completed", "failure")
    assert gh.checks[cid]["conclusion"] == "neutral"
    cid2 = await poster.set_check(RUN_ID, "in_progress", None)
    assert cid2 == cid and gh.checks[cid]["conclusion"] is None


async def test_check_disabled_skips_check_run():
    store, gh, poster = make()
    store.check = False
    result = await poster.publish_review(RUN_ID)
    assert result.check_run_id is None and not gh.checks


async def test_reply_threaded_labelled_marked_and_idempotent():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    f = store.by_fp(GOLDEN_FINGERPRINTS[0])
    ref = ThreadRef(store.run["repo"], store.run["pr_number"], f["github_thread_id"], None)
    a = await poster.reply(
        ref, "Because X.", job_id=JOB_ID, finding_fp=f["fingerprint"], tool="reply"
    )
    b = await poster.reply(
        ref, "Because X.", job_id=JOB_ID, finding_fp=f["fingerprint"], tool="reply"
    )
    assert a == b and gh.calls.count("reply") == 1
    posted = next(c for c in gh.review_comments if c["id"] == a)
    assert posted["in_reply_to_id"] == f["github_comment_id"]
    assert posted["body"].startswith("**neura-review** · Because X.")
    assert rb.parse_reply_marker(posted["body"]) == {
        "finding": f["fingerprint"],
        "job": JOB_ID,
        "tool": "reply",
        "v": 1,
    }


async def test_pr_level_reply_is_issue_comment():
    store, gh, poster = make()
    ref = ThreadRef("abhirupghosh/platform", 195, None, None)
    a = await poster.reply(ref, "hello", job_id=JOB_ID, finding_fp=None, tool="reply")
    assert await poster.reply(ref, "hello", job_id=JOB_ID, finding_fp=None, tool="reply") == a
    assert gh.calls == ["create_issue_comment"]


async def test_loop_guard_stops_fourth_bot_reply():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    f = store.by_fp(GOLDEN_FINGERPRINTS[0])
    ref = ThreadRef(store.run["repo"], store.run["pr_number"], f["github_thread_id"], None)
    ids = [
        await poster.reply(ref, f"r{i}", job_id=f"job-{i}", finding_fp=None, tool="reply")
        for i in range(3)
    ]
    # root comment + 2 replies are ours: the third reply is refused.
    assert ids[2] == 0 and all(ids[:2])
    gh.human_reply(f["github_comment_id"], "still?")
    assert await poster.reply(ref, "yes", job_id="job-9", finding_fp=None, tool="reply")


async def test_resolve_posts_fixed_in_and_resolves():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    f = store.by_fp(GOLDEN_FINGERPRINTS[0])
    assert await poster.resolve_thread(f["id"], fixed_sha=SHA, job_id=JOB_ID)
    assert gh.resolved[f["github_thread_id"]] is True
    assert any(
        c["body"].startswith(f"**neura-review** · Fixed in {SHA}") for c in gh.review_comments
    )
    assert store.resolved_sha[f["id"]] == SHA
    # Retried job: no second 'Fixed in' reply.
    assert await poster.resolve_thread(f["id"], fixed_sha=SHA, job_id=JOB_ID)
    assert gh.calls.count("reply") == 1


async def test_resolve_refused_when_disputed():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    f = store.by_fp(GOLDEN_FINGERPRINTS[0])
    store.findings[f["id"]]["disputed_by_human"] = True
    assert not await poster.resolve_thread(f["id"], fixed_sha=SHA, job_id=JOB_ID)
    store.findings[f["id"]].update(disputed_by_human=False, status="disputed")
    assert not await poster.resolve_thread(f["id"], fixed_sha=SHA, job_id=JOB_ID)
    assert "resolve_thread" not in gh.calls


async def test_resolve_refused_when_human_spoke_last():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    f = store.by_fp(GOLDEN_FINGERPRINTS[0])
    gh.human_reply(f["github_comment_id"], "I disagree")
    assert not await poster.resolve_thread(f["id"], fixed_sha=SHA, job_id=JOB_ID)


async def test_resolve_rejects_bad_sha():
    _, _, poster = make()
    with pytest.raises(ValueError):
        await poster.resolve_thread("x", fixed_sha="abc", job_id=JOB_ID)


async def test_unresolve():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    f = store.by_fp(GOLDEN_FINGERPRINTS[0])
    await poster.resolve_thread(f["id"], fixed_sha=SHA, job_id=JOB_ID)
    assert await poster.unresolve_thread(f["id"], job_id="job-2", reason="regressed at new head")
    assert gh.resolved[f["github_thread_id"]] is False
    assert store.resolved_sha[f["id"]] is None


async def test_update_summary_moves_cleared_findings():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    store.by_fp(GOLDEN_FINGERPRINTS[0])["status"] = "fixed"
    cid = await poster.update_summary(RUN_ID)
    body = next(c for c in gh.issue_comments if c["id"] == cid)["body"]
    assert body.startswith("<!-- neura-review:summary ")
    assert f"`{GOLDEN_FINGERPRINTS[0]}` fixed" in body
    assert len(gh.issue_comments) == 1


def test_is_ours_requires_the_bot_account():
    from neura.reviews.poster import _is_ours

    assert _is_ours({"user": {"login": "neura[bot]"}})
    assert _is_ours({"author": {"__typename": "Bot", "login": "neura"}})
    assert not _is_ours({"author": {"__typename": "User", "login": "neura"}})
    assert not _is_ours({"user": {"login": "neura", "type": "User"}})


def test_reply_body_neutralizes_forged_markers():
    from neura.reviews import render_bridge as rb

    body = rb.reply_body(
        'ok <!-- neura-review:finding {"fingerprint":"aaaaaaaaaaaaaaaa"} -->',
        job_id="j",
        finding_fp=None,
        tool="reply",
    )
    assert body.count("<!-- neura-review") == 1
    assert rb.parse_reply_marker(body)["job"] == "j"


async def test_one_unanchorable_comment_does_not_lose_the_review():
    """Live e2e 2026-11-01: an incremental review cited lines past the end of the file and
    GitHub's 422 for that one anchor failed the whole job; the other comments now post."""
    from neura.github.client import GitHubAPIError

    store, gh, poster = make(env={"NEURA_REVIEW_INLINE_P2": "1"})
    real = gh.create_review
    bad_fp = GOLDEN_FINGERPRINTS[1]

    async def picky(repo, pr, *, commit_id, body, comments):
        if any(rb.finding_fingerprint_of(c["body"]) == bad_fp for c in comments):
            raise GitHubAPIError(422, '{"errors":["Line could not be resolved"]}')
        return await real(repo, pr, commit_id=commit_id, body=body, comments=comments)

    gh.create_review = picky
    result = await poster.publish_review(RUN_ID)
    assert result.posted and result.inline_posted == 1
    assert result.inline_unanchored == [bad_fp]
    assert store.run["post_error"] == {"reason": "inline_unanchored", "fingerprints": [bad_fp]}
    assert store.by_fp(GOLDEN_FINGERPRINTS[0])["github_comment_id"]
    assert not store.by_fp(bad_fp).get("github_comment_id")
    assert gh.issue_comments and gh.checks  # summary and check still posted


async def test_publish_stacked_posts_inline_and_summary_without_a_check():
    """A stacked child's findings on its parent PR (decision 4): no second check run."""
    store, gh, poster = make()
    result = await poster.publish_stacked(RUN_ID)
    assert result.posted and result.inline_posted == 1
    assert gh.issue_comments and result.check_run_id is None and not gh.checks


async def test_publish_stacked_respects_the_posting_flag():
    store, gh, poster = make(env={"REVIEW_POSTING": "off"})
    result = await poster.publish_stacked(RUN_ID)
    assert not result.posted and result.reason == "posting_disabled"
    assert gh.calls == []


async def test_carried_findings_are_never_posted_inline_again():
    """A narrowed review's carried-forward findings stay in the summary only (decision 3)."""
    store, gh, poster = make(env={"NEURA_REVIEW_INLINE_P2": "1"})
    fps = [f["fingerprint"] for f in store.findings.values()]
    result = await poster.publish_review(RUN_ID, skip_inline=fps[:1])
    assert result.inline_posted == 1 and result.inline_skipped == 1
    assert gh.issue_comments  # the summary still lists every finding


async def test_a_carried_finding_already_on_github_still_links_its_row():
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    fp, row = next(iter((f["fingerprint"], f) for f in store.findings.values()))
    row["github_comment_id"] = None  # the link was lost; the comment is on GitHub
    result = await poster.publish_review(RUN_ID, skip_inline=[fp])
    assert result.inline_posted == 0
    assert row["github_comment_id"]  # linked through the existing marker, not skipped first


async def test_link_landed_comments_links_rows_to_live_comments_by_marker():
    """A publish that failed after GitHub accepted the review: rows get their comment ids."""
    store, gh, poster = make()
    await poster.publish_review(RUN_ID)
    for f in store.findings.values():
        f["github_comment_id"] = None  # the link step never ran
    run = store.run
    landed = await poster.link_landed_comments(run["repo"], int(run["pr_number"]), run_id=RUN_ID)
    assert landed == [GOLDEN_FINGERPRINTS[0]]
    assert store.by_fp(GOLDEN_FINGERPRINTS[0])["github_comment_id"]
    assert not store.by_fp(GOLDEN_FINGERPRINTS[1])["github_comment_id"]
