"""Carry a held review's findings forward to a newer head and build one combined document.

Owner decision (2026-11-14, LIVE-CONTRACT A4 rollout): when a PR gets a new push while its
ensemble review runs, the ensemble finishes, its findings are held (stored, not posted), today's
incremental review runs on the newer push, and one combined result is posted on the newest head.

This module is the deterministic half: no model is asked anything.

* :func:`parse_unified_zero` reads ``git diff -U0`` between the held head and the newer head.
* :func:`carry_forward` keeps a held finding only when the newer push did not touch the lines it
  anchors: a hunk that overlaps the anchor (or inserts inside it), a deleted or renamed file, or
  anchor code that is no longer at the shifted lines drops it; untouched findings have their
  lines shifted by the hunks above them. A finding the newer review restated (same fingerprint,
  or :func:`neura.reviews.matching.same_mechanism`) is dropped in favour of the newer copy.
* :func:`combined_document` merges the newest review with the carried findings into one
  ``review.json`` (same schema, fresh run id and finding ids) that is ingested like any run, so
  the poster, the sticky summary and later summary updates need no special case.

Fingerprints exclude line numbers, so a shifted finding keeps its ``review_findings`` row.
"""

from __future__ import annotations

import copy
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from neura.reviews.fingerprint import fingerprint, normalize_code
from neura.reviews.matching import same_mechanism

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SUMMARY_MAX = 20_000
MAX_DROPPED_LISTED = 20


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int

    @property
    def delta(self) -> int:
        return self.new_count - self.old_count


@dataclass
class FileDelta:
    hunks: list[Hunk] = field(default_factory=list)
    deleted: bool = False
    renamed: bool = False


Delta = dict[str, FileDelta]


def parse_unified_zero(text: str) -> Delta:
    """``git diff -U0 --no-renames`` output, keyed by the old path."""
    out: Delta = {}
    current: FileDelta | None = None
    old_path: str | None = None
    for line in text.splitlines():
        if line.startswith("diff --git "):
            current, old_path = FileDelta(), None
            continue
        if current is None:
            continue
        if line.startswith("--- "):
            name = line[4:].strip()
            old_path = None if name == "/dev/null" else name.removeprefix("a/")
            if old_path is not None:
                out[old_path] = current
        elif line.startswith("+++ "):
            if line[4:].strip() == "/dev/null":
                current.deleted = True
        elif line.startswith("rename from ") or line.startswith("deleted file mode"):
            if line.startswith("rename from "):
                current.renamed = True
            else:
                current.deleted = True
        elif (m := _HUNK.match(line)) and old_path is not None:
            current.hunks.append(
                Hunk(
                    int(m.group(1)),
                    int(m.group(2)) if m.group(2) is not None else 1,
                    int(m.group(3)),
                    int(m.group(4)) if m.group(4) is not None else 1,
                )
            )
    return out


def shift_span(start: int, end: int, delta: FileDelta) -> tuple[int, int] | None:
    """The span ``start..end`` (old side) at the new revision, or None when a hunk touches it.

    A hunk with ``old_count == 0`` inserts after ``old_start``: inside the span when
    ``start <= old_start < end``. Any other hunk covers ``old_start..old_start+old_count-1``.
    """
    shift = 0
    for h in delta.hunks:
        if h.old_count == 0:
            if start <= h.old_start < end:
                return None
            if h.old_start < start:
                shift += h.delta
            continue
        h_end = h.old_start + h.old_count - 1
        if h.old_start <= end and start <= h_end:
            return None
        if h_end < start:
            shift += h.delta
    return start + shift, end + shift


def _flat(finding: Mapping[str, Any]) -> dict[str, Any]:
    """The flattened shape :func:`same_mechanism` compares (like a ``review_findings`` row)."""
    anchor = finding.get("anchor") or {}
    return {
        "path": anchor.get("path"),
        "side": anchor.get("side"),
        "start_line": anchor.get("start_line"),
        "end_line": anchor.get("end_line"),
        "existing_code": anchor.get("existing_code"),
        "taxonomy_class": finding.get("taxonomy_class"),
        "mechanism_key": finding.get("mechanism_key"),
        "title": finding.get("title"),
    }


