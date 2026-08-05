"""Canonical ticket_id helpers for the GitHub Issues cutover (Phase C).

Canonical format: ``owner/repo#number``
(e.g. ``abhirupghosh/neura#42``).

Legacy Linear ids (``NEURA-123``, UUIDs, …) remain valid opaque strings —
``parse_github_ticket_id`` returns ``None`` for them so writeback can
dual-path to Linear until Phase D purge.
"""

from __future__ import annotations

import re
from typing import NamedTuple

# owner/repo#number — owner and repo disallow whitespace / '#'.
_GITHUB_TICKET_RE = re.compile(
    r"^(?P<owner>[^/\s#]+)/(?P<repo>[^/\s#]+)#(?P<number>\d+)$"
)


class GitHubTicketRef(NamedTuple):
    """Parsed ``owner/repo#number`` ticket reference."""

    owner: str
    repo: str
    number: int

    @property
    def repo_full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def ticket_id(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"


def format_github_ticket_id(owner: str, repo: str, number: int | str) -> str:
    """Build the canonical ``owner/repo#number`` ticket_id string."""
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    if not owner or not repo:
        raise ValueError("owner and repo are required")
    n = int(number)
    if n <= 0:
        raise ValueError("issue number must be a positive integer")
    return f"{owner}/{repo}#{n}"


def parse_github_ticket_id(ticket_id: str) -> GitHubTicketRef | None:
    """Parse ``owner/repo#number``; return ``None`` for non-GitHub ids.

    Linear-style identifiers (``NEURA-42``, UUIDs) intentionally return
    ``None`` so dual-path writeback can fall back to Linear.
    """
    if not ticket_id or not isinstance(ticket_id, str):
        return None
    m = _GITHUB_TICKET_RE.match(ticket_id.strip())
    if m is None:
        return None
    return GitHubTicketRef(
        owner=m.group("owner"),
        repo=m.group("repo"),
        number=int(m.group("number")),
    )


def resolve_ticket_id(
    ticket_id: str | None = None,
    linear_issue_id: str | None = None,
    *,
    required: bool = True,
) -> str | None:
    """Resolve ``ticket_id``, accepting legacy ``linear_issue_id`` alias.

    During the Phase C compatibility window callers may pass either
    kwarg. ``ticket_id`` wins when both are set.
    """
    tid = (ticket_id if ticket_id is not None else linear_issue_id) or None
    if tid is not None:
        tid = str(tid).strip() or None
    if required and not tid:
        raise ValueError("ticket_id is required (legacy alias: linear_issue_id)")
    return tid


__all__ = [
    "GitHubTicketRef",
    "format_github_ticket_id",
    "parse_github_ticket_id",
    "resolve_ticket_id",
]
