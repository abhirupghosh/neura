"""The sticky review comment names the coding session and links its Neura transcript."""

from __future__ import annotations

from neura.reviews.pr_session_comment import (
    append_coding_sessions,
    coding_sessions_section,
    sessions_for_pr,
    transcript_path,
)

SID = "11111111-1111-1111-1111-111111111111"
ORIGIN = "https://neura.abhirupghosh.com"


def _session(**extra):
    row = {
        "session_id": SID,
        "digest_title": "Refresh the connections UI",
        "kind": "session",
        "source": "url",
        "evidence": "gh_pr_create",
        "confidence": "high",
        "session_count": 1,
        "repo_owner": "acme",
        "repo_name": "widget",
        "pr_number": 4,
    }
    row.update(extra)
    return row


def test_section_names_the_session_and_links_its_transcript():
    body = coding_sessions_section([_session()], origin=ORIGIN)
    assert f"`{SID}`" in body
    assert f"{ORIGIN}/transcripts/{SID}" in body
    assert "Refresh the connections UI" in body
    assert "opened the pull request" in body
    assert body.startswith("<!-- neura:coding-sessions -->")


def test_agent_child_opens_its_own_transcript():
    child = _session(kind="spawned_subagent", parent_external_id="parent")
    assert transcript_path(child) == f"/transcripts/agents/{SID}"
    body = coding_sessions_section([child], origin=ORIGIN)
    assert f"{ORIGIN}/transcripts/agents/{SID}" in body


def test_harness_brief_is_not_used_as_the_link_text():
    body = coding_sessions_section(
        [_session(digest_title="<grok_role>You are a review bot")],
        origin=ORIGIN,
    )
    assert "[transcript]" in body
    assert "grok_role" not in body


def test_extra_sessions_link_to_the_review_on_neura():
    rows = [_session(session_id=f"sid-{i}", session_count=10, digest_title=None) for i in range(8)]
    body = coding_sessions_section(rows, origin=ORIGIN)
    assert "sid-0" in body and "sid-7" in body
    assert (
        "and 2 more on [Neura](https://neura.abhirupghosh.com/reviews/acme/widget/4#sessions)"
        in body
    )


def test_append_is_once_and_skips_an_empty_list():
    assert append_coding_sessions("summary\n", "") == "summary\n"
    section = coding_sessions_section([_session()], origin=ORIGIN)
    once = append_coding_sessions("summary", section)
    assert append_coding_sessions(once, section) == once


def test_nothing_linked_adds_no_section():
    assert coding_sessions_section([], origin=ORIGIN) == ""


async def test_lookup_asks_telemetry_in_lowercase_and_fails_open(monkeypatch):
    seen: dict = {}

    class _Repo:
        def __init__(self, pool):
            seen["pool"] = pool

        async def list_pr_sessions(self, prs, *, per_pr):
            seen["prs"] = prs
            seen["per_pr"] = per_pr
            return [_session()]

    async def pool():
        return "pool"

    monkeypatch.setattr("neura.db.telemetry_pool.get_telemetry_pool", pool)
    monkeypatch.setattr("neura.db.repositories.telemetry_repo.TelemetrySessionRepository", _Repo)

    rows = await sessions_for_pr("Acme/Widget", 4)
    assert rows[0]["session_id"] == SID
    assert seen == {"pool": "pool", "prs": [("acme", "widget", 4)], "per_pr": 8}

    async def down():
        raise RuntimeError("telemetry down")

    monkeypatch.setattr("neura.db.telemetry_pool.get_telemetry_pool", down)
    assert await sessions_for_pr("Acme/Widget", 4) == []
    assert await sessions_for_pr("not-a-repo", 4) == []
