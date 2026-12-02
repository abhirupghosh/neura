"""Bridge from Neura jobs to neura-review's ``DaytonaRunner`` (LIVE-CONTRACT 3.5).

``neura_review`` is imported lazily, so Neura loads (and its tests run)
without the package; the review sandbox image (``deploy/review-sandbox/``)
installs it. Everything blocking runs in a worker thread.

* :meth:`RunnerBridge.prepare_review` builds a ``ReviewJob``: a bare mirror
  fetched with a short-lived **read-only** installation token (passed to git
  through ``GIT_ASKPASS``, never on argv or in a remote URL that is persisted),
  the context pack (``python -m neura_review.packer pack``), and the live
  Opus/Sol reviewer choice (separate from the frozen accuracy model map).
  A review policy (LIVE-CONTRACT A4, ``neura.reviews.review_policy``) adds
  ``--policy <name>`` to the packer, pins the reviewer and sets the budgets; a
  reviewer pin alone (later reviews and replies of a policy PR) keeps the CLI
  session. ``since_sha`` builds the pack on the smaller diff from a held review's
  head to this head when it is an ancestor (``neura.reviews.staging``).
* :meth:`RunnerBridge.run_review` runs it in a fresh Daytona sandbox labelled
  ``neura-review=1 repo=<slug> pr=<n> job=<job_id>``; the sandbox is deleted
  by ``DaytonaExecutor.close`` in a ``finally``.
* Pack inputs: the image bakes codebase-knowledge and the review-corpus
  taxonomy at pinned commits (``scripts/fetch-review-inputs.sh``, under
  ``$NEURA_REVIEW_INPUTS``). Every pack gets explicit paths for them and
  ``--require``s them, so a missing input fails the prepare with
  :class:`PackInputsMissingError` instead of silently packing without it. Corpus
  history and the themes report are packed off (``--no-corpus --no-themes``):
  the packer limits them to the date split's dev units, which hold golden-v1
  val gold bugs, and the bugs file is not committed to review-corpus. The
  manifest's ``inputs`` block and the image pins ride on
  :attr:`PreparedReview.pack_inputs` into ``review_runs.pack_inputs``.
* :meth:`run_turn` / :meth:`run_recheck` call ``neura_review.agent.turn.run``
  (WP-C) and ``neura_review.recheck`` (WP-D); until those exist they raise
  ``NotImplementedError``.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import structlog

from neura.db.models.review import NARRATE_KIND
from neura.reviews import procs
from neura.reviews.live_model_policy import LiveReviewChoice, choose_live_review
from neura.reviews.review_policy import ReviewerPin, reviewer_pin

log = structlog.get_logger(__name__)

TokenProvider = Callable[[int, str], Awaitable[str]]
BaseRefFetch = Callable[[str, int, str], Awaitable["BaseRefLookup"]]

PACKER_TIMEOUT_S = 900
POLICY_PACKER_TIMEOUT_S = 1800
"""A policy pack is six packs (main plus five passes), each with the fix log's git walk."""

SANDBOX_LABEL = "neura-review"

REVIEW_INPUTS_ENV = "NEURA_REVIEW_INPUTS"
DEFAULT_REVIEW_INPUTS = Path("/app/review-inputs")
"""Where the image bakes the packer's inputs (Dockerfile, ``scripts/fetch-review-inputs.sh``)."""
KB_DIR = "codebase-knowledge"
TAXONOMY_REL = Path("review-corpus/taxonomy/taxonomy.json")
PINS_FILE = "pins.json"
PACK_MANIFEST = "context-pack.manifest.json"
REQUIRED_INPUT_ERROR = "required pack input not used"
_STDERR_TAIL = 2000


class PackInputsMissingError(RuntimeError):
    """A pack input the live review requires is missing; the review must not run without it."""


class PackFailedError(RuntimeError):
    """The packer exited nonzero for another reason; carries its last error line."""


def default_review_inputs() -> Path:
    override = os.environ.get(REVIEW_INPUTS_ENV, "").strip()
    return Path(override) if override else DEFAULT_REVIEW_INPUTS


def _codebase(repo: str) -> str:
    """``owner/name`` -> ``name``, the KB folder the packer looks for (``packer/kb.py``)."""
    return repo.rstrip("/").split("/")[-1]


def pack_input_args(repo: str, root: Path) -> list[str]:
    """The packer flags for the baked inputs; raises :class:`PackInputsMissingError` when absent.

    The KB root and the taxonomy must exist for every repo, because their absence means a
    broken image. A KB folder for the repo is what says the repo is expected to have a KB, so
    ``kb`` is required then and the packer decides whether it is usable: a folder without a
    page section that has a body fails the pack (``pack_inputs_missing``). A repo the KB does
    not cover yet is reviewed without KB sections, and the manifest records ``kb`` as absent.
    """
    kb = root / KB_DIR
    taxonomy = root / TAXONOMY_REL
    if not (kb / ".git").exists():
        raise PackInputsMissingError(f"knowledge base checkout missing at {kb}")
    if not taxonomy.is_file():
        raise PackInputsMissingError(f"taxonomy missing at {taxonomy}")
    args = [
        "--kb-root",
        str(kb),
        "--taxonomy",
        str(taxonomy),
        "--no-corpus",
        "--no-themes",
        "--require",
        "taxonomy",
    ]
    if (kb / _codebase(repo)).is_dir():
        args += ["--require", "kb"]
    return args


