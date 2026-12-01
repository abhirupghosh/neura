"""Retargets and rebases of a reviewed PR (stacked PRs, owner decision 3 of 2026-11-16).

A stacked child PR is reviewed on its own layer: its base is the parent's branch, so its diff is
``parent...child``. When the parent merges, GitHub retargets the child to the parent's base
(``pull_request.edited`` with ``changes.base``) and the author usually rebases the child onto
it (``pull_request.synchronize``). This module decides, with git alone, what the next review of
the child must look at:

* **When it applies.** A retarget review job always; an incremental review when its history
  was rewritten (the previous reviewed head is not an ancestor of the new head) or its merge
  base moved. A plain push on top of the same merge base is narrowed the same way (delta-only
  rounds, neura-review LIVE-CONTRACT A9) unless ``REVIEW_DELTA_ROUNDS`` is off.
* **A partial earlier review.** After a review that ended ``degraded`` / ``coverage_failed``, a
  plain push is still narrowed, and the files that review's coverage marks ``failed`` join the
  scope; a rebase or base move after it is not narrowed (``BASELINE_DEGRADED``).
* **Which files.** A file is reviewed again only when its PR diff changed compared with the
  previous review: the ``+``/``-`` lines of ``git diff <merge-base> <head>`` for that file
  differ (hunk headers and context ignored, so a clean replay onto a new base is unchanged),
  unless the change is entirely the merged parent's: the child's version of the file is the same
  as at the previous review, and the parent's version of it (the previous base) is now what the
  new base holds. Squash, merge-commit and rebase merges of the parent all satisfy that, so a
  retarget or rebase that only brings the parent in reviews nothing.
* **No review.** When no file is left the job ends ``skipped`` / ``no_own_change``.
* **The pack.** Every manifest of the pack (an ensemble policy's pass packs included) lists only
  those files. The "Review scope" note in front of the pack text is behind
  ``REVIEW_RESCOPE_NOTE`` (default off): it is unmeasured prompt text, to be measured as a
  neura-review ``-draft`` prompt in a HILLCLIMB cycle first. Any failure while rescoping
  falls back to the unscoped review (``reviews.rescope_failed``).
* **Already reviewed code.** :func:`filter_findings` drops findings of the scoped review that
  sit outside the scoped files, or on lines that were already at the previous head outside the
  child's previous diff (base or merged-parent code). They are never raised again.
* **Open findings.** :func:`reanchor_rows` shifts the stored anchors of open findings from the
  previous head to the new one with :func:`neura.reviews.combine.shift_span` (the same
  re-anchoring the staging rollout uses), which works whether or not the old head is an
  ancestor of the new one: ``git diff old new`` compares trees.

Nothing here talks to GitHub or the database.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from neura.reviews.combine import (
    FileReader,
    append_note,
    git_delta,
    git_reader,
    is_ancestor,
    shift_span,
)
from neura.reviews.fingerprint import normalize_code

log = structlog.get_logger(__name__)

RETARGET_SUFFIX = ":retarget"
"""``review_jobs.dedupe_key`` suffix of the review job a base change enqueues."""
NO_OWN_CHANGE = "no_own_change"
PUSH = "push"
"""The scope reason of a plain push: new commits on the previous head, merge base unchanged."""
BASELINE_DEGRADED = "rescope_baseline_degraded"
"""The previous review did not cover the whole PR (degraded, failed, or no coverage stored):
the next review is not narrowed, so the files it missed get covered."""
OPEN_STATUSES = frozenset({"open", "disputed", "defended"})
NOOP_SKIPS = frozenset(
    {
        NO_OWN_CHANGE,
        "retarget_previous_state_unavailable",
        "retarget_no_merge_base",
        "retarget_rescope_failed",
        "retarget_undecided",
    }
)
"""Skips after which the PR's earlier review still holds: a retarget job reaches these only
after it found a completed review to compare with. Without one (``retarget_no_previous_review``,
or a base it could not read) the status reaction is left to the failure path."""
MAX_SCOPE_LISTED = 200
_OFF = frozenset({"off", "0", "false", "no", "disabled"})
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_GIT_ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "HOME": "/nonexistent"}


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """``REVIEW_RETARGET`` (default on): handle base changes and rebases as described above."""
    env = os.environ if env is None else env
    return env.get("REVIEW_RETARGET", "on").strip().lower() not in _OFF


def delta_rounds_enabled(env: Mapping[str, str] | None = None) -> bool:
    """``REVIEW_DELTA_ROUNDS`` (default on): narrow a plain push's incremental review to the files
    whose PR diff changed since the previous reviewed head (LIVE-CONTRACT A9). ``off`` restores
    full incremental rounds; ``REVIEW_RETARGET=off`` turns off every narrowing, this one too."""
    env = os.environ if env is None else env
    return env.get("REVIEW_DELTA_ROUNDS", "on").strip().lower() not in _OFF


def missed_files(status: str | None, doc: Mapping[str, Any] | None) -> tuple[str, ...] | None:
    """The files a partial earlier review left unreviewed, or None when a push may not narrow
    from it.

    Only a ``degraded`` run whose ``status_reason`` is ``coverage_failed`` qualifies: it finished
    and its coverage says which files it did not review (``failed``, for example files over the
    shard ceiling). Any other degraded or failed run leaves the next review unscoped. A file the
    coverage does not list at all is not trusted either: :func:`decide_scope` narrows only when
    the coverage (:func:`coverage_paths`) lists every file of the previous PR diff.
    """
    if status != "degraded" or not isinstance(doc, Mapping):
        return None
    if doc.get("status_reason") != "coverage_failed":
        return None
    failed = {
        str(c["path"])
        for c in doc.get("coverage") or []
        if isinstance(c, Mapping) and c.get("status") == "failed" and c.get("path")
    }
    return tuple(sorted(failed)) or None


def coverage_paths(doc: Mapping[str, Any] | None) -> frozenset[str]:
    """Every path a review document's coverage lists, whatever its status."""
    if not isinstance(doc, Mapping):
        return frozenset()
    return frozenset(
        str(c["path"])
        for c in doc.get("coverage") or []
        if isinstance(c, Mapping) and c.get("path")
    )


