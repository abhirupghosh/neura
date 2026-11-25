"""Who a session's prompts belong to.

Shared by the L1 projection and the event API so both apply the same parent
exception. A UUID-named Claude session is a person's session even when a
parent id was parsed out of quoted text or a fork. A Codex parent can be a
user fork, so a parent id counts only for a Claude session that is not a UUID.
``agent-<id>`` subagent files and ``wf_`` workflow runs are not UUIDs.
"""

from __future__ import annotations

import re

from neura.telemetry.session_text import SessionContext, session_context

_CLAUDE_MAIN_SESSION_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


def session_prompt_context(
    *,
    tool: str,
    kind: str | None,
    external_session_id: str | None,
    parent_external_id: str | None,
    originator: str | None,
) -> SessionContext:
    """The context the speaker rules use for one session's prompts."""
    parent = (
        parent_external_id
        if (
            tool == "claude"
            and isinstance(external_session_id, str)
            and not _CLAUDE_MAIN_SESSION_RE.fullmatch(external_session_id)
        )
        else None
    )
    return session_context(
        tool=tool,
        kind=kind,
        parent_external_id=parent,
        originator=originator,
    )
