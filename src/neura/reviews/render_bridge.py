"""Bridge from a stored review document to GitHub-ready bodies (LIVE-CONTRACT 3.3).

Rendering itself lives in ``neura_review.render`` (inline, summary, markers); this module
imports it lazily, adds the F3 ``**neura-review**`` label line, and owns the bot-reply marker
``<!-- neura-review:reply {...} -->`` so the event router can recognise our own replies.
"""

from __future__ import annotations

import inspect
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

LABEL = "**neura-review**"
LABEL_SEP = " · "
REPLY_MARKER_PREFIX = "<!-- neura-review:reply "
_REPLY_MARKER = re.compile(r"<!-- neura-review:reply (\{[^<>]*\}) -->\s*\Z")
_SUMMARY_MARKER = re.compile(r"\A<!-- neura-review:summary ([^\s<>]+) -->")
SUMMARY_RESERVE = 4_000

DEFAULT_MAX_INLINE = 8
MAX_INLINE_ENV = "NEURA_REVIEW_MAX_INLINE"
INLINE_P2_ENV = "NEURA_REVIEW_INLINE_P2"
SEVERITY_VERSION_ENV = "NEURA_REVIEW_SEVERITY_VERSION"
DEFAULT_SEVERITY_VERSION = "v2"
_TRUTHY = frozenset({"1", "true", "on", "yes", "enabled"})

# Statuses that remove a finding from the "open" table of an updated summary.
CLEARED_STATUSES = frozenset({"fixed", "dismissed", "withdrawn", "deferred", "superseded", "stale"})


def max_inline_from_env(env: Mapping[str, str] | None = None) -> int:
    """Configured inline comment cap (`NEURA_REVIEW_MAX_INLINE`, default 8).

    Blocking P0/P1 findings are never dropped by this cap.
    """
    source = os.environ if env is None else env
    raw = (source.get(MAX_INLINE_ENV) or "").strip()
    if not raw:
        return DEFAULT_MAX_INLINE
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_INLINE
    return value if value >= 0 else DEFAULT_MAX_INLINE


def inline_p2_from_env(env: Mapping[str, str] | None = None) -> bool:
    """Kill switch (`NEURA_REVIEW_INLINE_P2=1`) restoring P2 inline posting."""
    source = os.environ if env is None else env
    return (source.get(INLINE_P2_ENV) or "").strip().lower() in _TRUTHY


def severity_version_from_env(env: Mapping[str, str] | None = None) -> str:
    """Active severity rubric version (`NEURA_REVIEW_SEVERITY_VERSION`, default `v2`)."""
    source = os.environ if env is None else env
    raw = (source.get(SEVERITY_VERSION_ENV) or "").strip()
    return raw or DEFAULT_SEVERITY_VERSION