@dataclass
class CarryReport:
    kept: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[dict[str, str]] = field(default_factory=list)

    def drop(self, finding: Mapping[str, Any], reason: str) -> None:
        self.dropped.append(
            {
                "fingerprint": str(finding.get("fingerprint") or ""),
                "title": str(finding.get("title") or "")[:200],
                "path": str((finding.get("anchor") or {}).get("path") or ""),
                "reason": reason,
            }
        )


FileReader = Callable[[str], str | None]
"""Path -> file text at the newer head (None when absent)."""


def carry_forward(
    held: Sequence[Mapping[str, Any]],
    delta: Delta,
    read_new: FileReader,
    *,
    newer: Sequence[Mapping[str, Any]] = (),
    same_base: bool = True,
) -> CarryReport:
    """Which held findings still stand at the newer head, re-anchored there."""
    report = CarryReport()
    newer_fps = {f.get("fingerprint") for f in newer}
    newer_flat = [_flat(f) for f in newer]
    for f in held:
        anchor = f.get("anchor") or {}
        path = str(anchor.get("path") or "")
        start, end = anchor.get("start_line"), anchor.get("end_line")
        if not path or not isinstance(start, int) or not isinstance(end, int):
            report.drop(f, "no_anchor")
            continue
        out = copy.deepcopy(dict(f))
        if anchor.get("side") == "LEFT":
            # The old side is the PR base; the newer push does not move it unless the base moved.
            if not same_base:
                report.drop(f, "base_moved")
                continue
        else:
            fd = delta.get(path)
            if fd is not None:
                if fd.deleted or fd.renamed:
                    report.drop(f, "file_removed" if fd.deleted else "file_renamed")
                    continue
                span = shift_span(start, end, fd)
                if span is None:
                    report.drop(f, "code_changed")
                    continue
                out["anchor"] = {**anchor, "start_line": span[0], "end_line": span[1]}
            if not _code_still_there(out["anchor"], read_new):
                report.drop(f, "anchor_code_missing")
                continue
        if f.get("fingerprint") in newer_fps or any(
            same_mechanism(_flat(out), n) for n in newer_flat
        ):
            report.drop(f, "restated_by_newer_review")
            continue
        report.kept.append(out)
    return report


def _code_still_there(anchor: Mapping[str, Any], read_new: FileReader) -> bool:
    code = normalize_code(str(anchor.get("existing_code") or ""))
    if not code:
        return True
    text = read_new(str(anchor["path"]))
    if text is None:
        return False
    lines = text.splitlines()
    start, end = int(anchor["start_line"]), int(anchor["end_line"])
    if start < 1 or end > len(lines):
        return False
    window = normalize_code("\n".join(lines[start - 1 : end]))
    return code in window or window in code


# ----------------------------------------------------------------- git (blocking)


def git_delta(mirror: Path, old: str, new: str) -> Delta:
    out = subprocess.run(  # noqa: S603 - fixed argv, object ids from stored runs
        ["git", "diff", "-U0", "--no-renames", "--no-color", "--no-ext-diff", old, new, "--"],
        cwd=mirror,
        check=True,
        capture_output=True,
        timeout=120,
    )
    return parse_unified_zero(out.stdout.decode("utf-8", errors="replace"))


def git_reader(mirror: Path, rev: str) -> FileReader:
    cache: dict[str, str | None] = {}

    def read(path: str) -> str | None:
        if path not in cache:
            r = subprocess.run(  # noqa: S603 - fixed argv
                ["git", "show", f"{rev}:{path}"], cwd=mirror, capture_output=True, timeout=60
            )
            cache[path] = r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else None
        return cache[path]

    return read


def is_ancestor(mirror: Path, old: str, new: str) -> bool:
    r = subprocess.run(  # noqa: S603 - fixed argv
        ["git", "merge-base", "--is-ancestor", old, new],
        cwd=mirror,
        capture_output=True,
        timeout=60,
    )
    return r.returncode == 0


# ----------------------------------------------------------------- document


@dataclass(frozen=True)
class HeldPart:
    """One held run: its document and what :func:`carry_forward` kept of it."""

    run_id: str
    doc: Mapping[str, Any]
    report: CarryReport