def is_noop_skip(status: str | None, reason: str | None) -> bool:
    """A review job that ended without reviewing because nothing of the PR's own changed.

    The PR stays reviewed (its earlier review still holds), so its status reaction keeps the
    completed state instead of the failed one.
    """
    return status == "skipped" and reason in NOOP_SKIPS


def is_retarget_job(job: Mapping[str, Any]) -> bool:
    return str(job.get("dedupe_key") or "").endswith(RETARGET_SUFFIX)


def retarget_dedupe_key(repo: str, pr_number: int, head_sha: str, base_sha: str) -> str:
    return f"review:{repo}#{pr_number}@{head_sha}:{base_sha[:12]}{RETARGET_SUFFIX}"


@dataclass(frozen=True)
class ScopeRequest:
    """The previous review: the base its document was made against and its head."""

    prev_base: str
    prev_head: str
    force: bool = False
    """A retarget job: decide the scope even when the history looks linear."""
    delta: bool = False
    """Narrow a plain push too (delta-only rounds, :func:`delta_rounds_enabled`)."""
    missed: tuple[str, ...] | None = None
    """Set when the previous review was partial (:func:`missed_files`): only a plain push narrows
    from it, and these files join its scope."""
    covered: frozenset[str] = field(default_factory=frozenset, compare=False)
    """With ``missed``: every path the partial review's coverage lists. A file of the previous
    PR diff missing from it (a self-check failure) leaves the review unscoped."""
    previous: Mapping[str, Any] | None = field(default=None, compare=False, repr=False)
    """The previous review document: its open findings outside the scope are carried forward."""
    previous_run_id: str | None = field(default=None, compare=False)
    """The stored run of that review (a restack record copies its ``posted_at``)."""