def _error_line(stderr: bytes | str | None) -> str:
    text = stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else (stderr or "")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("error:")]
    return (errors or lines or ["packer failed without output"])[-1][:_STDERR_TAIL]


def read_pack_prompt_versions(pack_dir: Path) -> dict[str, str]:
    """Component prompt versions recorded by the packer in ``context-pack.manifest.json``."""
    try:
        manifest = json.loads((pack_dir / PACK_MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    raw = manifest.get("prompt_versions") if isinstance(manifest, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        str(k): str(v)
        for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, str) and k and v
    }


def shard_time_budget(pack_dir: Path, reviewer: str, time_s: int) -> int:
    from neura_review.router.shards import ReviewerShardPolicies
    from neura_review.runner.shards import plan_for

    from neura.reviews.limits import MAX_SHARDS

    extended = min(time_s * 2, 2400)
    if extended <= time_s:
        return time_s
    try:
        manifest = json.loads((pack_dir / PACK_MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return time_s
    if not isinstance(manifest, dict):
        return time_s
    plan = plan_for(manifest, ReviewerShardPolicies().capped(MAX_SHARDS), extended, reviewer)
    if plan is not None and plan.policy.waves(len(plan.shards)) > 1:
        return extended
    return time_s


def read_pack_in_scope_files(pack_dir: Path) -> int | None:
    """Files the reviewer must read: the main manifest's ``scope: review`` files.

    Lockfiles and generated or vendored code are ``scope: excluded``; a rescope already narrowed
    the list. None when the manifest cannot be read.
    """
    try:
        manifest = json.loads((pack_dir / PACK_MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, list):
        return None
    return sum(1 for f in files if isinstance(f, Mapping) and f.get("scope", "review") == "review")


def read_pack_inputs(pack_dir: Path, root: Path) -> dict[str, Any] | None:
    """What a pack used: the manifest's ``inputs`` block plus the image's pinned commits.

    None when the manifest has no ``inputs`` (a packer without input provenance).
    """
    try:
        manifest = json.loads((pack_dir / PACK_MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    inputs = manifest.get("inputs") if isinstance(manifest, dict) else None
    if not isinstance(inputs, dict):
        return None
    try:
        pins = json.loads((root / PINS_FILE).read_text("utf-8"))
    except (OSError, ValueError):
        pins = None
    return {"inputs": inputs, "pins": pins if isinstance(pins, dict) else None}


def _rescope_failed() -> Any:
    from neura.reviews.rebase import ScopeDecision

    return ScopeDecision(applies=False, reason="rescope_failed")


def _default_stack_resolver() -> Any:
    from neura.reviews.stack_policy import default_resolver

    return default_resolver()


NARRATE_CAP = NARRATE_KIND
"""LIVE-CONTRACT A7.1: the launcher capability (``caps`` on ``GET /next``) narrate requests need."""


def sandbox_labels(repo: str, pr_number: int, job_id: str) -> dict[str, str]:
    """Labels every review sandbox carries (the reaper selects on ``neura-review=1``)."""
    slug = repo.lower().replace("/", ".")[:63]
    return {SANDBOX_LABEL: "1", "repo": slug, "pr": str(pr_number), "job": str(job_id)}


def with_session(out: Any) -> Any:
    """The ``RunResult`` of a review, carrying its session archive as ``result.session``.

    ``run_review_with_session`` returns a ``SessionRun`` (result + archive); the review
    handler reads ``RunResult`` fields and records ``result.session`` in the SessionStore.
    A plain ``RunResult`` passes through unchanged.
    """
    result = getattr(out, "result", out)
    archive = getattr(out, "archive", None)
    if archive is not None and getattr(result, "session", None) is None:
        result.session = {
            "reviewer": archive.reviewer,
            "cli_session_id": archive.cli_session_id,
            "archive": archive.data,
            "sha256": archive.sha256,
            "turn": archive.turn,
            "format": archive.format,
        }
    elif archive is None and getattr(out, "error", None):
        log.warning("reviews.session_not_archived", reason=str(out.error)[:200])
    return result


def usage_dict(usage: Any) -> dict[str, Any]:
    """A runner ``Usage`` as the ``review_jobs.usage`` JSON (tokens_in excludes cache reads)."""
    if usage is None:
        return {}
    get = (
        (lambda k: usage.get(k))
        if isinstance(usage, Mapping)
        else (lambda k: getattr(usage, k, None))
    )
    inp, cache_w = get("input_tokens"), get("cache_write_tokens")
    tokens_in = None if inp is None and cache_w is None else (inp or 0) + (cache_w or 0)
    return {
        "tokens_in": tokens_in,
        "tokens_out": get("output_tokens"),
        "cache_read_tokens": get("cache_read_tokens"),
        "turns": get("turns"),
        "cost_usd": get("cost_usd"),
    }


async def read_only_installation_token(installation_id: int, repo: str) -> str:
    """A ``contents: read`` installation token scoped to one repository (about an hour)."""
    return await _installation_token(installation_id, repo, CONTENTS_READ_PERMISSIONS)


async def _installation_token(
    installation_id: int, repo: str, permissions: Mapping[str, str]
) -> str:
    import httpx

    from neura.github.app_auth import load_app_credentials, mint_app_jwt

    app_id, private_key = await load_app_credentials()
    app_jwt = mint_app_jwt(app_id=app_id, private_key=private_key)
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            f"https://api.github.com/app/installations/{installation_id}/access_tokens",
            headers={
                "Authorization": f"Bearer {app_jwt}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={"repositories": [repo.split("/", 1)[1]], "permissions": dict(permissions)},
        )
    response.raise_for_status()
    return str(response.json()["token"])


CONTENTS_READ_PERMISSIONS: Mapping[str, str] = {"contents": "read", "metadata": "read"}
"""Mirrors: ``git fetch`` of the PR's commits. Cannot read pull requests."""
PR_READ_PERMISSIONS: Mapping[str, str] = {"pull_requests": "read", "metadata": "read"}
"""What ``GET /repos/{repo}/pulls/{n}`` needs. ``contents: read`` alone gets 403/404."""


async def pr_read_installation_token(installation_id: int, repo: str) -> str:
    """A ``pull_requests: read`` token for one repository, minted per call.

    Callers: :meth:`RunnerBridge.pr_base_ref` (a PR's base branch when intake has none) and
    ``neura.reviews.intake.github_fetchers`` (the events router's PR and review-comment
    reads). Both use it server side for one request; it is never put in a job, a pack, a
    mirror or a launcher request, so it never reaches a sandbox.
    """
    return await _installation_token(installation_id, repo, PR_READ_PERMISSIONS)


@dataclass(frozen=True)
class BaseRefLookup:
    """The outcome of asking GitHub for a PR's base branch."""

    ref: str | None
    status: int | None = None
    """HTTP status of the pulls request (None when no request completed)."""
    error: str | None = None
    updated_at: datetime | None = None
    """``pull_request.updated_at`` of the answer: orders it against intake's records."""

    def record(self) -> dict[str, Any]:
        return {"base_ref_status": self.status, "base_ref_error": self.error}


async def fetch_base_ref(repo: str, pr_number: int, token: str) -> BaseRefLookup:
    """``pull_request.base.ref`` (the base branch name) from GitHub, with the HTTP status."""
    import httpx

    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(
            f"https://api.github.com/repos/{repo}/pulls/{int(pr_number)}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
    if response.status_code != 200:
        return BaseRefLookup(None, response.status_code, "non_200")
    body = response.json() or {}
    ref = (body.get("base") or {}).get("ref")
    if not isinstance(ref, str) or not ref:
        return BaseRefLookup(None, 200, "no_base_ref")
    return BaseRefLookup(ref, 200, updated_at=_github_time(body.get("updated_at")))


def _github_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@dataclass(frozen=True)
class PreparedReview:
    """A built ``ReviewJob`` plus the scratch directory that holds its inputs."""

    job: Any
    workdir: Path
    reviewer: str
    choice: LiveReviewChoice | None = None
    resumed: bool = False
    policy: Any = None
    """The neura-review ``ReviewPolicy`` the pack was built under (A4), or None."""
    pack_base: str | None = None
    """The base the pack's diff starts from: ``since_sha`` for a follow-up, else the PR base."""
    scope: Any = None
    """The rescope decision (``neura.reviews.rebase.ScopeDecision``) when one was asked for."""
    skip: str | None = None
    """Set when no review should run (a rescope left no file); ``job`` is then None."""
    mirror: Path | None = None
    pack_inputs: dict[str, Any] | None = None
    """The pack manifest's ``inputs`` and the image pins (:func:`read_pack_inputs`)."""

    def cleanup(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)


def _git(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    timeout: int = 600,
) -> None:
    # No background gc or maintenance: git detaches those into their own session, outside
    # procs.run's process group, and nothing would ever reap them.
    procs.run(
        ["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args],
        cwd=cwd,
        env=env,
        timeout=timeout,
    )


def fetch_mirror(
    repo: str,
    token: str,
    dest: Path,
    refs: list[str],
    *,
    url: str | None = None,
    optional_refs: Sequence[str] = (),
) -> Path:
    """Bare mirror of ``repo`` holding ``refs``; the token reaches git only via GIT_ASKPASS.

    ``optional_refs`` (a held review's head, which a force push may have orphaned) are fetched
    one by one after ``refs``; one that cannot be fetched is skipped, never fatal.
    """
    mirror = dest / "mirror.git"
    askpass = dest / "askpass.sh"
    askpass.write_text(
        '#!/bin/sh\ncase "$1" in *sername*) echo x-access-token;; '
        '*) printf %s "$SR_GIT_TOKEN";; esac\n',
        "utf-8",
    )
    askpass.chmod(stat.S_IRWXU)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(dest),
        "GIT_ASKPASS": str(askpass),
        "GIT_TERMINAL_PROMPT": "0",
        "SR_GIT_TOKEN": token,
    }
    _git(["init", "--bare", "-q", str(mirror)], env=env)
    url = url or f"https://github.com/{repo}.git"
    try:
        _git(["fetch", "-q", "--no-tags", url, *refs], cwd=mirror, env=env, timeout=900)
        for ref in optional_refs:
            if ref in refs:
                continue
            try:
                _git(["fetch", "-q", "--no-tags", url, ref], cwd=mirror, env=env, timeout=300)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                log.info("reviews.optional_ref_unavailable", repo=repo, ref=ref)
    finally:
        askpass.unlink(missing_ok=True)
    return mirror


def _has_commit(mirror: Path, sha: str) -> bool:
    from neura.reviews.rebase import has_commit

    return has_commit(mirror, sha)


def pr_in_scope_files(mirror: Path, base_sha: str, head_sha: str) -> int | None:
    """The PR's in-scope files over ``base...head``, whatever narrower pack this round builds.

    The huge-PR route must not depend on a round's narrowing (a follow-up's ``since_sha`` pack
    or a rescope), or rounds of one PR would switch CLI mid-session. Files the packer excludes
    (binary, lockfiles, generated or vendored code) are left out with the packer's own rule.
    None when git or the packer rule fails.
    """
    try:
        from neura_review.packer.pack import exclusion_reason

        out = procs.run(
            ["git", "diff", "--numstat", "-z", "-M", f"{base_sha}...{head_sha}", "--"],
            cwd=mirror,
            timeout=60,
        )
        fields = out.stdout.decode("utf-8", errors="replace").split("\0")
        count, i = 0, 0
        while i < len(fields) and fields[i]:
            added, deleted, path = fields[i].split("\t", 2)
            if not path:  # a rename: the old and new paths follow as their own fields
                path, i = fields[i + 2], i + 3
            else:
                i += 1
            binary = added == "-" and deleted == "-"
            if exclusion_reason(SimpleNamespace(path=path, binary=binary)) is None:
                count += 1
        return count
    except Exception:
        log.warning("reviews.pr_in_scope_files_failed", exc_info=True)
        return None


def _author_commits(
    mirror: Path, base_sha: str, head_sha: str
) -> tuple[list[tuple[str, str]], bool]:
    """Read PR-only non-merge trailers from the existing mirror, capped at 250 commits."""
    out = procs.run(
        [
            "git",
            "log",
            "--no-merges",
            "--max-count=251",
            "-z",
            "--format=%H%x00%B",
            f"{base_sha}..{head_sha}",
            "--",
        ],
        cwd=mirror,
        timeout=30,
    )
    fields = out.stdout.decode("utf-8", errors="replace").split("\0")
    commits = [(fields[i].strip(), fields[i + 1]) for i in range(0, len(fields) - 1, 2)]
    return commits[:250], len(commits) > 250


@dataclass
class RunnerBridge:
    """Builds and runs neura-review jobs for the worker."""

    token_provider: TokenProvider = read_only_installation_token
    base_ref_fetch: BaseRefFetch = fetch_base_ref
    base_ref_token_provider: TokenProvider = pr_read_installation_token
    """Separate from ``token_provider`` (``contents: read``, used for mirrors): reading a
    pull request needs ``pull_requests: read``."""
    scratch_root: Path = field(default_factory=lambda: Path(tempfile.gettempdir()) / "neura-review")
    runner_factory: Callable[[Mapping[str, str]], Any] | None = None
    reviewer_override: str | None = None
    python: str = sys.executable
    review_inputs: Path = field(default_factory=default_review_inputs)
    stack_resolver: Any = field(default_factory=lambda: _default_stack_resolver())
    """Bounded, cached stack resolution (``neura.reviews.stack_policy``)."""

    # ------------------------------------------------------------- review

    async def pr_base_ref(self, installation_id: int, repo: str, pr_number: int) -> BaseRefLookup:
        """The PR's base branch from GitHub; a failure is logged with its HTTP status."""
        import httpx

        try:
            token = await self.base_ref_token_provider(installation_id, repo)
            lookup = await self.base_ref_fetch(repo, pr_number, token)
        except httpx.HTTPStatusError as exc:
            lookup = BaseRefLookup(None, exc.response.status_code, "token_mint_failed")
        except Exception as exc:
            lookup = BaseRefLookup(None, None, type(exc).__name__)
        if lookup.ref is None:
            log.warning(
                "reviews.base_ref_lookup_failed",
                repo=repo,
                pr=pr_number,
                status=lookup.status,
                error=lookup.error,
            )
        return lookup

    async def prepare_review(
        self,
        *,
        job_id: str,
        repo: str,
        pr_number: int,
        base_sha: str,
        head_sha: str,
        installation_id: int,
        mode: str = "full",
        time_s: int = 1200,
        tokens: int | None = None,
        author_agent: str = "unknown",
        resume_session: Mapping[str, Any] | None = None,
        resume_archive: bytes | None = None,
        session_brief: str | None = None,
        policy: Any = None,
        reviewer_pin: ReviewerPin | None = None,
        since_sha: str | None = None,
        extra_refs: Sequence[str] = (),
        scope: Any = None,
    ) -> PreparedReview:
        token = await self.token_provider(installation_id, repo)
        prepared = await asyncio.to_thread(
            self._prepare_sync,
            job_id,
            repo,
            pr_number,
            base_sha,
            head_sha,
            token,
            mode,
            time_s,
            tokens,
            author_agent,
            policy=policy,
            pin=reviewer_pin,
            since_sha=since_sha,
            extra_refs=tuple(extra_refs),
            scope=scope,
        )
        if prepared.skip is not None:
            return prepared
        if session_brief is not None:
            prepared = replace(prepared, job=replace(prepared.job, session_brief=session_brief))
        if mode == "incremental" and resume_session is not None and resume_archive is not None:
            if (
                resume_session.get("reviewer") != prepared.job.reviewer
                or resume_session.get("model") != prepared.job.model
            ):
                log.info(
                    "reviews.model_policy_session_rollover",
                    job_id=job_id,
                    reviewer=prepared.job.reviewer,
                    model=prepared.job.model,
                )
                return prepared
            from neura_review.runner.job import SessionSpec

            try:
                archive_path = prepared.workdir / "resume-session.tar.gz"
                archive_path.write_bytes(resume_archive)
                archive_path.chmod(0o600)
                job = replace(
                    prepared.job,
                    session=SessionSpec(
                        persist=True, id=str(resume_session["cli_session_id"]), resume=True
                    ),
                    turn=int(resume_session["turn"]) + 1,
                    resume_archive=archive_path,
                    resume_archive_sha256=str(resume_session["archive_sha256"]),
                )
                prepared = replace(prepared, job=job, resumed=True)
            except BaseException:
                prepared.cleanup()
                raise
        return prepared

    def _prepare_sync(
        self,
        job_id: str,
        repo: str,
        pr_number: int,
        base_sha: str,
        head_sha: str,
        token: str,
        mode: str,
        time_s: int,
        tokens: int | None,
        author_agent: str,
        *,
        policy: Any = None,
        pin: ReviewerPin | None = None,
        since_sha: str | None = None,
        extra_refs: tuple[str, ...] = (),
        scope: Any = None,
    ) -> PreparedReview:
        from neura_review.runner.job import Budgets, ReviewJob

        from neura.reviews.combine import is_ancestor

        try:  # WP-C's session continuity; absent on a neura-review without it
            from neura_review.runner.session import new_session
        except ImportError:
            new_session = None

        self.scratch_root.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix=f"job-{job_id[:8]}-", dir=self.scratch_root))
        try:
            scope_refs = (scope.prev_base, scope.prev_head) if scope is not None else ()
            extra = [r for r in dict.fromkeys((since_sha, *extra_refs, *scope_refs)) if r]
            input_args = pack_input_args(repo, self.review_inputs)
            mirror = fetch_mirror(
                repo,
                token,
                workdir,
                [head_sha, base_sha],
                **({"optional_refs": extra} if extra else {}),
            )
            pack_base = base_sha
            if since_sha and since_sha != head_sha:
                if _has_commit(mirror, since_sha) and is_ancestor(mirror, since_sha, head_sha):
                    pack_base = since_sha
                else:
                    log.info("reviews.follow_up_not_ancestor", job_id=job_id, since=since_sha)
            decision = None
            if scope is not None:
                from neura.reviews.rebase import decide_scope

                try:
                    decision = decide_scope(mirror, scope, base_sha, head_sha)
                except Exception:
                    # Rescoping only narrows a review: on any failure the review runs unscoped
                    # (a retarget job then ends skipped, retarget_rescope_failed).
                    log.warning(
                        "reviews.rescope_failed", job_id=job_id, step="decide_scope", exc_info=True
                    )
                    decision = _rescope_failed()
                if decision.skip is not None:
                    log.info("reviews.rescope_skip", job_id=job_id, reason=decision.skip)
                    return PreparedReview(
                        job=None,
                        workdir=workdir,
                        reviewer="",
                        scope=decision,
                        skip=decision.skip,
                        mirror=mirror,
                    )
            in_scope_files = pr_in_scope_files(mirror, base_sha, head_sha)
            pack_dir = workdir / "pack"
            argv = [
                self.python,
                "-m",
                "neura_review.packer",
                "pack",
                "--repo",
                repo,
                "--repo-path",
                str(mirror),
                "--base",
                pack_base,
                "--head",
                head_sha,
                *input_args,
                "--out",
                str(pack_dir),
            ]
            if policy is not None:
                argv += ["--policy", str(policy.name)]
            severity_override = (os.environ.get("NEURA_REVIEW_SEVERITY_VERSION") or "").strip()
            if severity_override:
                argv += ["--pin", f"severity={severity_override}"]
            packed = procs.run(
                argv,
                check=False,
                timeout=POLICY_PACKER_TIMEOUT_S if policy is not None else PACKER_TIMEOUT_S,
            )
            if packed.returncode != 0:
                error = _error_line(packed.stderr)
                log.error("reviews.pack_failed", job_id=job_id, repo=repo, error=error)
                if REQUIRED_INPUT_ERROR in error:
                    raise PackInputsMissingError(error)
                raise PackFailedError(error)
            pack_inputs = read_pack_inputs(pack_dir, self.review_inputs)
            if in_scope_files is None and pack_base == base_sha:
                in_scope_files = read_pack_in_scope_files(pack_dir)  # before any rescope
            log.info("reviews.pack_inputs", job_id=job_id, repo=repo, pack_inputs=pack_inputs)
            if decision is not None and decision.applies:
                from neura.reviews.rebase import NO_OWN_CHANGE, restrict_pack

                try:
                    kept = restrict_pack(pack_dir, decision.files, decision.reason)
                except Exception:
                    log.warning(
                        "reviews.rescope_failed", job_id=job_id, step="restrict_pack", exc_info=True
                    )
                    decision, kept = _rescope_failed(), None
                if kept == 0:
                    log.info("reviews.rescope_pack_empty", job_id=job_id)
                    return PreparedReview(
                        job=None,
                        workdir=workdir,
                        reviewer="",
                        scope=decision,
                        skip=NO_OWN_CHANGE,
                        mirror=mirror,
                    )
            commits, truncated = _author_commits(mirror, base_sha, head_sha)
            pin = pin or reviewer_pin(policy)
            # The coarse legacy author_agent hint cannot prove a particular Claude model.
            choice = choose_live_review(
                commits,
                truncated=truncated,
                reviewer_override=pin.agent if pin is not None else self.reviewer_override,
                in_scope_files=in_scope_files,
            )
            if pin is not None:
                choice = replace(
                    choice,
                    model=pin.model,
                    effort=pin.effort,
                    reason="review_policy_pin",
                    policy=f"review-policy:{policy.id}"
                    if policy is not None
                    else "review-policy-pin",
                )
            reviewer = choice.reviewer
            log.info("reviews.live_model_choice", job_id=job_id, **choice.record())
            prompt_versions = read_pack_prompt_versions(pack_dir)
            job = ReviewJob(
                repo=repo,
                pr_number=pr_number,
                base_sha=base_sha,
                head_sha=head_sha,
                pack_dir=pack_dir,
                reviewer=reviewer,
                model=choice.model,
                effort=choice.effort,
                mirror=mirror,
                prompt_versions=prompt_versions,
                budgets=policy.budgets()
                if policy is not None
                else Budgets(time_s=shard_time_budget(pack_dir, reviewer, time_s), tokens=tokens),
                tier="medium",
                mode="full"
                if policy is not None
                else (mode if mode in ("full", "incremental") else "full"),
                # Full reviews and incremental reviews without a usable archive start a session.
                # prepare_review replaces this with the active session when resuming.
                **({"session": new_session(reviewer)} if new_session else {}),
            )
        except BaseException:
            shutil.rmtree(workdir, ignore_errors=True)
            raise
        return PreparedReview(
            job=job,
            workdir=workdir,
            reviewer=reviewer,
            choice=choice,
            policy=policy,
            pack_base=pack_base,
            scope=decision,
            mirror=mirror,
            pack_inputs=pack_inputs,
        )

    def _runner(self, labels: Mapping[str, str]) -> Any:
        if self.runner_factory is not None:
            return self.runner_factory(labels)
        from neura_review.runner.base import PipelineConfig
        from neura_review.runner.daytona import DaytonaRunner, DaytonaSettings

        codex_auth = os.environ.get("REVIEW_CODEX_AUTH_JSON")
        config = PipelineConfig(codex_auth_json=Path(codex_auth) if codex_auth else None)
        settings = DaytonaSettings(
            snapshot=os.environ.get("REVIEW_DAYTONA_SNAPSHOT") or None,
            labels={"app": "neura-review", **labels},
        )
        return DaytonaRunner(config, settings)

    async def run_review(self, prepared: PreparedReview | Any, *, labels: Mapping[str, str]) -> Any:
        """Run one review job in a fresh labelled sandbox; returns the runner's ``RunResult``."""
        job = prepared.job if isinstance(prepared, PreparedReview) else prepared
        runner = self._runner(labels)
        if getattr(job, "persist_session", False):
            from neura_review.runner.session import run_review_with_session

            return with_session(await asyncio.to_thread(run_review_with_session, runner, job))
        return await asyncio.to_thread(runner.run, job)

    # ------------------------------------------------------ WP-C / WP-D seams

    async def run_turn(self, turn: Any, *, labels: Mapping[str, str] | None = None) -> Any:
        try:
            from neura_review.agent import turn as agent_turn  # type: ignore[import-not-found]
        except ImportError as exc:
            raise NotImplementedError("neura_review.agent.turn is not installed") from exc
        return await asyncio.to_thread(agent_turn.run, turn)

    async def run_recheck(
        self,
        request: Any,
        *,
        labels: Mapping[str, str] | None = None,
        installation_id: int | None = None,
    ) -> Any:
        """Verify findings at a new head (WP-D). ``request`` is a ``RecheckRequest`` or the
        ``recheck_spec`` mapping; a mapping gets a fresh read-only mirror (like a review) and is
        built into the request here, then removed afterwards."""
        workdir: Path | None = None
        if isinstance(request, Mapping):
            if installation_id is None:
                raise ValueError("a recheck spec needs installation_id to clone the repository")
            token = await self.token_provider(installation_id, str(request["repo"]))
            request, workdir = await asyncio.to_thread(self._recheck_request, dict(request), token)
        try:
            labels = labels or sandbox_labels(
                request.repo, request.pr_number, str(request.job_id or "recheck")
            )
            return await self._execute_recheck(request, labels)
        finally:
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)

    def _recheck_request(self, spec: dict[str, Any], token: str) -> tuple[Any, Path]:
        from neura_review.recheck.job import RecheckRequest

        self.scratch_root.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix="recheck-", dir=self.scratch_root))
        try:
            refs = [
                r
                for r in (spec["head_sha"], spec.get("base_sha"), spec.get("previous_head_sha"))
                if r
            ]
            mirror = fetch_mirror(str(spec["repo"]), token, workdir, list(dict.fromkeys(refs)))
            return RecheckRequest.from_mapping({**spec, "mirror": str(mirror)}), workdir
        except BaseException:
            shutil.rmtree(workdir, ignore_errors=True)
            raise

    async def _execute_recheck(self, request: Any, labels: Mapping[str, str]) -> Any:
        runner = self._runner(labels)
        return await asyncio.to_thread(runner.run_recheck, request)

    async def run_narrate(
        self,
        spec: Mapping[str, Any],
        *,
        installation_id: int,
        labels: Mapping[str, str] | None = None,
    ) -> Any:
        """Write the narrative of one reviewed head (LIVE-CONTRACT A7.1); returns a NarrateResult.

        ``spec`` carries repo, pr_number, base_sha, head_sha, run_id, job_id, agent, model, effort,
        title, description and findings. A fresh read-only mirror is cloned only to build the
        small narrate pack (``neura_review.packer.narrate``); the mirror never travels, and
        both are removed afterwards.
        """
        token = await self.token_provider(installation_id, str(spec["repo"]))
        request, workdir = await asyncio.to_thread(self._narrate_request, dict(spec), token)
        try:
            labels = labels or sandbox_labels(
                request.repo, request.pr_number, str(request.job_id or "narrate")
            )
            return await self._execute_narrate(request, labels)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _narrate_request(self, spec: dict[str, Any], token: str) -> tuple[Any, Path]:
        from neura_review.packer.narrate import build_narrate_pack
        from neura_review.runner.job import NarrateRequest

        self.scratch_root.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix="narrate-", dir=self.scratch_root))
        try:
            mirror = fetch_mirror(
                str(spec["repo"]),
                token,
                workdir,
                list(dict.fromkeys([spec["head_sha"], spec["base_sha"]])),
            )
            pack = build_narrate_pack(
                mirror,
                workdir / "pack",
                base=str(spec["base_sha"]),
                head=str(spec["head_sha"]),
                repo=str(spec["repo"]),
                pr_number=int(spec["pr_number"]),
                title=str(spec.get("title") or ""),
                description=spec.get("description"),
                findings=list(spec.get("findings") or ()),
            )
            shutil.rmtree(mirror, ignore_errors=True)
            request = NarrateRequest(
                repo=str(spec["repo"]),
                pr_number=int(spec["pr_number"]),
                base_sha=pack.base_sha,
                head_sha=pack.head_sha,
                run_id=str(spec["run_id"]),
                pack_dir=pack.path,
                agent=spec["agent"],
                model=str(spec["model"]),
                effort=str(spec.get("effort") or "low"),
                job_id=str(spec["job_id"]) if spec.get("job_id") else None,
            )
            return request, workdir
        except BaseException:
            shutil.rmtree(workdir, ignore_errors=True)
            raise

    async def _execute_narrate(self, request: Any, labels: Mapping[str, str]) -> Any:
        runner = self._runner(labels)
        return await asyncio.to_thread(runner.run_narrate, request)

    async def supports_capability(self, cap: str) -> bool:
        """Whether runs can use ``cap``. In-process runs use the installed neura-review."""
        if cap != NARRATE_CAP:
            return False
        try:
            from neura_review.runner.daytona import DaytonaRunner
        except ImportError:
            return False
        return hasattr(DaytonaRunner, "run_narrate")