def _short(sha: Any) -> str:
    return str(sha or "")[:12]


def combined_document(
    newest: Mapping[str, Any], held: Sequence[HeldPart], *, run_id: str
) -> dict[str, Any]:
    """One review document at ``newest``'s head: its findings plus every carried finding."""
    doc = copy.deepcopy(dict(newest))
    doc["run_id"] = run_id
    findings: list[dict[str, Any]] = [dict(f) for f in newest.get("findings") or []]
    seen = {f.get("fingerprint") for f in findings}
    for part in held:
        for f in part.report.kept:
            if f.get("fingerprint") in seen:
                continue
            seen.add(f.get("fingerprint"))
            findings.append(dict(f))
    for n, f in enumerate(findings, start=1):
        f["id"] = f"f-{run_id}-{n}"
        f["fingerprint"] = fingerprint(f)
    doc["findings"] = findings

    coverage: dict[str, dict[str, Any]] = {}
    for part in held:
        for c in part.doc.get("coverage") or []:
            coverage[str(c["path"])] = dict(c)
    for c in newest.get("coverage") or []:
        coverage[str(c["path"])] = dict(c)
    doc["coverage"] = list(coverage.values())

    statuses = [newest.get("status")] + [p.doc.get("status") for p in held]
    if "degraded" in statuses or any(c.get("status") == "failed" for c in doc["coverage"]):
        doc["status"] = "degraded"
        doc["status_reason"] = (
            next(
                (
                    d.get("status_reason")
                    for d in [newest, *(p.doc for p in held)]
                    if d.get("status") == "degraded" and d.get("status_reason")
                ),
                None,
            )
            or "combined_degraded"
        )
    scores = [d.get("confidence_score") for d in [newest, *(p.doc for p in held)]]
    scores = [s for s in scores if isinstance(s, int)]
    doc["confidence_score"] = min(scores) if scores else newest.get("confidence_score")
    doc["summary"] = combined_summary(newest, held)
    return doc


def append_note(summary: Any, note: str) -> str:
    """``summary`` with ``note`` as a new paragraph, kept within the schema's summary cap."""
    text = str(summary or "").rstrip()
    note = note[: SUMMARY_MAX - 80]
    room = SUMMARY_MAX - len(note) - 2
    if len(text) > room:  # cut the old summary, never the note just added
        text = text[: max(room - 40, 0)].rstrip() + "\n\n[summary truncated]"
    return f"{text}\n\n{note}" if text else note


def combined_summary(newest: Mapping[str, Any], held: Sequence[HeldPart]) -> str:
    head = _short(newest.get("head_sha"))
    parts = [
        f"Combined result posted on `{head}`: "
        + "; ".join(
            f"the review of `{_short(p.doc.get('head_sha'))}` "
            f"({len(p.report.kept)} of {len(p.doc.get('findings') or [])} findings carried "
            f"forward, {len(p.report.dropped)} dropped)"
            for p in held
        )
        + f", then the review of the newer commits up to `{head}`."
    ]
    dropped = [d for p in held for d in p.report.dropped]
    if dropped:
        lines = [
            f"- `{d['fingerprint']}` {d['title']} ({d['path']}): {d['reason'].replace('_', ' ')}"
            for d in dropped[:MAX_DROPPED_LISTED]
        ]
        if len(dropped) > MAX_DROPPED_LISTED:
            lines.append(f"- and {len(dropped) - MAX_DROPPED_LISTED} more")
        parts.append(
            "Not carried forward (the newer push changed the code they quote, or the newer "
            "review restated them):\n" + "\n".join(lines)
        )
    for p in held:
        parts.append(
            f"**Review of `{_short(p.doc.get('head_sha'))}`**\n\n{p.doc.get('summary') or ''}"
        )
    parts.append(f"**Review of the newer commits (`{head}`)**\n\n{newest.get('summary') or ''}")
    text = "\n\n".join(parts)
    if len(text) > SUMMARY_MAX:
        text = text[: SUMMARY_MAX - 40].rstrip() + "\n\n[summary truncated]"
    return text