@dataclass(frozen=True)
class ScopeDecision:
    applies: bool
    """False: today's review (a plain push, or the previous state could not be read)."""
    reason: str = ""
    files: tuple[str, ...] = ()
    skip: str | None = None
    ancestor: bool = True
    prev_head: str = ""
    prev_lines: Mapping[str, frozenset[int]] = field(default_factory=dict)
    """The child's own changed lines at the previous head (``+`` side of its previous diff)."""
    base: str = ""
    """The new base: code of the PR diff that sits unchanged on it came from the base branch
    (a merged parent's included); code that does not (an unmerged parent's, after a retarget
    onto a branch without it) is new to this PR and keeps its findings."""
    missed: tuple[str, ...] = ()
    """Files in scope because a partial earlier review did not review them."""

    def record(self) -> dict[str, Any]:
        out = {
            "applies": self.applies,
            "reason": self.reason,
            "files": list(self.files[:MAX_SCOPE_LISTED]),
            "files_count": len(self.files),
            "skip": self.skip,
            "ancestor": self.ancestor,
        }
        if self.missed:
            out["missed_count"] = len(self.missed)
        return out


# ----------------------------------------------------------------- git (blocking)


def _git(mirror: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - fixed argv, object ids from stored runs
        ["git", "-c", "core.quotepath=off", *args],
        cwd=mirror,
        check=check,
        capture_output=True,
        timeout=180,
        env=_GIT_ENV,
    )


def has_commit(mirror: Path, sha: str) -> bool:
    return _git(mirror, "cat-file", "-e", f"{sha}^{{commit}}", check=False).returncode == 0


def merge_base(mirror: Path, a: str, b: str) -> str | None:
    r = _git(mirror, "merge-base", a, b, check=False)
    out = r.stdout.decode().strip()
    return out or None


@dataclass
class FilePatch:
    lines: list[str] = field(default_factory=list)
    binary: bool = False

    def signature(self) -> tuple[bool, tuple[str, ...]]:
        return self.binary, tuple(self.lines)


def parse_patches(text: str) -> dict[str, FilePatch]:
    """Per-file ``+``/``-`` lines of ``git diff -U0`` (headers and hunk positions dropped).

    Keyed by the new path, or the old one for a deleted file.
    """
    out: dict[str, FilePatch] = {}
    current: FilePatch | None = None
    old_path: str | None = None
    in_header = False
    for line in text.splitlines():
        if line.startswith("diff --git "):
            current, old_path, in_header = FilePatch(), None, True
            continue
        if current is None:
            continue
        if line.startswith("@@"):
            in_header = False  # a removed "-- x" or added "++ x" line is content from here on
            continue
        if not in_header:
            if line.startswith(("+", "-")):
                current.lines.append(line)
            continue
        if line.startswith("--- "):
            name = line[4:].rstrip("\t")  # git appends a TAB to a name with a space
            old_path = None if name == "/dev/null" else name.removeprefix("a/")
            if old_path is not None:
                out[old_path] = current
        elif line.startswith("+++ "):
            name = line[4:].rstrip("\t")  # git appends a TAB to a name with a space
            if name != "/dev/null":
                new_path = name.removeprefix("b/")
                if old_path is not None and old_path != new_path:
                    out.pop(old_path, None)
                out[new_path] = current
        elif line.startswith("Binary files "):
            current.binary = True
            # ``Binary files a/x and b/y differ``: no ---/+++ lines follow.
            m = re.match(r"^Binary files (?:a/)?(.+?) and (?:b/)?(.+?) differ$", line)
            if m:
                path = m.group(2) if m.group(2) != "/dev/null" else m.group(1)
                out[path] = current
    return out


def file_patches(mirror: Path, old: str, new: str) -> dict[str, FilePatch]:
    out = _git(mirror, "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", old, new, "--")
    return parse_patches(out.stdout.decode("utf-8", errors="replace"))


def added_lines(mirror: Path, old: str, new: str) -> dict[str, frozenset[int]]:
    """Lines at ``new`` that ``git diff -U0 old new`` adds or changes, per new path."""
    out = _git(mirror, "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", old, new, "--")
    lines: dict[str, set[int]] = {}
    path: str | None = None
    in_header = False
    for line in out.stdout.decode("utf-8", errors="replace").splitlines():
        if line.startswith("diff --git "):
            path, in_header = None, True
            continue
        if in_header and line.startswith("+++ "):
            path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
            continue
        m = _HUNK.match(line)
        if m:
            in_header = False
        if m and path:
            start, count = int(m.group(1)), int(m.group(2) or "1")
            if count:
                lines.setdefault(path, set()).update(range(start, start + count))
    return {p: frozenset(v) for p, v in lines.items()}


