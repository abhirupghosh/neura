"""Append-only log of real-time prompt-coach calls (project 033, telemetry migration 022_coach).

Stores a SHA-256 of the prompt and its length, never the text: the full prompt already reaches the
telemetry DB through the laptop daemon, and the coach log only needs to join back to it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from neura.db.repositories.base import BaseRepository


@dataclass
class CoachEventInput:
    user_id: str
    tool: str
    session_external_id: str | None
    repo: str | None
    prompt_hash: str
    prompt_chars: int
    status: str
    mode: str
    question_set: str | None = None
    answers: dict[str, Any] = field(default_factory=dict)
    spec_score: float | None = None
    vague_p: float | None = None
    task_type: str | None = None
    nudge_text: str | None = None
    latency_ms: int = 0
    hook_version: str | None = None


class TelemetryPromptCoachRepository(BaseRepository):
    TABLE = "telemetry_prompt_coach_events"

    async def record(self, ev: CoachEventInput) -> None:
        await self._execute(
            f"INSERT INTO {self.TABLE} (user_id, tool, session_external_id, repo, prompt_hash, "
            "prompt_chars, status, mode, question_set, answers, spec_score, vague_p, task_type, "
            "nudge_text, latency_ms, hook_version) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s)",
            (
                ev.user_id,
                ev.tool,
                ev.session_external_id,
                ev.repo,
                ev.prompt_hash,
                ev.prompt_chars,
                ev.status,
                ev.mode,
                ev.question_set,
                json.dumps(ev.answers),
                ev.spec_score,
                ev.vague_p,
                ev.task_type,
                ev.nudge_text,
                ev.latency_ms,
                ev.hook_version,
            ),
        )
