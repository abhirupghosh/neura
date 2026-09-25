"""Route tests for the project-033 insights endpoints under ``/api/productivity``.

Same harness as ``tests/test_api_productivity.py``: auth / rate limit overridden, the user
stamped by a middleware, fake repositories on ``app.state.ctx``. The panel math is unit
tested in ``tests/test_telemetry_insights.py``; here we check scoping (examples and text
never leak to non-admins), suppression, compare modes, pagination and the timeseries
catalogue additions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.server.api_auth import api_auth_dependency, read_rate_limit_dependency
from neura.server.api_productivity import insight_hourly_events, productivity_router
from neura.server.api_productivity_insights import insights_router

ME = "user-me"
OTHER = "user-other"
T0 = datetime(2026, 9, 20, 10, tzinfo=UTC)
WINDOW = {"from": "2026-09-01T00:00:00Z", "to": "2026-09-25T00:00:00Z"}


@dataclass
class _U:
    id: str = ME
    role: str = "viewer"
    is_active: bool = True
    email: str = "me@x.ai"


ADMIN = _U(role="admin")


def _sid(user: str, i: int) -> str:
    return f"{'a' if user == ME else 'b'}{i:07d}-0000-0000-0000-000000000000"


def _population(user: str, k: int, *, verify_every: int = 2) -> tuple[list, list]:
    """``k`` sessions; every ``verify_every``-th says how to verify and ends satisfied."""
    prompts, sessions = [], []
    for i in range(k):
        verify = i % verify_every == 0
        sid = _sid(user, i)
        prompts.append(
            {
                "user_id": user,
                "session_id": sid,
                "task_type": "bugfix" if i % 3 else "feature",
                "n": 2,
                "spec_sum": 1.6 if verify else 0.4,
                "c_says_how_to_verify": 2 if verify else 0,
                "c_names_components": 1,
            }
        )
        sessions.append(
            {
                "user_id": user,
                "session_id": sid,
                "tool": "claude",
                "repo_label": "neura",
                "first_active_at": T0 - timedelta(hours=i + 1),
                "last_active_at": T0 - timedelta(hours=i),
                "human_prompts": 2,
                "outcome": "satisfied" if verify or i % 5 == 1 else "partial",
                "outcome_confidence": 0.9,
                "modes": ["search_loop"] if not verify else [],
            }
        )
    return prompts, sessions


class FakeRepo:
    def __init__(self, me: int = 12, other: int = 12) -> None:
        self.calls: list[tuple[str, Any]] = []
        p1, s1 = _population(ME, me)
        p2, s2 = _population(OTHER, other, verify_every=3)
        self.prompt_rows = p1 + p2
        self.session_rows = s1 + s2
        self.example_rows = [
            {
                "session_id": _sid(ME, i),
                "prompt_index": i,
                "user_id": ME,
                "occurred_at": T0,
                "tool": "claude",
                "repo_label": "neura",
                "spec_score": i / 10,
                "spec_criteria_probs": '{"says_how_to_verify": 0.2, "gives_context": 0.9}',
                "task_type": "bugfix",
                "preview": f"fix the thing {i}",
                "outcome": "satisfied",
                "matches": {"path_refs": ["thing"], "vague": ["fix"]},
            }
            for i in range(5)
        ]
        self.example_kwargs: dict[str, Any] = {}

    def _scoped(self, rows, user_ids):
        return [r for r in rows if user_ids is None or r["user_id"] in user_ids]

    async def list_people(self, user_ids):
        return [{"user_id": u} for u in (ME, OTHER) if user_ids is None or u in user_ids]

    async def github_overrides(self, user_ids):
        return {}

    async def insight_prompt_rows(self, user_ids, start, end):
        self.calls.append(("insight_prompt_rows", user_ids))
        return self._scoped(self.prompt_rows, user_ids)

    async def insight_sessions(self, user_ids, start, end):
        self.calls.append(("insight_sessions", user_ids))
        return self._scoped(self.session_rows, user_ids)

    async def insight_prompt_examples(self, user_ids, start, end, **kw):
        self.calls.append(("insight_prompt_examples", user_ids))
        self.example_kwargs = kw
        rows = self._scoped(self.example_rows, user_ids)
        if kw["cursor"]:
            rows = [r for r in rows if r["spec_score"] > kw["cursor"][0]]
        return rows[: kw["limit"]]

    async def first_prompt_previews(self, session_ids):
        return {s: f"first prompt of {s[:8]}" for s in session_ids}

    # Full-text reads: every session has one human prompt at T0 ("fix the thing ...") and,
    # for review sessions, prompts an hour either side of the comment.
    event_pairs: list[tuple[str, datetime]] | None = None

    def _full(self, sid: str) -> str:
        i = int(sid[1:8])
        tail = "x" * 25_000 if i == 4 else " and run pytest to verify."
        return f"fix the thing {i}{tail}"

    async def prompt_event_rows(self, pairs, window_sec=2.0):
        self.event_pairs = list(pairs)
        self.calls.append(("prompt_event_rows", sorted({s for s, _ in pairs})))
        return [
            {
                "session_id": sid,
                "occurred_at": ts,
                "payload": {"userType": "external", "message": {"content": self._full(sid)}},
            }
            for sid, ts in pairs
        ]

    session_prompt_scopes: list[Any] = []

    async def session_owners(self, session_ids):
        return {s: (ME if s.startswith("a") else OTHER) for s in session_ids}

    async def session_prompts(self, session_ids, before, *, user_ids=None):
        self.session_prompt_scopes = [*self.session_prompt_scopes, user_ids]
        owners = await self.session_owners(session_ids)
        rows = []
        for sid in dict.fromkeys(session_ids):
            if user_ids is not None and owners[sid] not in user_ids:
                continue
            i = int(sid[1:8])
            comment_at = T0 - timedelta(days=i)
            for k, at in enumerate(
                (comment_at - timedelta(hours=1), comment_at + timedelta(hours=1))
            ):
                if before is None or at <= before:
                    rows.append({"session_id": sid, "prompt_index": k + 1, "occurred_at": at,
                                 "tool": "claude", "preview": f"p{k + 1}"})  # fmt: skip
        return sorted(rows, key=lambda r: r["occurred_at"])

    async def hourly(self, user_ids, start, end):
        return []

    async def insight_hourly(self, user_ids, start, end):
        self.calls.append(("insight_hourly", user_ids))
        return [
            {"kind": "prompts", "user_id": ME, "hour": T0, "jev_prompts": 8, "spec_sum": 4.0,
             "verify_prompts": 2},
            {"kind": "sessions", "user_id": ME, "hour": T0, "rated_sessions": 6,
             "satisfied_sessions": 3, "confirmed_modes": 3},
        ]  # fmt: skip


def _comment(
    i: int,
    author: str,
    *,
    p: float | None,
    missing: str = "requirement",
    body: str = "This swallows the exception.",
    pr: int | None = None,
) -> dict:
    return {
        "comment_id": f"c{author[:1]}{i:03d}",
        "body": body,
        "path": "src/neura/server/api.py",
        "url": "",
        "ts": T0 - timedelta(days=i),
        "reviewer_login": "reviewer",
        "class": "defect",
        "rule_id": "defect.keyword",
        "reviewer_kind": "human",
        "addressed": True,
        "repo_full_name": "org/neura",
        "pr_number": pr if pr is not None else 100 + i,
        "pr_title": f"PR {i}",
        "pr_url": f"https://github.com/org/neura/pull/{pr if pr is not None else 100 + i}",
        "pr_author": author,
        "evaluated": p is not None,
        "preventable_p": p,
        "missing": missing if p is not None else None,
        "originating_session_ids": [_sid(ME, i)] if p is not None else [],
    }


class FakeGh:
    def __init__(self) -> None:
        self.comments = [_comment(i, "me-gh", p=0.8 if i % 2 else 0.1) for i in range(8)]
        self.comments += [_comment(8, "me-gh", p=None)]
        self.comments += [_comment(i, "other-gh", p=0.9) for i in range(6)]
        self.review_calls: list[list[str]] = []

    async def linked_github_logins(self, user_ids):
        return {ME: "me-gh", OTHER: "other-gh"}

    async def users(self, user_ids):
        return []

    async def review_comments(self, logins, start, end):
        self.review_calls.append(sorted(logins))
        wanted = {login.lower() for login in logins}
        return [dict(c) for c in self.comments if c["pr_author"] in wanted]

    async def eligible_comment_counts(self, logins, start, end):
        return [
            {"repo_full_name": "org/neura", "pr_number": 1, "pr_author": "me-gh",
             "created_at": T0, "eligible_comments": 3},
            {"repo_full_name": "org/neura", "pr_number": 2, "pr_author": "me-gh",
             "created_at": T0, "eligible_comments": 0},
        ]  # fmt: skip


def _client(repo: FakeRepo | None = None, *, user: _U | None = None, gh: Any = None):
    app = FastAPI()
    app.include_router(productivity_router)
    app.include_router(insights_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[read_rate_limit_dependency] = lambda: None
    stamped = user if user is not None else _U()

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = stamped
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        productivity_repo=repo if repo is not None else FakeRepo(),
        productivity_github_repo=gh,
        queue_manager=None,
    )
    return TestClient(app)


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _get(client: TestClient, path: str, **params):
    return client.get(f"/api/productivity{path}", params={**WINDOW, **params})


# ---------------------------------------------------------------- scoping


class TestScope:
    @pytest.mark.parametrize(
        ("path", "params"),
        [
            ("/insights", {"panel": "clarity"}),
            ("/insights/examples", {"panel": "clarity"}),
            ("/insights/examples", {"panel": "review", "lens": "causes"}),
            ("/themes", {}),
        ],
    )
    def test_non_admin_cannot_read_others(self, path, params):
        client = _client(gh=FakeGh())
        assert _get(client, path, user_ids=OTHER, **params).status_code == 403
        assert _get(client, path, user_ids="all", **params).status_code == 403

    def test_default_scope_is_self(self):
        repo = FakeRepo()
        body = _get(_client(repo), "/insights", panel="clarity").json()
        assert ("insight_prompt_rows", [ME]) in repo.calls
        assert body["n"] == 24  # 12 sessions x 2 prompts, mine only

    def test_non_admin_examples_only_show_own_text(self):
        repo = FakeRepo()
        body = _get(_client(repo), "/insights/examples", panel="clarity").json()
        assert ("insight_prompt_examples", [ME]) in repo.calls
        assert body["items"] and all(i["text"].startswith("fix the thing") for i in body["items"])

    def test_admin_can_read_other_examples(self):
        repo = FakeRepo()
        res = _get(_client(repo, user=ADMIN), "/insights/examples", panel="clarity",
                   user_ids=OTHER)  # fmt: skip
        assert res.status_code == 200
        assert ("insight_prompt_examples", [OTHER]) in repo.calls

    def test_by_clarity_team_keeps_the_bottom_third_as_compare_value(self):
        client = _client(FakeRepo(me=30, other=30))
        plain = _get(client, "/insights", panel="sessions", lens="by_clarity").json()
        team = _get(client, "/insights", panel="sessions", lens="by_clarity",
                    compare="team").json()  # fmt: skip
        assert [r["compare_value"] for r in team["rows"]] == [
            r["compare_value"] for r in plain["rows"]
        ]
        assert any(r["compare_value"] is not None for r in team["rows"])
        assert any(r["team_median"] is not None for r in team["rows"])

    def test_team_compare_allowed_for_non_admin_but_returns_numbers_only(self):
        repo = FakeRepo()
        res = _get(_client(repo), "/insights", panel="clarity", compare="team")
        assert res.status_code == 200
        body = res.json()
        assert ("insight_prompt_rows", None) in repo.calls  # org-wide load
        assert body["n"] == 24  # headline still mine only
        assert isinstance(body["headline"]["team_median"], float)
        assert OTHER not in res.text and "other-gh" not in res.text

    def test_review_comments_scoped_to_own_prs(self):
        gh = FakeGh()
        body = _get(_client(gh=gh), "/insights/examples", panel="review", lens="causes").json()
        assert gh.review_calls == [["me-gh"]]
        assert {i["pr"]["url"].split("/")[-1] for i in body["items"]} <= {
            str(100 + i) for i in range(9)
        }


# ---------------------------------------------------------------- /insights


class TestInsights:
    def test_clarity_coverage_shape_and_takeaway(self):
        body = _get(_client(), "/insights", panel="clarity").json()
        assert body["panel"] == "clarity" and body["lens"] == "coverage"
        assert body["estimated"] is True and body["enough_data"] is True
        assert body["headline"]["unit"] == "score" and body["headline"]["value"] == 50.0
        rows = {r["key"]: r for r in body["rows"]}
        assert rows["says_how_to_verify"]["value"] == 50.0
        assert rows["names_components"]["value"] == 50.0
        assert rows["says_how_to_verify"]["lift"] is not None
        assert body["takeaway"].startswith("Your prompts ")
        assert all(r["estimated"] for r in body["rows"])

    def test_unknown_lens_is_400(self):
        res = _get(_client(), "/insights", panel="clarity", lens="outcomes")
        assert res.status_code == 400

    def test_suppressed_below_five(self):
        body = _get(_client(FakeRepo(me=2)), "/insights", panel="clarity").json()
        assert body["n"] == 4 and body["enough_data"] is False
        assert body["headline"]["value"] is None and body["takeaway"] is None
        assert all(r["value"] is None and r["lift"] is None for r in body["rows"])

    def test_thirds_compare(self):
        body = _get(_client(), "/insights", panel="clarity", compare="thirds").json()
        rows = {r["key"]: r for r in body["rows"]}
        # top third (4 sessions -> 8 prompts) all verify, bottom third none
        assert rows["says_how_to_verify"]["value"] == 100.0
        assert rows["says_how_to_verify"]["compare_value"] == 0.0

    def test_team_row_medians(self):
        body = _get(_client(), "/insights", panel="sessions", lens="outcomes",
                    compare="team").json()  # fmt: skip
        sat = next(r for r in body["rows"] if r["key"] == "satisfied")
        assert sat["team_median"] is not None and sat["compare_value"] == sat["team_median"]

    def test_sessions_failure_modes_is_confirmed(self):
        body = _get(_client(), "/insights", panel="sessions", lens="failure_modes").json()
        assert body["estimated"] is False
        assert body["rows"][0]["key"] == "search_loop" and body["rows"][0]["value"] == 6.0

    def test_review_causes(self):
        body = _get(_client(gh=FakeGh()), "/insights", panel="review", lens="causes").json()
        rows = {r["key"]: r for r in body["rows"]}
        assert body["n"] == 9
        assert rows["spec_gap"]["n"] == 4 and rows["implementation_slip"]["n"] == 4
        assert rows["not_linked"]["n"] == 1
        assert body["headline"]["value"] == 50.0

    def test_review_unattributed_breakdown(self):
        gh = FakeGh()
        gh.comments += [
            _comment(20 + i, "me-gh", p=None) | {"unattributed_reason": "written_by_hand"}
            for i in range(5)
        ]
        body = _get(_client(gh=gh), "/insights", panel="review", lens="unattributed").json()
        rows = {r["key"]: r for r in body["rows"]}
        assert body["n"] == 14
        assert rows["written_by_hand"]["n"] == 5 and rows["pending"]["n"] == 1
        assert body["headline"]["value"] == pytest.approx(57.1)  # 8 of 14 linked
        assert body["estimated"] is False
        ex = _get(_client(gh=gh), "/insights/examples", panel="review", lens="unattributed",
                  key="written_by_hand").json()  # fmt: skip
        assert len(ex["items"]) == 5 and ex["items"][0]["unattributed"] == "written_by_hand"
        thirds = _get(_client(gh=gh), "/insights", panel="review", lens="unattributed",
                      compare="thirds")  # fmt: skip
        assert thirds.status_code == 200

    def test_review_without_github_repo_is_empty(self):
        body = _get(_client(), "/insights", panel="review", lens="causes").json()
        assert body["n"] == 0 and body["enough_data"] is False

    def test_review_themes_lens(self):
        body = _get(_client(gh=FakeGh()), "/insights", panel="review", lens="themes").json()
        assert body["rows"] and body["rows"][0]["label"].startswith("Error handling in")
        assert body["estimated"] is False


# ---------------------------------------------------------------- examples


class TestExamples:
    def test_clarity_pagination_and_key(self):
        repo = FakeRepo()
        client = _client(repo)
        first = _get(client, "/insights/examples", panel="clarity", lens="coverage",
                     key="says_how_to_verify", limit=2).json()  # fmt: skip
        assert repo.example_kwargs["missing_criterion"] == "says_how_to_verify"
        assert [i["prompt_index"] for i in first["items"]] == [0, 1]
        item = first["items"][0]
        assert item["criteria"]["says_how_to_verify"] == 0.2
        assert item["criteria"]["names_components"] is None
        # One highlight format: offsets into `text`; features without a criterion are dropped.
        assert item["highlights"] == [{"start": 8, "end": 13, "criterion": "names_components"}]
        assert "matches" not in item
        second = _get(
            client,
            "/insights/examples",
            panel="clarity",
            lens="coverage",
            key="says_how_to_verify",
            limit=2,
            cursor=first["next_cursor"],
        ).json()
        assert [i["prompt_index"] for i in second["items"]] == [2, 3]

    def test_clarity_bad_key_and_limit(self):
        client = _client()
        assert _get(client, "/insights/examples", panel="clarity", key="nope").status_code == 400
        assert _get(client, "/insights/examples", panel="clarity", limit=51).status_code == 422
        assert _get(client, "/insights/examples", panel="clarity", cursor="!!").status_code == 400

    def test_session_examples_filter_and_offset_cursor(self):
        client = _client()
        first = _get(client, "/insights/examples", panel="sessions", lens="failure_modes",
                     key="search_loop", limit=4).json()  # fmt: skip
        assert len(first["items"]) == 4 and first["next_cursor"]
        assert all(i["failure_modes"] == ["search_loop"] for i in first["items"])
        assert first["items"][0]["first_prompt_preview"].startswith("first prompt of")
        second = _get(client, "/insights/examples", panel="sessions", lens="failure_modes",
                      key="search_loop", limit=4, cursor=first["next_cursor"]).json()  # fmt: skip
        assert len(second["items"]) == 2 and second["next_cursor"] is None
        ids = {i["session_id"] for i in first["items"] + second["items"]}
        assert len(ids) == 6

    def test_session_by_clarity_orders_clearest_first(self):
        body = _get(_client(), "/insights/examples", panel="sessions", lens="by_clarity").json()
        clarities = [i["clarity"] for i in body["items"]]
        assert clarities[0] == 80.0 and clarities[-1] == 20.0

    def test_review_examples_by_cause(self):
        body = _get(_client(gh=FakeGh()), "/insights/examples", panel="review", lens="causes",
                    key="spec_gap").json()  # fmt: skip
        assert len(body["items"]) == 4
        item = body["items"][0]
        assert item["cause"] == "spec_gap" and item["class"] == "defect"
        assert item["pr"]["repo"] == "org/neura"
        # The prompt closest *before* the comment (index 1), not the later one, in full.
        assert item["originating_prompt_preview"] == "p1"
        assert item["originating_prompt"].endswith("and run pytest to verify.")
        assert item["originating_prompt_truncated"] is False
        assert item["originating_prompt_at"] is not None

    def test_review_full_text_capped_at_4k(self):
        repo = FakeRepo()
        body = _get(_client(repo, gh=FakeGh()), "/insights/examples", panel="review",
                    lens="causes", key="implementation_slip").json()  # fmt: skip
        long = [i for i in body["items"] if i["originating_prompt"].startswith("fix the thing 4")]
        assert long and len(long[0]["originating_prompt"]) == 4_000
        assert long[0]["originating_prompt_truncated"] is True

    def test_clarity_full_text_page_bounded(self):
        repo = FakeRepo()
        body = _get(_client(repo), "/insights/examples", panel="clarity", limit=2).json()
        # Only the two page rows were re-extracted, and only the caller's sessions.
        assert repo.event_pairs == [(_sid(ME, 0), T0), (_sid(ME, 1), T0)]
        item = body["items"][0]
        assert item["text"] == "fix the thing 0 and run pytest to verify."
        assert item["text_source"] == "events" and item["text_truncated"] is False
        assert item["highlights"] == [{"start": 8, "end": 13, "criterion": "names_components"}]
        assert item["text"][8:13] == "thing"

    def test_clarity_full_text_capped_at_20k(self):
        body = _get(_client(), "/insights/examples", panel="clarity", order="asc").json()
        long = next(i for i in body["items"] if i["prompt_index"] == 4)
        assert len(long["text"]) == 20_000 and long["text_truncated"] is True

    def test_clarity_falls_back_to_preview_when_events_fail(self):
        repo = FakeRepo()

        async def boom(*a, **k):
            raise RuntimeError("telemetry down")

        repo.prompt_event_rows = boom  # type: ignore[method-assign]
        item = _get(_client(repo), "/insights/examples", panel="clarity").json()["items"][0]
        assert item["text"] == "fix the thing 0" and item["text_source"] == "preview"

    def test_admin_full_text_for_other_user_only_their_sessions(self):
        repo = FakeRepo()
        repo.example_rows.append({**repo.example_rows[0], "session_id": _sid(OTHER, 0),
                                  "user_id": OTHER, "prompt_index": 9})  # fmt: skip
        _get(_client(repo, user=ADMIN), "/insights/examples", panel="clarity", user_ids=OTHER)
        assert repo.event_pairs == [(_sid(OTHER, 0), T0)]
        # A non-admin asking for OTHER is refused before any extraction happens.
        repo2 = FakeRepo()
        assert _get(_client(repo2), "/insights/examples", panel="clarity",
                    user_ids=OTHER).status_code == 403  # fmt: skip
        assert repo2.event_pairs is None

    def test_originating_prompt_of_another_person_is_withheld(self):
        gh = FakeGh()
        # ME's PR, but the originating session belongs to OTHER.
        gh.comments = [
            {**_comment(i, "me-gh", p=0.8), "originating_session_ids": [_sid(OTHER, i)]}
            for i in range(1, 3)
        ]
        repo = FakeRepo()
        body = _get(_client(repo, gh=gh), "/insights/examples", panel="review",
                    lens="causes").json()  # fmt: skip
        assert len(body["items"]) == 2
        for item in body["items"]:
            assert item["originating_prompt"] is None
            assert item["originating_prompt_preview"] is None
            assert (
                item["originating_prompt_note"] == "Originating prompt belongs to another person."
            )
        assert repo.event_pairs is None  # nothing of OTHER's was re-extracted
        # An admin sees it.
        repo2 = FakeRepo()
        body = _get(_client(repo2, user=ADMIN, gh=gh), "/insights/examples", panel="review",
                    lens="causes", user_ids=ME).json()  # fmt: skip
        assert all(i["originating_prompt_preview"] == "p1" for i in body["items"])
        assert all(i["originating_prompt_note"] is None for i in body["items"])
        assert repo2.session_prompt_scopes == [None]

    def test_own_originating_prompt_is_read_with_the_caller_scope(self):
        repo = FakeRepo()
        body = _get(_client(repo, gh=FakeGh()), "/insights/examples", panel="review",
                    lens="causes", key="spec_gap").json()  # fmt: skip
        assert body["items"][0]["originating_prompt_preview"] == "p1"
        assert repo.session_prompt_scopes == [[ME]]

    def test_review_examples_preventable_and_themes(self):
        client = _client(gh=FakeGh())
        prev = _get(client, "/insights/examples", panel="review", lens="preventable",
                    key="requirement").json()  # fmt: skip
        assert len(prev["items"]) == 4
        themes = _get(client, "/insights/examples", panel="review", lens="themes").json()
        assert themes["items"] and "draft" in themes["items"][0]
        tid = themes["items"][0]["id"]
        one = _get(client, "/insights/examples", panel="review", lens="themes", key=tid).json()
        assert [t["id"] for t in one["items"]] == [tid]


# ---------------------------------------------------------------- /themes


class TestThemes:
    def test_themes_shape(self):
        body = _get(_client(gh=FakeGh()), "/themes").json()
        (theme,) = body["items"]
        assert theme["slip_type"] == "error_handling" and theme["path_area"] == "src/neura/*.py"
        assert theme["n_comments"] == 9 and theme["n_prs"] == 9
        assert theme["draft"]["target"] in ("claude_rule", "prompt_habit")
        assert theme["draft"]["markdown"].startswith("---\n")
        if theme["draft"]["target"] == "claude_rule":
            assert theme["draft"]["target_path"].startswith(".claude/rules/")
        else:
            assert theme["draft"]["target_path"] is None and theme["draft"]["note"]
        assert len(theme["exemplars"]) == 3

    def test_themes_repo_filter_and_default_window(self):
        client = _client(gh=FakeGh())
        assert _get(client, "/themes", repo="other").json()["items"] == []
        res = client.get("/api/productivity/themes")
        assert res.status_code == 200

    def test_themes_admin_all(self):
        gh = FakeGh()
        body = _get(_client(user=ADMIN, gh=gh), "/themes", user_ids="all").json()
        assert gh.review_calls == [["me-gh", "other-gh"]]
        assert body["items"][0]["n_authors"] == 2


# ---------------------------------------------------------------- timeseries


class TestTimeseries:
    def test_catalogue_lists_insight_metrics(self):
        keys = {m["key"]: m for m in _client().get("/api/productivity/metrics").json()["metrics"]}
        for k in (
            "clarity_score",
            "verification_rate",
            "satisfied_rate",
            "confirmed_failure_modes",
            "preventable_comment_share",
            "review_comments_per_pr",
        ):
            assert k in keys
        assert keys["clarity_score"]["aggregation"] == "mean"

    def test_insight_series_values_and_zero_fill(self):
        client = _client(gh=FakeGh())
        res = client.get(
            "/api/productivity/timeseries",
            params={
                "metrics": "clarity_score,verification_rate,satisfied_rate,"
                "confirmed_failure_modes,preventable_comment_share,review_comments_per_pr",
                "from": "2026-09-19T00:00:00Z",
                "to": "2026-09-22T00:00:00Z",
                "grain": "day",
            },
        )
        assert res.status_code == 200, res.text
        series = {s["metric"]: s["points"] for s in res.json()["series"]}
        by_day = {m: {p["t"][:10]: p["v"] for p in pts} for m, pts in series.items()}
        assert by_day["clarity_score"]["2026-09-20"] == 50.0
        assert by_day["clarity_score"]["2026-09-19"] is None
        assert by_day["verification_rate"]["2026-09-20"] == 25.0
        assert by_day["satisfied_rate"]["2026-09-20"] == 50.0
        assert by_day["confirmed_failure_modes"]["2026-09-19"] == 0.0
        assert by_day["confirmed_failure_modes"]["2026-09-20"] == 3.0
        assert by_day["review_comments_per_pr"]["2026-09-20"] == 1.5
        # One linked comment per day: below n = 5, so the estimated share is suppressed.
        assert by_day["preventable_comment_share"]["2026-09-19"] is None
        assert by_day["preventable_comment_share"]["2026-09-20"] is None

    def test_hourly_events_use_midpoint(self):
        events = insight_hourly_events(
            [
                {
                    "kind": "prompts",
                    "user_id": ME,
                    "hour": T0,
                    "jev_prompts": 2,
                    "spec_sum": 1.0,
                    "verify_prompts": 0,
                }
            ]  # fmt: skip
        )
        assert events == [
            (ME, T0 + timedelta(minutes=30), "_jev_prompts", 2.0),
            (ME, T0 + timedelta(minutes=30), "_spec_sum", 1.0),
        ]
