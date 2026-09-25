"""Full human-prompt text for a bounded page of prompts (project 033 insights examples).

``telemetry_fact_prompts`` keeps only a 160-char preview. The insights drawer shows the
full prompt, so for the (at most one page of) ``(session_id, prompt_index)`` pairs it
needs, the route loads the ``user_message`` events within :data:`MATCH_WINDOW` of each
stored ``occurred_at`` and re-runs the same extraction the derivation uses
(:func:`~neura.telemetry.originating_sessions.human_prompts_from_rows`:
``extract_user_text`` + ``classify_message``, human classes only). The stored prompt is
matched to the extracted one whose preview equals the stored preview, else the nearest in
time. Nothing here widens scope: callers pass only pairs they already read under the
self-or-admin rule.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from neura.telemetry.originating_sessions import human_prompts_from_rows
from neura.telemetry.productivity import preview as make_preview

MATCH_WINDOW = timedelta(seconds=2)
PROMPT_TEXT_CAP = 20_000
ORIGINATING_TEXT_CAP = 4_000


@dataclass(frozen=True)
class PromptRef:
    session_id: str
    prompt_index: int
    occurred_at: datetime
    tool: str
    preview: str | None = None


@dataclass(frozen=True)
class FullText:
    text: str
    truncated: bool


def cap(text: str, limit: int) -> FullText:
    return FullText(text[:limit], len(text) > limit) if len(text) > limit else FullText(text, False)


def match_full_texts(
    refs: Sequence[PromptRef], event_rows: Iterable[Mapping[str, Any]], *, limit: int
) -> dict[tuple[str, int], FullText]:
    """``(session_id, prompt_index) -> FullText`` for the refs a human prompt matched.

    ``event_rows``: ``session_id, occurred_at, payload`` user_message rows.
    """
    by_session: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in event_rows:
        by_session[str(r["session_id"])].append(r)
    tools = {ref.session_id: ref.tool for ref in refs}
    extracted = {
        sid: human_prompts_from_rows(tools.get(sid, ""), sid, rows)
        for sid, rows in by_session.items()
    }
    out: dict[tuple[str, int], FullText] = {}
    for ref in refs:
        near = [
            p
            for p in extracted.get(ref.session_id, [])
            if abs(p.occurred_at - ref.occurred_at) <= MATCH_WINDOW
        ]
        if not near:
            continue
        same = [p for p in near if ref.preview and make_preview(p.text) == ref.preview]
        pick = min(same or near, key=lambda p: abs(p.occurred_at - ref.occurred_at))
        out[(ref.session_id, ref.prompt_index)] = cap(pick.text, limit)
    return out


def latest_before(
    prompts: Iterable[Mapping[str, Any]], session_ids: Sequence[str], before: datetime | None
) -> Mapping[str, Any] | None:
    """The stored prompt of ``session_ids`` that most closely precedes ``before``."""
    wanted = set(session_ids)
    cands = [
        p
        for p in prompts
        if str(p["session_id"]) in wanted and (before is None or p["occurred_at"] <= before)
    ]
    if not cands:
        return None
    return max(cands, key=lambda p: (p["occurred_at"], str(p["session_id"]), p["prompt_index"]))
