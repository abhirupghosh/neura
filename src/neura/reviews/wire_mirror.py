"""The mirror a launcher request carries: a shallow copy for large repositories (A5).

neura-review LIVE-CONTRACT Amendment A5. Neura fetches the full history of a PR's head and
base, and the packer (fix log included), the PR-commit trailer read, the follow-up ancestry check
and the reply head delta all read that full mirror. Only the copy encoded into a
``review_launcher_requests`` row is trimmed: ``neura_review.launcher.wire`` caps one encoded
``Path`` at 256 MiB compressed, and neura-frontend's full mirror (362 to 377 MiB, mostly a
build cache committed and deleted on 2026-08-29) never fits, so every frontend review, reply and
recheck failed with ``WireError``.

``encode_for_wire`` swaps the job's ``mirror`` for ``trim_mirror``'s shallow copy just before
encoding, encodes, and deletes the copy (the payload holds it). The copy keeps the head, the base,
their merge base and, for a recheck, the previous head, with up to 200 first-parent commits of
history before the merge base, within a 128 MiB budget. Any failure to trim ships the full mirror,
which is exactly the behaviour before this module.

Per-repository switch: ``REVIEW_TRIM_MIRROR_REPOS``, a comma-separated list of ``owner/name``
(case-insensitive). Unset means neura-frontend only; an empty value turns trimming off.

Capability gate (A5): a shallow mirror goes only to a launcher that builds a whole bundle from
one (``build_replay_bundle`` fetching with ``--update-shallow``). Such a launcher sends
``caps=shallow-mirror`` on every ``GET /next`` poll; the endpoint upserts it into
``review_launcher_presence`` (migration 096) and heartbeats refresh ``last_seen_at``.
``RemoteRunnerBridge`` reads the capabilities of every launcher seen in the last 120 seconds
(``ReviewLauncherRepository.latest_launcher_caps``) and passes them here: without
``shallow-mirror`` (none seen, or none capable) the full mirror is shipped (logged with reason
``launcher_lacks_shallow_mirror``). A request that does carry a shallow mirror is labelled
``requires: shallow-mirror``, and ``GET /next`` hands it only to a launcher that advertised the
capability, so a launcher rolled back afterwards never runs it.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger(__name__)

SHALLOW_MIRROR_CAP = "shallow-mirror"
WIRE_CAP_BYTES = 256 * 1024 * 1024
"""``neura_review.launcher.wire.MAX_FILE_BYTES``: one encoded ``Path``, compressed."""
NEAR_CAP_BYTES = int(WIRE_CAP_BYTES * 0.9)
TRIM_REPOS_ENV = "REVIEW_TRIM_MIRROR_REPOS"
DEFAULT_TRIM_REPOS: tuple[str, ...] = ("abhirupghosh/neura-frontend",)
WIRE_MIRROR_DIR = "wire-mirror.git"


def trim_repos(env: Mapping[str, str] | None = None) -> frozenset[str]:
    """Lower-cased ``owner/name`` of the repositories whose wire mirror is trimmed."""
    env = os.environ if env is None else env
    raw = env.get(TRIM_REPOS_ENV)
    names: Iterable[str] = DEFAULT_TRIM_REPOS if raw is None else raw.split(",")
    return frozenset(n.strip().lower() for n in names if n.strip())


def trim_enabled(repo: str, env: Mapping[str, str] | None = None) -> bool:
    return repo.strip().lower() in trim_repos(env)


def _mirror_holder(obj: Any) -> tuple[Any, Callable[[Any], Any]] | None:
    """The object carrying ``mirror`` (the job itself, or a reply turn's ``job``) and a rebuild."""
    if getattr(obj, "mirror", None) is not None:
        return obj, lambda holder: holder
    job = getattr(obj, "job", None)
    if job is not None and getattr(job, "mirror", None) is not None:
        return job, lambda holder: dataclasses.replace(obj, job=holder)
    return None


def _tips(holder: Any) -> tuple[str, str, tuple[str, ...]]:
    base = str(getattr(holder, "base_sha", "") or "")
    head = str(getattr(holder, "head_sha", "") or "")
    extra = tuple(
        str(sha)
        for sha in (getattr(holder, "previous_head_sha", None),)
        if sha and str(sha) not in (base, head)
    )
    return base, head, extra


def trimmed_object(
    kind: str, obj: Any, repo: str, *, launcher_caps: Collection[str] | None = None
) -> tuple[Any, Path | None]:
    """``obj`` with its mirror replaced by a shallow copy, and the copy to delete after encoding.

    Returns ``(obj, None)`` unchanged when the repository is not listed, the object has no
    mirror, the launcher did not advertise ``shallow-mirror`` (``launcher_caps``), the pinned
    neura-review has no ``mirror_trim``, or trimming fails in any way (all logged).
    """
    if not trim_enabled(repo):
        return obj, None
    found = _mirror_holder(obj)
    if found is None:
        return obj, None
    if SHALLOW_MIRROR_CAP not in (launcher_caps or ()):
        log.info(
            "reviews.wire_mirror",
            repo=repo,
            kind=kind,
            trimmed=False,
            keep="full",
            reason="launcher_lacks_shallow_mirror",
            launcher_caps=sorted(launcher_caps) if launcher_caps is not None else None,
        )
        return obj, None
    holder, rebuild = found
    full = Path(holder.mirror)
    base, head, extra = _tips(holder)
    dest = full.parent / WIRE_MIRROR_DIR
    try:
        from neura_review.runner.mirror_trim import trim_mirror

        result = trim_mirror(full, dest, base=base, head=head, extra_tips=extra)
    except Exception as exc:  # noqa: BLE001 - any failure ships the full mirror, as before A5
        shutil.rmtree(dest, ignore_errors=True)
        log.warning(
            "reviews.wire_mirror_trim_failed",
            repo=repo,
            kind=kind,
            error=type(exc).__name__,
            detail=str(exc)[:300],
        )
        return obj, None
    record = result.record()
    near_cap = result.bytes >= NEAR_CAP_BYTES
    loud = near_cap or result.reason == "over_budget" or result.reason.startswith("error")
    (log.warning if loud else log.info)(
        "reviews.wire_mirror",
        repo=repo,
        kind=kind,
        near_wire_cap=near_cap,
        wire_cap_bytes=WIRE_CAP_BYTES,
        **record,
    )
    if not result.trimmed:
        return obj, None
    return rebuild(dataclasses.replace(holder, mirror=result.path)), result.path


def encode_for_wire(
    encode: Callable[[Any], Any],
    kind: str,
    obj: Any,
    repo: str,
    *,
    launcher_caps: Collection[str] | None = None,
) -> tuple[Any, bool]:
    """``(encode(obj), shallow)``: a trimmed mirror for listed repositories and a capable launcher.

    ``shallow`` says the payload carries a shallow mirror; the caller labels the request
    ``requires: shallow-mirror``. The copy is removed after encoding, whatever happens.
    """
    wire_obj, copy = trimmed_object(kind, obj, repo, launcher_caps=launcher_caps)
    try:
        return encode(wire_obj), copy is not None
    finally:
        if copy is not None:
            shutil.rmtree(copy, ignore_errors=True)


__all__ = [
    "DEFAULT_TRIM_REPOS",
    "SHALLOW_MIRROR_CAP",
    "TRIM_REPOS_ENV",
    "encode_for_wire",
    "trim_enabled",
    "trim_repos",
    "trimmed_object",
]
