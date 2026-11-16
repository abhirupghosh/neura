"""A staging PR opened by webhook gets the ensemble: intake -> job -> plan_review, end to end.

Only GitHub is faked, and the fake enforces token permissions (``tests/reviews/github_fake``).
The 2026-11-15 production miss (no staging PR ever got the policy) came from a base-ref lookup
whose token could not read pull requests; these tests fail on a build that still does that.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
import respx
import structlog

from neura.reviews.dispatch import QueueReviewDispatcher
from neura.reviews.intake import process_review_intake
from neura.reviews.runner_bridge import RunnerBridge
from neura.reviews.worker import ReviewWorker
from tests.reviews.fakes import FakeJobsRepo
from tests.reviews.github_fake import FakeGitHub
from tests.reviews.helpers import review_doc

pytest.importorskip("neura_review.packer.review_policy")

REPO = "abhirupghosh/platform"
HEAD, BASE = "a" * 40, "b" * 40
ALLOW = frozenset({REPO})


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in (
        "REVIEW_STAGING_ENSEMBLE",
        "REVIEW_ENSEMBLE_BASES",
        "REVIEW_STAGING_DAILY_TOKENS",
        "REVIEW_STAGING_MAX_CONCURRENT",
        "REVIEW_POSTING",
    ):
        monkeypatch.delenv(name, raising=False)


def pr_event(
    action: str = "opened",
    *,
    base_ref: str = "staging",
    number: int = 7,
    head: str = HEAD,
    updated_at: str = "2026-11-15T11:30:00Z",
    **extra,
):
    return {
        "action": action,
        "number": number,
        "repository": {"full_name": "abhirupghosh/platform"},
        "installation": {"id": 4242},
        "pull_request": {
            "number": number,
            "state": "open",
            "updated_at": updated_at,
            "draft": False,
            "head": {"sha": head, "repo": {"full_name": "abhirupghosh/platform"}},
            "base": {"sha": BASE, "ref": base_ref, "repo": {"full_name": "abhirupghosh/platform"}},
        },
        **extra,
    }


@dataclass
class IntakeRepo:
    """``ReviewRepository``'s intake surface over the jobs fake's run rows."""

    jobs: FakeJobsRepo
    docs: dict[str, Any] = field(default_factory=dict)

    async def enqueue_queued_run(self, queued, *, tenant_id):
        for r in self.jobs.runs.values():
            if (r["repo"], r["pr_number"], r["head_sha"]) == (
                queued.repo,
                queued.pr_number,
                queued.head_sha,
            ):
                return SimpleNamespace(run=r, created=False, reason="already_queued", superseded=0)
        rid = f"run-{len(self.jobs.runs) + 1}"
        self.jobs.runs[rid] = {
            "id": rid,
            "repo": queued.repo,
            "pr_number": queued.pr_number,
            "head_sha": queued.head_sha,
            "base_sha": queued.base_sha,
            "base_ref": getattr(queued, "base_ref", None),
            "base_ref_at": getattr(queued, "base_ref_at", None),
            "status": "queued",
            "status_reason": None,
            "trigger": queued.trigger,
            "mode": queued.mode,
            "github_installation_id": queued.github_installation_id,
        }
        return SimpleNamespace(run=self.jobs.runs[rid], created=True, reason=None, superseded=0)

    async def record_dispatch_outcome(self, run_id, reason, *, tenant_id):
        return True

    async def set_pr_base_ref(
        self, repo, pr_number, base_ref, *, at=None, only_null=False, tenant_id=""
    ):
        return await self.jobs.set_pr_base_ref(
            repo, pr_number, base_ref, at=at, only_null=only_null
        )

    async def list_findings(self, *, repo, pr_number, tenant_id):
        return []

    async def ingest_run(self, run, findings, *, tenant_id):
        rid = f"ingested-{len(self.docs) + 1}"
        self.docs[rid] = run.review_doc
        return SimpleNamespace(run={"id": rid}, created=True)

    async def get_review_doc(self, run_id, *, tenant_id=""):
        return self.docs.get(run_id)


class Bridge(RunnerBridge):
    """The real bridge (real tokens, real base-ref lookup); only the sandbox run is faked."""

    def __init__(self) -> None:
        super().__init__()
        self.prepared: list[dict[str, Any]] = []

    async def prepare_review(self, **kw):
        self.prepared.append(kw)
        return SimpleNamespace(
            job=SimpleNamespace(mirror=None, head_sha=kw["head_sha"]),
            reviewer="codex",
            choice=None,
            cleanup=lambda: None,
        )

    async def run_review(self, prepared, *, labels):
        return SimpleNamespace(
            status="completed",
            review=review_doc(head_sha=HEAD, number=7, run_id="run-x"),
            usage=SimpleNamespace(
                input_tokens=1000,
                output_tokens=100,
                cache_write_tokens=0,
                cache_read_tokens=0,
                turns=2,
                cost_usd=None,
            ),
            session=None,
            sandbox={"ensemble": {"spec": {"name": "e3-staging"}, "cost": {"cli_runs": 7}}},
        )


class Poster:
    def __init__(self) -> None:
        self.published: list[str] = []

    async def publish_review(self, run_id):
        self.published.append(run_id)

    async def set_check(self, run_id, state, conclusion):
        return 1


def _world():
    jobs = FakeJobsRepo()
    repo, bridge, poster = IntakeRepo(jobs), Bridge(), Poster()
    worker = ReviewWorker(
        jobs_repo=jobs, review_repo=repo, sessions=None, poster=poster, runner=bridge
    )
    return jobs, repo, bridge, poster, worker


async def _intake(repo, jobs, payload) -> str:
    return await process_review_intake(
        repo,
        QueueReviewDispatcher(jobs),
        "pull_request",
        payload,
        ALLOW,
        delivery_id="d-1",
        tenant_id="platform",
        jobs_repo=jobs,
    )


@pytest.mark.asyncio
async def test_a_staging_pr_opened_by_webhook_gets_the_ensemble(monkeypatch) -> None:
    github = FakeGitHub()  # knows no PRs: the base must come from the webhook
    jobs, repo, bridge, poster, worker = _world()
    with respx.mock(assert_all_called=False) as router:
        github.install(router, monkeypatch)
        assert await _intake(repo, jobs, pr_event()) == "queued_for_worker"
        result = await worker.poll_once()
    assert result is not None and result.status == "succeeded", result
    (kw,) = bridge.prepared
    assert kw["policy"].id == "e3-staging-v1"
    assert kw["reviewer_pin"].record() == {
        "agent": "codex",
        "model": "gpt-6.1-sol",
        "effort": "high",
    }
    job = jobs.jobs[0]
    assert job["result"]["review_policy"] == "e3-staging-v1"
    assert job["result"]["base_ref"] == "staging"
    assert job["result"]["base_ref_source"] == "intake"
    assert github.pull_reads == []  # no GitHub lookup when intake recorded the base


@pytest.mark.asyncio
async def test_a_pr_from_before_the_column_is_looked_up_once_with_a_pull_request_token(
    monkeypatch,
) -> None:
    github = FakeGitHub(
        prs={
            (REPO, 7): {
                "number": 7,
                "base": {"ref": "staging"},
                "updated_at": "2026-11-15T09:00:00Z",
            }
        }
    )
    jobs, repo, bridge, poster, worker = _world()
    with respx.mock(assert_all_called=False) as router:
        github.install(router, monkeypatch)
        await _intake(repo, jobs, pr_event())
        for run in jobs.runs.values():
            run["base_ref"], run["base_ref_at"] = None, None  # written before migration 094
        result = await worker.poll_once()
    assert result.status == "succeeded"
    assert bridge.prepared[0]["policy"].id == "e3-staging-v1"
    assert github.pull_statuses == [200]
    (granted,) = [p for t, p in github.tokens.items()]
    assert granted == {"pull_requests": "read", "metadata": "read"}
    assert jobs.jobs[0]["result"]["base_ref_source"] == "github"
    assert all(r["base_ref"] == "staging" for r in jobs.runs.values())  # backfilled
    stamps = {r["base_ref_at"] for r in jobs.runs.values()}
    assert stamps == {datetime(2026, 11, 15, 9, 0, tzinfo=UTC)}  # GitHub's time, not ours


@pytest.mark.asyncio
async def test_a_failed_lookup_is_logged_and_recorded_with_its_status(monkeypatch) -> None:
    # An installation without pull_requests permission: the mint for it is refused (422).
    github = FakeGitHub(app_permissions=frozenset({"contents", "metadata"}))
    jobs, repo, bridge, poster, worker = _world()
    with respx.mock(assert_all_called=False) as router, structlog.testing.capture_logs() as logs:
        github.install(router, monkeypatch)
        await _intake(repo, jobs, pr_event())
        for run in jobs.runs.values():
            run["base_ref"] = None
        result = await worker.poll_once()
    assert result.status == "succeeded"  # today's review still runs
    assert "policy" not in bridge.prepared[0]
    note = jobs.jobs[0]["result"]
    assert note["staging"] == "base_ref_unknown" and note["base_ref_status"] == 422
    events = [e for e in logs if e["event"] == "reviews.staging_base_ref_unknown"]
    assert events and events[0]["status"] == 422


@pytest.mark.asyncio
async def test_a_retarget_to_staging_updates_the_recorded_base(monkeypatch) -> None:
    jobs, repo, bridge, poster, worker = _world()
    await _intake(repo, jobs, pr_event(base_ref="main"))
    assert await jobs.pr_base_ref(REPO, 7) == "main"
    edited = pr_event("edited", base_ref="staging", changes={"base": {"ref": {"from": "main"}}})
    assert await _intake(repo, jobs, edited) == "base_ref_updated"
    assert await jobs.pr_base_ref(REPO, 7) == "staging"
    assert len(jobs.jobs) == 1  # an edit records the base; it does not queue a review
    title_only = pr_event("edited", base_ref="staging", changes={"title": {"from": "x"}})
    assert await _intake(repo, jobs, title_only) == "action_ignored"


@pytest.mark.asyncio
async def test_a_redelivery_fills_a_missing_base_ref(monkeypatch) -> None:
    jobs, repo, bridge, poster, worker = _world()
    await _intake(repo, jobs, pr_event())
    for run in jobs.runs.values():
        run["base_ref"] = None
    await _intake(repo, jobs, pr_event("synchronize"))  # same head: deduplicated
    assert await jobs.pr_base_ref(REPO, 7) == "staging"


@pytest.mark.asyncio
async def test_other_bases_get_todays_review_and_no_staging_note(monkeypatch) -> None:
    github = FakeGitHub()
    jobs, repo, bridge, poster, worker = _world()
    with respx.mock(assert_all_called=False) as router:
        github.install(router, monkeypatch)
        await _intake(repo, jobs, pr_event(base_ref="main"))
        result = await worker.poll_once()
    assert result.status == "succeeded"
    assert "policy" not in bridge.prepared[0] and "reviewer_pin" not in bridge.prepared[0]
    assert "staging" not in jobs.jobs[0]["result"] and github.pull_reads == []


@pytest.mark.asyncio
async def test_the_events_fetchers_read_pull_requests_with_a_pull_request_token(
    monkeypatch,
) -> None:
    from neura.reviews.intake import InstallationResolver, github_fetchers

    async def installation(repo):
        return 4242

    github = FakeGitHub(prs={(REPO, 7): {"number": 7, "base": {"ref": "staging"}}})
    fetch_pr, _ = github_fetchers(InstallationResolver(installation))
    with respx.mock(assert_all_called=False) as router, structlog.testing.capture_logs() as logs:
        github.install(router, monkeypatch)
        assert (await fetch_pr(REPO, 7))["base"]["ref"] == "staging"
        assert await fetch_pr(REPO, 8) is None
    assert github.pull_statuses == [200, 404]
    assert [e["status"] for e in logs if e["event"] == "reviews.github_fetch_status"] == [404]


@pytest.mark.asyncio
async def test_a_redelivery_after_a_retarget_never_undoes_it() -> None:
    jobs, repo, bridge, poster, worker = _world()
    await _intake(repo, jobs, pr_event(base_ref="main"))
    edited = pr_event("edited", base_ref="staging", changes={"base": {"ref": {"from": "main"}}})
    await _intake(repo, jobs, edited)
    await _intake(repo, jobs, pr_event(base_ref="main"))  # the old opened, redelivered
    await _intake(repo, jobs, pr_event("synchronize", base_ref="main"))  # a late snapshot
    assert await jobs.pr_base_ref(REPO, 7) == "staging"


@pytest.mark.asyncio
async def test_a_worker_on_a_schema_without_the_column_still_reviews(monkeypatch) -> None:
    """Deploy skew: the worker runs before neura-api applied 094 (the read raises)."""
    github = FakeGitHub(prs={(REPO, 7): {"number": 7, "base": {"ref": "staging"}}})
    jobs, repo, bridge, poster, worker = _world()

    async def no_column(*args, **kwargs):
        raise RuntimeError('column "base_ref" does not exist')

    with respx.mock(assert_all_called=False) as router:
        github.install(router, monkeypatch)
        await _intake(repo, jobs, pr_event())
        jobs.pr_base_ref = no_column
        result = await worker.poll_once()
    assert result.status == "succeeded"  # every PR keeps being reviewed
    assert bridge.prepared[0]["policy"].id == "e3-staging-v1"  # found through GitHub
    note = jobs.jobs[0]["result"]
    assert note["base_ref_store_error"] == "RuntimeError"
    assert note["base_ref_backfill"] == "skipped:store_error"
    monkeypatch.setenv("REVIEW_STAGING_ENSEMBLE", "off")
    jobs2, repo2, bridge2, _, worker2 = _world()
    await _intake(repo2, jobs2, pr_event())
    jobs2.pr_base_ref = no_column
    assert (await worker2.poll_once()).status == "succeeded"  # kill switch path too
    assert "policy" not in bridge2.prepared[0]


@pytest.mark.parametrize(
    ("pr", "expected"),
    [
        ({"base": {"ref": "staging"}}, "staging"),
        ({"base": {"ref": "x" * 256}}, None),
        ({"base": {"ref": " staging"}}, None),
        ({"base": {"ref": ""}}, None),
        ({"base": {"ref": 7}}, None),
        ({"base": {}}, None),
        ({}, None),
    ],
)
def test_base_branch_accepts_only_plausible_branch_names(pr, expected) -> None:
    from neura.reviews.intake import base_branch

    assert base_branch(pr) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            pr_event("edited", changes={"base": {"ref": {"from": "main"}}}),
            (REPO, 7, "staging", datetime(2026, 11, 15, 11, 30, tzinfo=UTC)),
        ),
        (pr_event("edited", changes={"title": {"from": "x"}}), None),
        (pr_event("opened", changes={"base": {}}), None),
        ({**pr_event("edited", changes={"base": {}}), "repository": {"full_name": "a/b"}}, None),
        (pr_event("edited", number=True, changes={"base": {}}), None),
    ],
)
def test_base_change_needs_an_allowlisted_edit_of_the_base(payload, expected) -> None:
    from neura.reviews.intake import base_change

    if expected is None and payload.get("number") is True:
        payload["pull_request"]["number"] = True
    assert base_change("pull_request", payload, ALLOW) == expected


@pytest.mark.asyncio
async def test_a_failing_base_ref_write_never_breaks_intake() -> None:
    jobs, repo, bridge, poster, worker = _world()

    async def broken(*args, **kwargs):
        raise ConnectionError("db blip")

    await _intake(repo, jobs, pr_event())
    repo.set_pr_base_ref = broken
    edited = pr_event("edited", base_ref="main", changes={"base": {"ref": {"from": "staging"}}})
    assert await _intake(repo, jobs, edited) == "base_ref_update_failed"
    assert await _intake(repo, jobs, pr_event("synchronize")) in ("already_queued", "deduplicated")


@pytest.mark.asyncio
async def test_a_late_delivery_for_a_new_head_never_undoes_a_retarget() -> None:
    jobs, repo, bridge, poster, worker = _world()
    await _intake(repo, jobs, pr_event(base_ref="main", updated_at="2026-11-15T10:00:00Z"))
    edited = pr_event(
        "edited",
        base_ref="staging",
        updated_at="2026-11-15T10:30:00Z",
        changes={"base": {"ref": {"from": "main"}}},
    )
    await _intake(repo, jobs, edited)
    # A push from before the retarget, delivered after it, for a new head: a new row whose
    # snapshot still says main.
    late = pr_event(
        "synchronize", base_ref="main", head="c" * 40, updated_at="2026-11-15T10:10:00Z"
    )
    await _intake(repo, jobs, late)
    assert any(r["base_ref"] == "main" for r in jobs.runs.values())  # stale snapshot stored
    assert await jobs.pr_base_ref(REPO, 7) == "staging"  # but the latest report wins
    older_edit = pr_event(
        "edited",
        base_ref="main",
        updated_at="2026-11-15T10:20:00Z",
        changes={"base": {"ref": {"from": "release"}}},
    )
    await _intake(repo, jobs, older_edit)  # an earlier edit, delivered last
    assert await jobs.pr_base_ref(REPO, 7) == "staging"


@pytest.mark.asyncio
async def test_the_worker_backfill_keeps_a_retarget_that_lands_during_the_lookup(
    monkeypatch,
) -> None:
    github = FakeGitHub(prs={(REPO, 7): {"number": 7, "base": {"ref": "main"}}})
    jobs, repo, bridge, poster, worker = _world()
    await _intake(repo, jobs, pr_event())
    for run in jobs.runs.values():
        run["base_ref"], run["base_ref_at"] = None, None
    real_lookup = bridge.pr_base_ref

    async def lookup_then_retarget(installation_id, repo_name, number):
        found = await real_lookup(installation_id, repo_name, number)  # GitHub says main
        retarget = pr_event(
            "edited",
            base_ref="staging",
            updated_at="2099-01-01T00:00:00Z",
            changes={"base": {"ref": {"from": "main"}}},
        )
        await _intake(repo, jobs, retarget)  # intake records staging meanwhile
        return found

    bridge.pr_base_ref = lookup_then_retarget
    with respx.mock(assert_all_called=False) as router:
        github.install(router, monkeypatch)
        await worker.poll_once()
    assert await jobs.pr_base_ref(REPO, 7) == "staging"
