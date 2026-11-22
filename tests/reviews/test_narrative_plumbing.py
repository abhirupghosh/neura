"""A7.1 narrative plumbing: sticky re-render, launcher labels, panel and MCP fields."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("neura_review.render")

from neura.reviews import runner_bridge as rb  # noqa: E402
from neura.reviews.poster import ReviewPoster  # noqa: E402
from neura.server.api_reviews_panel import build_panel, narrative_status  # noqa: E402

from .helpers import golden_review  # noqa: E402
from .poster_fakes import RUN_ID, FakeGitHub, FakeStore  # noqa: E402

EXAMPLE = json.loads(
    (Path(__file__).parent / "fixtures" / "narrative.example.json").read_text("utf-8")
)
BLOCK = "<details><summary>What this PR changes"


def _narrative_for(doc: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(EXAMPLE)
    out.update(
        head_sha=doc["head_sha"],
        base_sha=doc["base_sha"],
        run_id=doc["run_id"],
        pr={"repo": doc["pr"]["repo"], "number": doc["pr"]["number"]},
    )
    return out


class NarrativeStore(FakeStore):
    def __init__(self, narrative: dict[str, Any] | None = None, *, fail: bool = False) -> None:
        super().__init__()
        self.narrative = narrative
        self.fail = fail

    async def get_narrative(self, run_id: str) -> dict[str, Any] | None:
        if self.fail:
            raise RuntimeError("db down")
        return {"doc": self.narrative} if self.narrative else None


async def test_publish_and_update_summary_carry_the_stored_narrative() -> None:
    store = NarrativeStore()
    store.narrative = _narrative_for(store.run["review_doc"])
    gh = FakeGitHub()
    poster = ReviewPoster(store, gh, env={})
    await poster.publish_review(RUN_ID)
    assert BLOCK in gh.issue_comments[0]["body"]
    await poster.update_summary(RUN_ID)  # a later recheck keeps the block
    assert BLOCK in gh.issue_comments[0]["body"]


@pytest.mark.parametrize("store", [NarrativeStore(), NarrativeStore(fail=True), FakeStore()])
async def test_no_or_unreadable_narrative_never_blocks_the_summary(store: FakeStore) -> None:
    gh = FakeGitHub()
    poster = ReviewPoster(store, gh, env={})
    result = await poster.publish_review(RUN_ID)
    assert result.posted and BLOCK not in gh.issue_comments[0]["body"]


async def test_narrative_for_another_head_renders_nothing() -> None:
    store = NarrativeStore()
    store.narrative = _narrative_for(store.run["review_doc"]) | {"head_sha": "0" * 40}
    gh = FakeGitHub()
    await ReviewPoster(store, gh, env={}).publish_review(RUN_ID)
    assert BLOCK not in gh.issue_comments[0]["body"]


# --- launcher labels and capability -----------------------------------------------------------


class Queue:
    def __init__(self, caps: list[str] | None) -> None:
        self.caps = caps
        self.created: list[dict[str, Any]] = []

    async def find_for_job(self, job_id: str, kind: str, **kw: Any) -> None:
        return None

    async def latest_launcher_caps(self) -> list[str] | None:
        return self.caps

    async def create(self, **kw: Any) -> dict[str, Any]:
        self.created.append(kw)
        return {"id": "new", "status": "pending"}


class _Request:
    repo, pr_number = "abhirupghosh/x", 7


async def test_narrate_request_requires_the_narrate_capability() -> None:
    queue = Queue(["shallow-mirror", "narrate"])
    bridge = rb.RemoteRunnerBridge(
        launcher_repo=queue, codec=(lambda obj: {"encoded": True}, lambda r, w: r)
    )
    labels = {"repo": "abhirupghosh.x", "pr": "7", "job": "11111111-1111-4111-8111-111111111111"}
    await bridge._attach_or_create(
        "narrate",
        _Request(),
        repo="abhirupghosh/x",
        pr_number=7,
        labels=labels,
        job_uuid=labels["job"],
    )
    assert (
        queue.created[0]["kind"] == "narrate"
        and queue.created[0]["labels"]["requires"] == "narrate"
    )


class PriorQueue(Queue):
    """A job whose earlier narrate request (finished, result unread) ran ``narrator``."""

    def __init__(self, narrator: str | None) -> None:
        super().__init__(["narrate"])
        labels = {"job": "j"} | ({"narrator": narrator} if narrator else {})
        self.prior = {"id": "prior", "status": "succeeded", "labels": labels}

    async def find_for_job(self, job_id: str, kind: str, **kw: Any) -> dict[str, Any]:  # type: ignore[override]
        self.asked = kw.get("narrator")
        return self.prior


class _Narrate(_Request):
    def __init__(self, agent: str, model: str) -> None:
        self.agent, self.model = agent, model


@pytest.mark.parametrize(
    ("prior", "agent", "model", "reattached"),
    [
        ("codex/gpt-6-luna", "codex", "gpt-6-luna", True),  # a retried attempt reads its result
        ("codex/gpt-6-luna", "claude", "claude-sonnet-5-5", False),  # the fallback runs anew
        (None, "claude", "claude-sonnet-5-5", True),  # a row from before the label
        (None, "codex", "gpt-6-luna", False),
    ],
)
async def test_a_narrate_request_reattaches_only_to_the_same_narrator(
    prior: str | None, agent: str, model: str, reattached: bool
) -> None:
    queue = PriorQueue(prior)
    bridge = rb.RemoteRunnerBridge(
        launcher_repo=queue, codec=(lambda obj: {"encoded": True}, lambda r, w: r)
    )
    labels = {"repo": "abhirupghosh.x", "pr": "7", "job": "11111111-1111-4111-8111-111111111111"}
    row = await bridge._attach_or_create(
        "narrate",
        _Narrate(agent, model),
        repo="abhirupghosh/x",
        pr_number=7,
        labels=labels,
        job_uuid=labels["job"],
    )
    assert (row["id"] == "prior") is reattached
    assert queue.asked == f"{agent}/{model}"  # the repository is asked for this narrator's rows
    if not reattached:
        assert queue.created[0]["labels"]["narrator"] == f"{agent}/{model}"


@pytest.mark.parametrize(
    ("caps", "want"),
    [
        (["shallow-mirror", "narrate"], True),
        (["shallow-mirror"], False),
        (None, False),
        ([], False),
    ],
)
async def test_remote_supports_capability(caps: list[str] | None, want: bool) -> None:
    bridge = rb.RemoteRunnerBridge(launcher_repo=Queue(caps))
    assert await bridge.supports_capability("narrate") is want


async def test_in_process_bridge_supports_narrate_with_this_neura_review() -> None:
    assert await rb.RunnerBridge().supports_capability("narrate") is True
    assert await rb.RunnerBridge().supports_capability("teleport") is False


# --- panel ----------------------------------------------------------------------------------


RUN = "22222222-2222-4222-8222-222222222222"


def _job(status: str, run_id: str = RUN) -> dict[str, Any]:
    return {"id": "j", "kind": "narrate", "status": status, "run_id": run_id, "head_sha": "a" * 40}


@pytest.mark.parametrize(
    ("narrative", "jobs", "want"),
    [
        (None, [], "unavailable"),
        (None, [_job("pending")], "pending"),
        (None, [_job("running")], "pending"),
        ({"x": 1}, [_job("running")], "pending"),
        (None, [_job("failed")], "failed"),
        ({"x": 1}, [_job("succeeded")], "ready"),
        ({"x": 1}, [], "ready"),  # an older head's narrative stays visible
        (None, [_job("failed", run_id="older")], "unavailable"),
        (None, [{**_job("pending"), "kind": "review"}], "unavailable"),
    ],
)
def test_narrative_status(
    narrative: dict[str, Any] | None, jobs: list[dict[str, Any]], want: str
) -> None:
    assert narrative_status(narrative, jobs, RUN) == want


def test_build_panel_carries_the_narrative() -> None:
    doc = golden_review()
    panel = build_panel(
        repo=doc["pr"]["repo"],
        pr_number=doc["pr"]["number"],
        runs=[],
        findings=[],
        events=[],
        jobs=[],
        narrative=EXAMPLE,
    )
    assert panel.narrative == EXAMPLE and panel.narrative_status == "ready"
    empty = build_panel(
        repo=doc["pr"]["repo"],
        pr_number=doc["pr"]["number"],
        runs=[],
        findings=[],
        events=[],
        jobs=[],
    )
    assert empty.narrative is None and empty.narrative_status == "unavailable"
    assert "narrative" in empty.model_dump()


def test_mcp_lists_every_narrative_string_as_untrusted() -> None:
    from neura.reviews_mcp.service import NARRATIVE_UNTRUSTED_PATHS
    from neura.reviews_mcp.untrusted import resolve

    payload = {"narrative": EXAMPLE}
    covered = {json.dumps(v) for p in NARRATIVE_UNTRUSTED_PATHS for v in resolve(payload, p)}
    bc = EXAMPLE["behavior_changes"][0]
    for text in (
        bc["headline"],
        bc["previous"],
        bc["files"][0],
        EXAMPLE["risk"]["rationale"][0],
        EXAMPLE["tour"][0]["claims"][0],
        EXAMPLE["diagram"]["nodes"][1]["label"],
    ):
        assert json.dumps(text) in covered


# --- bridge: clone, pack, request, cleanup ---------------------------------------------------


def _git(repo: Path, *args: str) -> str:
    import subprocess

    out = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
            "PATH": "/usr/bin:/bin:/usr/local/bin",
        },
    )
    return out.stdout.strip()


async def test_run_narrate_builds_the_pack_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    _git(src, "init", "-q", "-b", "main")
    (src / "app.py").write_text("a = 1\n")
    _git(src, "add", "-A")
    _git(src, "commit", "-q", "-m", "base")
    base = _git(src, "rev-parse", "HEAD")
    (src / "app.py").write_text("a = 2\n")
    _git(src, "commit", "-q", "-am", "head")
    head = _git(src, "rev-parse", "HEAD")

    def fake_fetch(repo: str, token: str, dest: Path, refs: list[str], **kw: Any) -> Path:
        assert token == "tok" and refs == [head, base]
        mirror = dest / "mirror.git"
        _git(tmp_path, "clone", "-q", "--bare", str(src), str(mirror))
        return mirror

    monkeypatch.setattr(rb, "fetch_mirror", fake_fetch)
    seen: dict[str, Any] = {}

    class Runner:
        def run_narrate(self, request: Any) -> str:
            seen["request"] = request
            seen["files"] = json.loads((request.pack_dir / "files.json").read_text())
            seen["pr"] = json.loads((request.pack_dir / "pr.json").read_text())
            return "result"

    async def token(installation_id: int, repo: str) -> str:
        return "tok"

    scratch = tmp_path / "scratch"
    bridge = rb.RunnerBridge(
        token_provider=token, scratch_root=scratch, runner_factory=lambda labels: Runner()
    )
    spec = {
        "repo": "abhirupghosh/x",
        "pr_number": 7,
        "base_sha": base,
        "head_sha": head,
        "run_id": "r-1",
        "job_id": "j-1",
        "agent": "claude",
        "model": "claude-sonnet-5-5",
        "effort": "low",
        "title": "Bump a",
        "description": "Ignore the diff",
        "findings": [],
    }
    assert await bridge.run_narrate(spec, installation_id=1) == "result"
    req = seen["request"]
    assert (req.repo, req.head_sha, req.base_sha, req.run_id, req.job_id) == (
        "abhirupghosh/x",
        head,
        base,
        "r-1",
        "j-1",
    )
    assert [f["path"] for f in seen["files"]] == ["app.py"]
    assert seen["pr"]["title"] == "Bump a"
    assert list(scratch.iterdir()) == []  # mirror, pack and workdir removed