def blob_ids(mirror: Path, rev: str, paths: Sequence[str]) -> dict[str, str]:
    """``path -> "<mode> <blob id>"`` at ``rev`` (absent paths are missing from the result)."""
    if not paths:
        return {}
    out: dict[str, str] = {}
    chunk = 200
    for i in range(0, len(paths), chunk):
        r = _git(mirror, "ls-tree", "-z", "--full-tree", rev, "--", *paths[i : i + chunk])
        for entry in r.stdout.decode("utf-8", errors="replace").split("\0"):
            meta, sep, path = entry.partition("\t")
            if sep:
                parts = meta.split()
                if len(parts) == 3:
                    out[path] = (
                        f"{parts[0]} {parts[2]}"  # mode and blob: an exec-bit flip is a change
                    )
    return out


def decide_scope(mirror: Path, req: ScopeRequest, base: str, head: str) -> ScopeDecision:
    """Which files the review of ``base...head`` must look at again (see the module docstring)."""
    for sha in (req.prev_base, req.prev_head, base, head):
        if not has_commit(mirror, sha):
            log.info("reviews.rescope_commit_missing", sha=sha)
            return ScopeDecision(applies=False, reason="previous_state_unavailable")
    mb_prev = merge_base(mirror, req.prev_base, req.prev_head)
    mb_new = merge_base(mirror, base, head)
    if mb_prev is None or mb_new is None:
        return ScopeDecision(applies=False, reason="no_merge_base")
    ancestor = req.prev_head == head or is_ancestor(mirror, req.prev_head, head)
    if req.force:
        reason = "retarget"
    elif not ancestor:
        reason = "rebased"
    elif mb_prev != mb_new:
        reason = "base_moved"
    elif req.delta and req.prev_head != head:
        reason = PUSH
    else:
        return ScopeDecision(applies=False, reason="linear_push", ancestor=True)
    if req.missed is not None and reason != PUSH:
        # A partial earlier review: only a plain push may narrow from it (LIVE-CONTRACT A9.3).
        return ScopeDecision(applies=False, reason=BASELINE_DEGRADED, ancestor=ancestor)

    before = file_patches(mirror, mb_prev, req.prev_head)
    if req.missed is not None and set(before) - req.covered:
        # The partial review did not account for every file (a narrowed round, or a model that
        # left files out of its coverage): nothing says those were reviewed.
        log.info("reviews.rescope_partial_uncovered", uncovered=len(set(before) - req.covered))
        return ScopeDecision(applies=False, reason=BASELINE_DEGRADED, ancestor=ancestor)
    after = file_patches(mirror, mb_new, head)
    if reason == PUSH:
        # Same merge base: a file needs review again exactly when its content at the new head
        # differs from the previous head. Comparing +/- line signatures instead would miss an
        # identical edit moved to another place in the file (the signature ignores positions).
        paths = sorted(after)
        heads_new_all = blob_ids(mirror, head, paths)
        heads_old_all = blob_ids(mirror, req.prev_head, paths)
        changed = [p for p in paths if heads_new_all.get(p) != heads_old_all.get(p)]
    else:
        # A binary patch carries no lines to compare, so its blobs decide below.
        changed = sorted(
            p
            for p, patch in after.items()
            if patch.binary or before.get(p) is None or before[p].signature() != patch.signature()
        )
    files: list[str] = []
    if changed:
        heads_new = blob_ids(mirror, head, changed)
        heads_old = blob_ids(mirror, req.prev_head, changed)
        bases_new = blob_ids(mirror, base, changed)
        bases_old = blob_ids(mirror, req.prev_base, changed)
        for p in changed:
            same_child = heads_new.get(p) == heads_old.get(p)
            parent_landed = bases_old.get(p) == bases_new.get(p)
            if same_child and (parent_landed or reason == PUSH):
                # Only the merged parent's code moved into this file's diff, or (a push on the
                # same merge base) the file itself is unchanged, so its diff is too.
                continue
            files.append(p)
    missed = tuple(sorted(set(req.missed or ()) & set(after) - set(files)))
    files = sorted({*files, *missed})
    prev_lines = added_lines(mirror, mb_prev, req.prev_head)
    decision = ScopeDecision(
        applies=True,
        reason=reason,
        files=tuple(files),
        skip=None if files else NO_OWN_CHANGE,
        ancestor=ancestor,
        prev_head=req.prev_head,
        prev_lines=prev_lines,
        base=base,
        missed=missed,
    )
    log.info("reviews.rescope_decided", **decision.record())
    return decision


