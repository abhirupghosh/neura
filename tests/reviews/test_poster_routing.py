"""The worker-wide poster routes each call to the installation of the repo it touches."""

from __future__ import annotations

import pytest

from neura.reviews.poster import InstallationRoutingPoster, ThreadRef, build_review_poster


class _Store:
    async def get_run(self, run_id):
        return {"id": run_id, "repo": "o/a"} if run_id == "r1" else None

    async def get_finding(self, finding_id):
        return {"id": finding_id, "repo": "o/b"}


class _Poster:
    def __init__(self, installation: int) -> None:
        self.installation = installation
        self.calls: list[tuple] = []

    async def publish_review(self, run_id):
        self.calls.append(("publish", run_id))
        return "published"

    async def reply(self, thread, body, **kw):
        self.calls.append(("reply", thread.repo, body))
        return 5

    async def resolve_thread(self, finding_id, **kw):
        self.calls.append(("resolve", finding_id, kw["fixed_sha"]))
        return True


@pytest.mark.asyncio
async def test_routes_per_repo_and_caches_posters() -> None:
    made: dict[int, _Poster] = {}

    def make(store, installation):
        made[installation] = _Poster(installation)
        return made[installation]

    async def installation_for(repo):
        return {"o/a": 1, "o/b": 2}.get(repo)

    poster = InstallationRoutingPoster(_Store(), installation_for, make=make)
    assert await poster.publish_review("r1") == "published"
    kw = {"job_id": "j", "finding_fp": None, "tool": "reply"}
    assert await poster.reply(ThreadRef("o/a", 3, "T", None), "hi", **kw) == 5
    assert await poster.resolve_thread("f1", fixed_sha="c" * 40, job_id="j")
    assert made[1].calls == [("publish", "r1"), ("reply", "o/a", "hi")]
    assert made[2].calls == [("resolve", "f1", "c" * 40)]
    with pytest.raises(LookupError):
        await poster.reply(ThreadRef("o/none", 1, None, None), "x", **kw)


def test_factory_accepts_the_worker_dependencies() -> None:
    class _Jobs:
        async def latest_installation(self, repo):
            return 1

    poster = build_review_poster(db_pool=object(), jobs_repo=_Jobs(), review_repo=object())
    assert isinstance(poster, InstallationRoutingPoster)


@pytest.mark.asyncio
async def test_publish_options_and_stacked_posts_reach_the_installation_poster() -> None:
    """Carried findings (skip_inline) and cross-layer posts (no check) go through the router."""

    class _Full(_Poster):
        async def publish_review(self, run_id, *, check=True, skip_inline=()):
            self.calls.append(("publish", run_id, check, tuple(skip_inline)))
            return "published"

        async def publish_stacked(self, run_id):
            self.calls.append(("stacked", run_id))
            return "stacked"

    made: dict[int, _Full] = {}

    def make(store, installation):
        made[installation] = _Full(installation)
        return made[installation]

    async def installation_for(repo):
        return 1

    poster = InstallationRoutingPoster(_Store(), installation_for, make=make)
    await poster.publish_review("r1", skip_inline=("fp1",))
    assert await poster.publish_stacked("r1") == "stacked"
    assert made[1].calls == [("publish", "r1", True, ("fp1",)), ("stacked", "r1")]


@pytest.mark.asyncio
async def test_link_landed_comments_goes_through_the_repo_installation() -> None:
    class _Linking(_Poster):
        async def link_landed_comments(self, repo, pr_number, *, run_id):
            self.calls.append(("link", repo, pr_number, run_id))
            return ["fp"]

    made: dict[int, _Linking] = {}

    def make(store, installation):
        made[installation] = _Linking(installation)
        return made[installation]

    async def installation_for(repo):
        return 3

    poster = InstallationRoutingPoster(_Store(), installation_for, make=make)
    assert await poster.link_landed_comments("o/a", 4, run_id="r1") == ["fp"]
    assert made[3].calls == [("link", "o/a", 4, "r1")]