def _supported_kwargs(fn: Any, candidates: Mapping[str, Any]) -> dict[str, Any]:
    """Pass optional kwargs only when the installed neura-review version accepts them."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return {}
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(candidates)
    return {k: v for k, v in candidates.items() if k in params}


@dataclass(frozen=True)
class InlinePost:
    finding_id: str
    fingerprint: str
    path: str
    start_line: int
    end_line: int
    side: str
    body: str

    def github_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "path": self.path,
            "body": self.body,
            "line": self.end_line,
            "side": self.side,
        }
        if self.start_line != self.end_line:
            payload["start_line"] = self.start_line
            payload["start_side"] = self.side
        return payload


@dataclass(frozen=True)
class RenderedPost:
    inline: tuple[InlinePost, ...]
    summary: str
    score: int | None


def _render():  # pragma: no cover - import shim
    from neura_review.render import inline, markers, summary

    return inline, markers, summary


def label_line(first_line: str) -> str:
    return first_line if first_line.startswith(LABEL) else f"{LABEL}{LABEL_SEP}{first_line}"


def labelled(body: str) -> str:
    """Prefix the first line of a body with the F3 label (idempotent)."""
    first, sep, rest = body.partition("\n")
    return label_line(first) + sep + rest


def render_review_doc(
    doc: Mapping[str, Any],
    *,
    max_inline: int | None = None,
    narrative: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    statuses: Mapping[str, str] | None = None,
) -> RenderedPost:
    """Inline comments (P0-P1 default; P0-P2 when NEURA_REVIEW_INLINE_P2=1) and sticky summary.

    ``max_inline`` defaults to ``NEURA_REVIEW_MAX_INLINE`` (default 8); blocking P0/P1 findings
    are never dropped. Summary-only P2s carry stable finding IDs and structured dispositions so
    Neura can track author outcomes.

    ``narrative`` (LIVE-CONTRACT A7.1, N4) adds the collapsed "What this PR changes" block to the
    summary when neura-review accepts it for this run; None renders the summary without it.
    """
    _, _, summary = _render()
    effective_max_inline = max_inline_from_env(env) if max_inline is None else max_inline
    extra = _supported_kwargs(
        summary.render_review,
        {"inline_p2": inline_p2_from_env(env), "statuses": statuses},
    )
    rendered = summary.render_review(
        doc,
        max_inline=effective_max_inline,
        narrative=narrative,
        **extra,
    )
    posts = tuple(
        InlinePost(
            finding_id=c.finding_id,
            fingerprint=c.fingerprint,
            path=c.path,
            start_line=c.start_line,
            end_line=c.end_line,
            side=c.side,
            body=labelled(c.body),
        )
        for c in rendered.inline
    )
    return RenderedPost(inline=posts, summary=rendered.summary, score=doc.get("confidence_score"))


def render_updated_summary(
    doc: Mapping[str, Any],
    statuses: Mapping[str, str],
    *,
    narrative: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    max_inline: int | None = None,
) -> str:
    """The sticky summary re-rendered from current finding statuses (keyed by fingerprint).

    Cleared findings leave the open table and are listed in a short "Since the review" section
    appended after the rendered body, so the anchored markers at the top stay intact.
    """
    _, _, summary = _render()
    findings: Sequence[Mapping[str, Any]] = doc.get("findings") or []
    open_findings = [
        f for f in findings if statuses.get(f["fingerprint"], "open") not in CLEARED_STATUSES
    ]
    cleared = [f for f in findings if statuses.get(f["fingerprint"], "open") in CLEARED_STATUSES]
    effective_max_inline = max_inline_from_env(env) if max_inline is None else max_inline
    extra = _supported_kwargs(
        summary.render_summary,
        {
            "max_inline": effective_max_inline,
            "inline_p2": inline_p2_from_env(env),
            "statuses": statuses,
        },
    )
    body = summary.render_summary(
        {**doc, "findings": open_findings},
        max_chars=summary.SUMMARY_MAX_CHARS - SUMMARY_RESERVE,
        narrative=narrative,
        **extra,
    )
    if not cleared:
        return body
    lines = ["<h4>Since the review</h4>", ""]
    for f in cleared[:40]:
        title = str(f.get("title", "")).replace("\n", " ").replace("<", "&lt;")[:160]
        lines.append(f"- `{f['fingerprint']}` {statuses[f['fingerprint']]}: {title}")
    if len(cleared) > 40:
        lines.append(f"- and {len(cleared) - 40} more")
    return body.rstrip("\n") + "\n\n" + "\n".join(lines) + "\n"


def summary_dispositions_of(body: str | None) -> dict[str, dict[str, Any]]:
    """Structured summary-only finding dispositions parsed from a sticky summary comment."""
    _, markers, _ = _render()
    parser = getattr(markers, "parse_summary_dispositions", None)
    if callable(parser):
        return dict(parser(body or ""))
    parsed = markers.parse_summary_markers(body or "")
    if parsed is None:
        return {}
    raw = parsed.state.get("summary_dispositions")
    return dict(raw) if isinstance(raw, dict) else {}


def render_oversized_summary(repo: str, pr_number: int, head: str) -> str:
    """A skipped review still gets the contractual advisory without inventing a review document."""
    _, markers, _ = _render()
    prefix = markers.summary_markers(
        markers.summary_locator(repo, pr_number), {"v": 1, "head": head, "findings": []}, None
    )
    return (
        prefix
        + "\n\n"
        + LABEL
        + " · This PR is too large to review automatically. Split it into smaller PRs.\n"
    )


def summary_locator(repo: str, pr_number: int) -> str:
    _, markers, _ = _render()
    return markers.summary_locator(repo, pr_number)


def summary_locator_of(body: str | None) -> str | None:
    match = _SUMMARY_MARKER.match(body or "")
    return match.group(1) if match else None


def finding_fingerprint_of(body: str | None) -> str | None:
    """Fingerprint from the anchored finding marker at the end of an inline body."""
    _, markers, _ = _render()
    parsed = markers.parse_finding_marker(body or "")
    return parsed.fingerprint if parsed else None


def reply_marker(*, job_id: str, finding_fp: str | None, tool: str) -> str:
    data = {"finding": finding_fp, "job": job_id, "tool": tool, "v": 1}
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    text = text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return f"{REPLY_MARKER_PREFIX}{text} -->"


def parse_reply_marker(body: str | None) -> dict[str, Any] | None:
    match = _REPLY_MARKER.search(body or "")
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


_FORGED_MARKER = re.compile(r"<!--\s*neura-review", re.IGNORECASE)


def neutralize_markers(text: str) -> str:
    """Escape any ``<!-- neura-review...`` the agent wrote, so model output (which may echo
    untrusted PR text) can never carry a finding, summary or reply marker of its own."""
    return _FORGED_MARKER.sub("&lt;!-- neura-review", text)


def reply_body(body_md: str, *, job_id: str, finding_fp: str | None, tool: str) -> str:
    """A bot reply: label line first, marker last."""
    text = neutralize_markers(body_md).strip("\n")
    head = (
        LABEL
        if not text
        else f"{LABEL}{LABEL_SEP}{text}"
        if "\n" not in text
        else f"{LABEL}\n\n{text}"
    )
    return f"{head}\n\n{reply_marker(job_id=job_id, finding_fp=finding_fp, tool=tool)}"