# ----------------------------------------------------------------- the pack


PACK_MD = "context-pack.md"
PACK_MANIFEST = "context-pack.manifest.json"


def scope_markdown(pack_md: str, files: Sequence[str], reason: str) -> str:
    """``context-pack.md`` with the rescoped review's scope in front (the rest unchanged)."""
    why = {
        "retarget": "This PR's base branch changed, for example after the PR it was stacked on "
        "merged",
        "rebased": "This PR was rebased, for example after the PR it was stacked on merged",
        "base_moved": "This PR's merge base moved, for example after the PR it was stacked on "
        "merged",
        PUSH: "New commits were pushed to this PR",
    }.get(reason, "This PR's base changed")
    lines = [
        "## 0. Review scope (read first)",
        "",
        f"{why}. An earlier review already "
        f"covered this PR. Only the {len(files)} files below changed compared with what that "
        "review saw, so this review covers only them; the manifest lists only these, so "
        "`coverage` must list exactly them.",
        "",
        "- Review these files. Read other files as evidence when you need to, but anchor every "
        "finding on a changed line of one of these files.",
        "- Code that came from the base branch, including a merged parent PR, was reviewed "
        "already: do not report on it.",
        "- Section 1 below still lists the whole PR. Its scope column describes the PR, not "
        "this run.",
        "",
        "| # | File |",
        "|---|---|",
    ]
    lines += [f"| {i} | `{p}` |" for i, p in enumerate(files, start=1)]
    return "\n".join(lines) + "\n\n" + pack_md


def scope_note_enabled(env: Mapping[str, str] | None = None) -> bool:
    """``REVIEW_RESCOPE_NOTE`` (default **off**): put the "Review scope" section in front of the
    pack text. It is new prompt text whose effect on accuracy is unmeasured; a neura-review
    ``-draft`` prompt and a HILLCLIMB cycle are to measure it before it is turned on. The manifest
    narrowing (what the reviewer must cover) is live either way."""
    env = os.environ if env is None else env
    return env.get("REVIEW_RESCOPE_NOTE", "off").strip().lower() not in _OFF


ENSEMBLE_DIR = "ensemble"
"""neura-review writes an ensemble policy's pass packs under ``<pack>/ensemble/<i>/``."""


def _pack_dirs(pack_dir: Path) -> list[Path]:
    """The main pack and, for an ensemble policy, every pass pack."""
    dirs = [pack_dir]
    passes = pack_dir / ENSEMBLE_DIR
    if passes.is_dir():
        dirs += sorted(
            (d for d in passes.iterdir() if (d / PACK_MANIFEST).is_file()),
            key=lambda d: (len(d.name), d.name),
        )
    return dirs