# ------------------------------------------------------------------ remote runner (A1)


def _env_seconds(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        return default
    return value if value > 0 else default


def _narrator_label(request: Any) -> str:
    """``agent/model`` of a narrate request, kept in its launcher row's labels."""
    return f"{getattr(request, 'agent', '')}/{getattr(request, 'model', '')}"


def _same_narrator(row: Mapping[str, Any], narrator: str) -> bool:
    """Whether a job's existing narrate row ran ``narrator``. Rows from before the label are
    Claude Sonnet narrations (the only narrator then)."""
    from neura.db.repositories.review_launcher_repo import LEGACY_NARRATOR

    labels = row.get("labels") if isinstance(row.get("labels"), Mapping) else {}
    return str(labels.get("narrator") or LEGACY_NARRATOR) == narrator


Codec = Callable[[Any], dict[str, Any]]
Decoder = Callable[[Mapping[str, Any], Path], Any]


class LauncherRequestError(RuntimeError):
    """The host launcher reported a failure, or never answered in time."""


def _wire_codec() -> tuple[Codec, Decoder]:
    from neura_review.launcher import wire

    return wire.encode, wire.decode


@dataclass
class RemoteRunnerBridge(RunnerBridge):
    """``RunnerBridge`` whose runs execute on the host launcher (LIVE-CONTRACT A1).

    The app sandbox has no Daytona key: preparation (mirror, pack, reviewer
    choice) still happens here, then the prepared job is encoded with
    ``neura_review.launcher.wire`` into a ``review_launcher_requests`` row and
    this waits for ``sr-launcher`` to post the result. A cancelled wait (job
    cancelled, worker stopping) asks the launcher to stop too.
    """

    launcher_repo: Any = None
    poll_s: float = 2.0
    queue_grace_s: float = field(
        default_factory=lambda: float(_env_seconds("REVIEW_LAUNCHER_QUEUE_GRACE_S", 1800))
    )
    """Longest wait for the launcher to claim a request (it waits behind other jobs)."""
    run_grace_s: float = field(
        default_factory=lambda: float(_env_seconds("REVIEW_LAUNCHER_RUN_GRACE_S", 1800))
    )
    """Beyond ``budgets.time_s`` once claimed: sandbox create (up to 900 s with retries),
    upload, download, delete. As generous as the old single ``time_s + 1800`` deadline."""
    codec: tuple[Codec, Decoder] | None = None

    def _codec(self) -> tuple[Codec, Decoder]:
        return self.codec or _wire_codec()

    async def _attach_or_create(
        self,
        kind: str,
        obj: Any,
        *,
        repo: str,
        pr_number: int,
        labels: Mapping[str, str],
        job_uuid: str | None,
    ) -> dict[str, Any]:
        """Reattach to this job's live (or finished, unread) request, else create one."""
        finder = getattr(self.launcher_repo, "find_for_job", None)
        narrator = _narrator_label(obj) if kind == NARRATE_KIND else None
        if job_uuid and callable(finder):
            try:
                existing = await (
                    finder(job_uuid, kind, narrator=narrator)
                    if narrator is not None
                    else finder(job_uuid, kind)
                )
            except Exception:
                log.warning("reviews.launcher_reattach_failed", job=job_uuid, exc_info=True)
                existing = None
            if existing and narrator is not None and not _same_narrator(existing, narrator):
                # A7.1 fallback: never reattach a narrator to another narrator's request (its
                # stored result is the failure the fallback exists for). The repository already
                # filters on the label; this keeps the rule for any finder that does not.
                existing = None
            if existing:
                log.info(
                    "reviews.launcher_reattached",
                    request=str(existing["id"]),
                    kind=kind,
                    status=existing.get("status"),
                )
                return existing
        from neura.reviews.wire_mirror import SHALLOW_MIRROR_CAP, encode_for_wire

        encode, _ = self._codec()
        # A5: listed repositories ship a shallow mirror, only to a launcher that advertised it;
        # everything Neura reads keeps the full mirror.
        caps = await self._launcher_caps()
        payload, shallow = await asyncio.to_thread(
            encode_for_wire, encode, kind, obj, repo, launcher_caps=caps
        )
        row_labels = {k: str(v) for k, v in labels.items() if k in ("repo", "pr", "job")}
        if shallow:
            row_labels["requires"] = SHALLOW_MIRROR_CAP
        if kind == NARRATE_KIND:
            # A7.1: only a launcher that advertised ``narrate`` may claim it. A narrate request
            # carries no mirror, so it never also needs ``shallow-mirror``.
            row_labels["requires"] = NARRATE_CAP
            row_labels["narrator"] = str(narrator)
        return await self.launcher_repo.create(
            kind=kind,
            repo=repo,
            pr_number=pr_number,
            payload=payload,
            labels=row_labels,
            job_id=job_uuid,
        )

    async def supports_capability(self, cap: str) -> bool:
        """Whether a recently seen launcher advertised ``cap`` (``caps`` on ``GET /next``)."""
        return cap in (await self._launcher_caps() or [])

    async def _launcher_caps(self) -> list[str] | None:
        """Capabilities of the launchers seen recently (A5), or None when none is (full mirror)."""
        reader = getattr(self.launcher_repo, "latest_launcher_caps", None)
        if not callable(reader):
            return None
        try:
            return await reader()
        except Exception:
            log.warning("reviews.launcher_caps_unknown", exc_info=True)
            return None

    async def _remote(
        self, kind: str, obj: Any, *, repo: str, pr_number: int, labels: Mapping[str, str]
    ) -> Any:
        if self.launcher_repo is None:
            raise RuntimeError("RemoteRunnerBridge needs a launcher_repo")
        _, decode = self._codec()
        job_id = labels.get("job")
        try:
            job_uuid = str(uuid.UUID(str(job_id))) if job_id else None
        except ValueError:
            job_uuid = None
        row = await self._attach_or_create(
            kind, obj, repo=repo, pr_number=pr_number, labels=labels, job_uuid=job_uuid
        )
        rid = str(row["id"])
        budget = getattr(getattr(obj, "budgets", None), "time_s", None)
        if budget is None:
            budget = getattr(getattr(getattr(obj, "job", None), "budgets", None), "time_s", 1200)
        loop = asyncio.get_running_loop()
        # Two deadlines: the queue wait (pending) and the run itself (from the first time this
        # wait sees the request claimed), so a long queue never eats an hour-long run's budget.
        queue_deadline = loop.time() + float(self.queue_grace_s)
        run_deadline: float | None = None
        log.info("reviews.launcher_requested", request=rid, kind=kind, repo=repo, pr=pr_number)
        try:
            while True:
                current = await self.launcher_repo.get(rid)
                status = (current or {}).get("status")
                if status == "succeeded":
                    break
                if status in ("failed", "cancelled"):
                    raise LauncherRequestError(
                        f"launcher {status}: {(current or {}).get('status_reason') or 'unknown'}"
                    )
                now = loop.time()
                if status == "claimed" and run_deadline is None:
                    run_deadline = now + float(budget) + float(self.run_grace_s)
                expired = now > run_deadline if run_deadline is not None else now > queue_deadline
                if expired:
                    await self.launcher_repo.request_cancel(rid)
                    raise LauncherRequestError(
                        "launcher_timeout" if run_deadline is not None else "launcher_queue_timeout"
                    )
                await asyncio.sleep(self.poll_s)
        except asyncio.CancelledError:
            await self.launcher_repo.request_cancel(rid)
            raise
        work = Path(tempfile.mkdtemp(prefix="launcher-result-", dir=self._scratch()))
        try:
            return await asyncio.to_thread(decode, current["result"], work)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _scratch(self) -> Path:
        self.scratch_root.mkdir(parents=True, exist_ok=True)
        return self.scratch_root

    async def run_review(self, prepared: PreparedReview | Any, *, labels: Mapping[str, str]) -> Any:
        job = prepared.job if isinstance(prepared, PreparedReview) else prepared
        out = await self._remote(
            "review", job, repo=job.repo, pr_number=job.pr_number, labels=labels
        )
        return with_session(out)

    async def run_turn(self, turn: Any, *, labels: Mapping[str, str] | None = None) -> Any:
        job = turn.job
        return await self._remote(
            "reply", turn, repo=job.repo, pr_number=job.pr_number, labels=labels or turn.labels
        )

    async def _execute_recheck(self, request: Any, labels: Mapping[str, str]) -> Any:
        return await self._remote(
            "recheck", request, repo=request.repo, pr_number=request.pr_number, labels=labels
        )

    async def _execute_narrate(self, request: Any, labels: Mapping[str, str]) -> Any:
        return await self._remote(
            NARRATE_KIND, request, repo=request.repo, pr_number=request.pr_number, labels=labels
        )