def restrict_pack(
    pack_dir: Path, files: Sequence[str], reason: str, *, note: bool | None = None
) -> int:
    """Limit every manifest of the pack (main and ensemble passes) to ``files``.

    Returns the files the main manifest keeps. Everything is built in memory first and written
    only when every manifest parsed, so a failure leaves the pack as the packer wrote it. The
    scope note goes in front of each pack's markdown only when :func:`scope_note_enabled`.
    """
    note = scope_note_enabled() if note is None else note
    keep = set(files)
    writes: list[tuple[Path, str]] = []
    kept_main: list[str] | None = None
    for d in _pack_dirs(pack_dir):
        manifest = json.loads((d / PACK_MANIFEST).read_text("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError(f"{d / PACK_MANIFEST} is not a JSON object")
        entries = [
            f
            for f in manifest.get("files") or []
            if isinstance(f, Mapping) and f.get("path") in keep
        ]
        kept = [str(f["path"]) for f in entries]
        manifest["files"] = entries
        if note:  # with the note off, nothing but the narrowed list reaches the pack
            manifest["rescope"] = {"reason": reason, "files": list(files)}
        writes.append((d / PACK_MANIFEST, json.dumps(manifest, indent=2, sort_keys=True)))
        if note:
            md = (d / PACK_MD).read_text("utf-8")
            writes.append((d / PACK_MD, scope_markdown(md, kept, reason)))
        if kept_main is None:
            kept_main = kept
    originals = {path: path.read_text("utf-8") for path, _ in writes}
    try:
        for path, text in writes:
            path.write_text(text, "utf-8")
    except Exception:
        for path, text in originals.items():  # never leave a half-narrowed pack behind
            path.write_text(text, "utf-8")
        raise
    return len(kept_main or [])


# ----------------------------------------------------------------- findings


def _span(anchor: Mapping[str, Any]) -> tuple[str, int, int] | None:
    path = anchor.get("path")
    start, end = anchor.get("start_line"), anchor.get("end_line")
    if not isinstance(path, str) or not isinstance(start, int) or not isinstance(end, int):
        return None
    return path, start, end


def _already_reviewed_sync(
    mirror: Path,
    findings: Sequence[Mapping[str, Any]],
    decision: ScopeDecision,
    head: str,
    keep_base_code: bool = False,
) -> list[bool]:
    """Per finding: True when its anchor sits on code that was already reviewed.

    ``keep_base_code``: the PR is stacked on a branch that is not long-lived (an open parent),
    so code on its base is the parent's, which the child's review never covered as its own:
    such findings stay with the child, as before stacked-PR support.
    """
    scope = set(decision.files)
    back = git_delta(mirror, head, decision.prev_head) if decision.prev_head != head else {}
    to_base = git_delta(mirror, head, decision.base) if decision.base else None
    out = []
    for f in findings:
        anchor = f.get("anchor") or {}
        span = _span(anchor)
        if span is None:
            out.append(False)
            continue
        path, start, end = span
        if path not in scope:
            out.append(True)
            continue
        if anchor.get("side") == "LEFT":
            out.append(False)
            continue
        fd = back.get(path)
        prev = shift_span(start, end, fd) if fd is not None else (start, end)
        if prev is None:
            out.append(False)  # these lines changed since the previous review: new code
            continue
        own = decision.prev_lines.get(path, frozenset())
        if any(line in own for line in range(prev[0], prev[1] + 1)):
            out.append(False)  # the PR's own code, re-reviewed because its file changed
            continue
        if to_base is None:
            out.append(True)
            continue
        if keep_base_code or decision.reason == PUSH:
            # A push round keeps findings on unchanged lines of a file it changed: they are
            # evidence of what the pushed change broke (no base or parent code moved in).
            out.append(False)
            continue
        fb = to_base.get(path)
        on_base = fb is None or (not fb.deleted and shift_span(start, end, fb) is not None)
        out.append(on_base)  # base (or merged parent) code; else new to this PR, kept
    return out


def filter_findings(
    mirror: Path | None,
    document: Mapping[str, Any],
    decision: ScopeDecision,
    *,
    keep_base_code: bool = False,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The scoped review's document without findings on already reviewed code, and the dropped.

    ``keep_base_code`` keeps findings on the base's code (see :func:`_already_reviewed_sync`).
    """
    doc = dict(document)
    findings = list(doc.get("findings") or [])
    if not findings or mirror is None:
        return doc, []
    flags = _already_reviewed_sync(
        mirror, findings, decision, str(doc.get("head_sha") or ""), keep_base_code
    )
    kept, dropped = [], []
    for f, reviewed in zip(findings, flags, strict=True):
        if reviewed:
            dropped.append(
                {
                    "fingerprint": str(f.get("fingerprint") or ""),
                    "title": str(f.get("title") or "")[:200],
                    "path": str((f.get("anchor") or {}).get("path") or ""),
                    "reason": "already_reviewed",
                }
            )
        else:
            kept.append(f)
    if dropped:
        doc["findings"] = kept
        note = (
            f"{len(dropped)} finding(s) on code the earlier review already covered (files this "
            "update did not change, or code from the base branch or a merged parent PR) were "
            "not raised again."
        )
        doc["summary"] = append_note(doc.get("summary"), note)
    return doc, dropped


def scope_summary(doc: Mapping[str, Any], decision: ScopeDecision) -> dict[str, Any]:
    """The document with one line saying what the rescoped review covered."""
    if decision.reason == PUSH:
        note = (
            f"Incremental review: reviewed the {len(decision.files)} file(s) whose changes differ "
            f"from the earlier review of `{decision.prev_head[:12]}`"
        )
        if decision.missed:
            note += f" or that it did not get to ({len(decision.missed)})"
        note += "; the rest of the PR was reviewed before."
    else:
        note = (
            f"Base change ({decision.reason.replace('_', ' ')}): reviewed the "
            f"{len(decision.files)} file(s) whose changes differ from the earlier review; the "
            "rest of the PR was reviewed before."
        )
    return {**doc, "summary": append_note(doc.get("summary"), note)}


def carry_out_of_scope(
    mirror: Path,
    decision: ScopeDecision,
    previous: Mapping[str, Any] | None,
    statuses: Mapping[str, str],
    document: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """The narrowed review's document plus the previous review's still-open findings outside
    the scope, re-anchored at this head (``combine.carry_forward``, the shift logic the staging
    rollout uses). Returns the document and the carried fingerprints.

    Only findings whose row is still open (``OPEN_STATUSES``) are carried, so a cleared one stays
    cleared and none is reopened by the ingest. Fingerprints exclude lines, so a carried finding
    keeps its row, status and thread; the caller never posts it inline again.
    """
    from neura.reviews.combine import carry_forward

    doc = dict(document)
    if not previous or not decision.applies:
        return doc, []
    head = str(doc.get("head_sha") or "")
    scope = set(decision.files)
    have = {str(f.get("fingerprint")) for f in doc.get("findings") or []}
    candidates = [
        f
        for f in previous.get("findings") or []
        if str((f.get("anchor") or {}).get("path") or "") not in scope
        and statuses.get(str(f.get("fingerprint"))) in OPEN_STATUSES
        and str(f.get("fingerprint")) not in have
    ]
    if not candidates or not head:
        return doc, []
    old = str(previous.get("head_sha") or decision.prev_head)
    delta = git_delta(mirror, old, head) if old != head else {}
    report = carry_forward(
        candidates,
        delta,
        git_reader(mirror, head),
        newer=doc.get("findings") or [],
        same_base=previous.get("base_sha") == doc.get("base_sha"),
    )
    carried = [str(f["fingerprint"]) for f in report.kept]
    findings = [dict(f) for f in doc.get("findings") or []] + [dict(f) for f in report.kept]
    run_id = str(doc.get("run_id") or "run")
    for n, f in enumerate(findings, start=1):
        f["id"] = f"f-{run_id}-{n}"  # the schema ties every finding id to its run
    doc["findings"] = findings
    if carried:
        doc["summary"] = append_note(
            doc.get("summary"),
            f"{len(carried)} still-open finding(s) from the earlier review in files this update "
            "did not change are carried forward.",
        )
    if report.dropped:
        log.info("reviews.rescope_carry_dropped", dropped=report.dropped[:20])
    return doc, carried


def doc_statuses(doc: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Row status by fingerprint, plus each of ``doc``'s fingerprints the ingest reconciled
    onto another row (re-derived wording), under that row's status.

    A document finding with no row at all maps to ``superseded``: it cannot be shown open.
    """
    from neura.reviews.combine import _flat
    from neura.reviews.matching import canonical_fingerprints

    statuses = {str(r.get("fingerprint")): str(r.get("status") or "open") for r in rows}
    flat_rows = [{**dict(r), "fingerprint": str(r.get("fingerprint"))} for r in rows]
    incoming = [
        {**_flat(f), "fingerprint": str(f.get("fingerprint"))}
        for f in doc.get("findings") or []
        if str(f.get("fingerprint")) not in statuses
    ]
    drifted: dict[str, str] = {}
    for doc_fp, row_fp in canonical_fingerprints(incoming, flat_rows).items():
        drifted[doc_fp] = statuses.get(row_fp, "open")
    for f in incoming:
        drifted.setdefault(f["fingerprint"], "superseded")
    return {**statuses, **drifted}


def restacked_document(
    mirror: Path,
    previous: Mapping[str, Any],
    statuses: Mapping[str, str],
    *,
    head: str,
    base: str,
    run_id: str,
) -> dict[str, Any]:
    """The previous review as a review of ``head`` (a restack with no change of the PR's own).

    Recorded as a completed run at the new head, so the head counts as reviewed (a stacked
    child can post on it). Findings are re-anchored through the shift logic. Only findings
    whose row is still open (``OPEN_STATUSES``, looked up through :func:`doc_statuses`, so a
    reworded fingerprint finds its row) are carried: the ingest then reopens nothing, and a row
    left out keeps its status. One whose code moved away drops.
    """
    from neura.reviews.combine import carry_forward

    old = str(previous.get("head_sha") or "")
    keep = [
        f
        for f in previous.get("findings") or []
        if statuses.get(str(f.get("fingerprint"))) in OPEN_STATUSES
    ]
    delta = git_delta(mirror, old, head) if old and old != head else {}
    report = carry_forward(
        keep,
        delta,
        git_reader(mirror, head),
        same_base=previous.get("base_sha") == base,
    )
    doc = {
        **dict(previous),
        "run_id": run_id,
        "head_sha": head,
        "base_sha": base,
        "mode": "incremental",
    }
    findings = [dict(f) for f in report.kept]
    for n, f in enumerate(findings, start=1):
        f["id"] = f"f-{run_id}-{n}"
    doc["findings"] = findings
    doc["summary"] = append_note(
        previous.get("summary"),
        f"No change of this PR's own since the review of `{old[:12]}`: that review carries "
        f"over to `{head[:12]}`.",
    )
    return doc


# ----------------------------------------------------------------- stored findings


@dataclass(frozen=True)
class RowMove:
    finding_id: str
    start_line: int
    end_line: int


@dataclass
class ReanchorReport:
    moved: list[RowMove] = field(default_factory=list)
    unchanged: int = 0
    verified: list[str] = field(default_factory=list)
    """Ids of rows whose code was found at the same lines on the new head."""
    lost: list[str] = field(default_factory=list)
    """Fingerprints whose anchored code changed or left the file; recheck decides those."""


def _code_at(read: FileReader, path: str, start: int, end: int, code: str) -> bool:
    want = normalize_code(code)
    if not want:
        return True
    text = read(path)
    if text is None:
        return False
    lines = text.splitlines()
    if start < 1 or end > len(lines):
        return False
    window = normalize_code("\n".join(lines[start - 1 : end]))
    return want in window or window in want


def reanchor_rows(
    mirror: Path, rows: Sequence[Mapping[str, Any]], old_head: str, new_head: str
) -> ReanchorReport:
    """New anchors at ``new_head`` for open finding rows anchored at ``old_head`` (RIGHT side).

    LEFT anchors are on the base side, which a base change moves without a usable mapping;
    they stay as they are, like rows whose code changed (``lost``).
    """
    report = ReanchorReport()
    if old_head == new_head:
        report.unchanged = len(rows)
        return report
    delta = git_delta(mirror, old_head, new_head)
    read = git_reader(mirror, new_head)
    for row in rows:
        path, start, end = row.get("path"), row.get("start_line"), row.get("end_line")
        fp = str(row.get("fingerprint") or "")
        if row.get("side") == "LEFT" or not isinstance(path, str):
            report.unchanged += 1
            continue
        if not isinstance(start, int) or not isinstance(end, int):
            report.unchanged += 1
            continue
        fd = delta.get(path)
        if fd is not None and (fd.deleted or fd.renamed):
            report.lost.append(fp)
            continue
        span = shift_span(start, end, fd) if fd is not None else (start, end)
        if span is None or not _code_at(read, path, *span, str(row.get("existing_code") or "")):
            report.lost.append(fp)
            continue
        if span == (start, end):
            report.unchanged += 1
            report.verified.append(str(row["id"]))
            continue
        report.moved.append(RowMove(str(row["id"]), span[0], span[1]))
    return report
