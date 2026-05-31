"""``SessionShapeService`` — pure projection from FactEvents → session deltas (NEURA-648).

One :func:`compute_shape_increment` call per batch of
:class:`neura.telemetry.derivation.FactEvent` rows produces the dict
of column → delta-value to apply to a :class:`telemetry_fact_sessions`
row via the UPSERT in :meth:`TelemetryEventRepository._insert_session_batch`.

Contract (ADR 0023 / Decision 3):

* **Pure.** No DB I/O, no network, no logging side effects. Walks
  the fact list and returns a dict. Same input → same output.
* **Sync.** No coroutines — these helpers are called from the
  ingest path while it holds the asyncpg transaction. Cost is
  bounded (low microseconds per fact event).
* **Total on well-formed input.** Never raises for any well-typed
  ``FactEvent``. Callers (the repository + the backfill script)
  wrap the call in ``try/except Exception`` per ADR-0023 Decision 3
  so a logic bug never rolls back the raw insert.

Output schema for :func:`compute_shape_increment`:

* Counter columns (``total_events``, ``user_msgs``, …) → integer
  *delta* to add to the existing value. The UPSERT INSERTs the value
  on the first batch and ``SET col = col + EXCLUDED.col`` on
  subsequent batches.
* Token columns (``total_input_tokens``, …) → integer delta, same
  semantics as counters but BIGINT-sized.
* Rolled-up labels (``dominant_model``) → string replacement
  candidate. The repository's UPSERT picks ``COALESCE(EXCLUDED,
  existing)`` so we never overwrite a known model with null mid-batch.

Stuck-loop detection (:func:`stuck_loop_check`) implements
ADR-0023 / Decision 5: threshold = 3 consecutive identical
``(tool_name_canonical, tool_call_input_hash)`` tool calls, or 3
consecutive bash-class errors (``tool_name_canonical == 'shell'``
AND ``error_type IS NOT NULL``). The caller passes the most recent
N facts (Phase 3 default: 10) and we walk them in
``occurred_at`` order. Returns the canonical tool name where the
loop is observed so the column can attribute the anomaly without
re-scanning fact_events at read time.

Distinct-tracking columns (``distinct_tools_used`` /
``distinct_skills_used``) are intentionally **NOT** carried by the
per-batch increment. They're recomputed at read time via the
fact_events table (cheap aggregate with the per-tool index) and
recomputed in full by the backfill script — incrementally counting
"distinct" values across batches would require carrying the
per-session set in memory which doesn't compose under the
synchronous-derivation contract. Same logic for
``files_touched_count``: the increment counts files-touched-in-this-batch
under the simplifying assumption (acknowledged here, addressed in
Phase 4 via the continuous aggregate) that overlap across batches
is rare enough not to skew the rollup.

This is a deliberate trade — the live counter is a fast advisory; the
nightly continuous-aggregate from Phase 4 will be the authoritative
read for the distinct columns. The backfill script computes them
exactly via SQL ``COUNT(DISTINCT)`` and stamps the truth back so a
fresh recompute is idempotent.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from neura.telemetry.derivation import FactEvent

# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------

# Number of consecutive identical / bash-error events that trips the
# stuck-loop detector (ADR-0023 Decision 5). Two-in-a-row is a normal
# retry pattern; three is the smallest count that's statistically rare
# enough to be a useful signal.
STUCK_LOOP_THRESHOLD = 3

# Canonical tool name that flags a "shell" event — the bash-error
# detector keys off this. Sourced from migration ``003_tool_taxonomy``:
# both Claude's ``Bash`` and Codex's ``exec_command`` canonicalise to
# ``shell``.
_SHELL_CANONICAL = "shell"


# ---------------------------------------------------------------------------
# Public API — shape increment
# ---------------------------------------------------------------------------


def compute_shape_increment(facts: Iterable[FactEvent]) -> dict[str, Any]:
    """Compute the per-batch delta to apply to ``telemetry_fact_sessions``.

    Walks ``facts`` once and accumulates counts. Returns a dict keyed
    on ``telemetry_fact_sessions`` column names. Counter columns hold
    integer deltas (add to existing); ``dominant_model`` holds a
    candidate replacement string the UPSERT will accept via COALESCE.

    Special columns the caller carries separately (NOT in the
    returned dict):

    * ``session_id`` / ``user_id`` / ``provider`` / ``repo_name`` /
      ``branch`` — these come from the parent session row, not the
      fact stream. The repository owns those.
    * ``started_at`` — set on first INSERT only, never updated.
    * ``ended_at`` — the repository computes
      ``GREATEST(existing, MAX(facts.occurred_at))`` outside this
      function.
    * ``distinct_tools_used`` / ``distinct_skills_used`` /
      ``files_touched_count`` — see module docstring; per-batch
      distinct counts don't compose, so the live path under-counts
      and the backfill is authoritative. We carry a *batch-local*
      distinct count for these here, so the first batch lands
      something useful; subsequent batches will overshoot if a tool
      repeats across batches, and the cron compaction in Phase 4
      reconciles.

    Empty input returns a no-op dict (all zeros, no model). Callers
    can short-circuit on that.
    """
    delta: dict[str, Any] = {
        "total_events": 0,
        "user_msgs": 0,
        "user_turn_count": 0,
        "asst_msgs": 0,
        "tool_calls": 0,
        "tool_results": 0,
        "files_touched_count": 0,
        "lines_edited_total": 0,
        "distinct_tools_used": 0,
        "distinct_skills_used": 0,
        "subagent_count": 0,
        "hook_block_count": 0,
        "tool_denial_count": 0,
        "interruption_count": 0,
        "plan_update_count": 0,
        "slash_commands_count": 0,
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "total_cache_read_tokens": 0,
        "total_cache_create_tokens": 0,
        "dominant_model": None,
        "max_occurred_at": None,
    }

    # Per-batch sets for the distinct-bucket columns. The repository
    # uses these as the per-batch contribution; the cross-batch
    # accuracy lives in the backfill / continuous aggregate path.
    seen_tools: set[str] = set()
    seen_skills: set[str] = set()
    seen_files: set[str] = set()
    model_counts: dict[str, int] = {}

    max_at: datetime | None = None

    for fact in facts:
        delta["total_events"] += 1

        # ------------------------------------------------------------
        # Event-type bucketing. Mirrors the 12-type CHECK in
        # migration ``001`` so a new daemon event type fails loudly
        # at the DB layer if we forget to map it here.
        # ------------------------------------------------------------
        event_type = fact.event_type
        if event_type == "user_message":
            delta["user_msgs"] += 1
            # A user_message that ISN'T a tool_result block-bearing
            # turn is a real "user turn". Approximate that as
            # "user_message without an error_type set by a tool_result
            # roll-up". The derivation marks ``error_type='tool_error'``
            # on user_message rows whose payload carries a failing
            # tool_result; treating those as turn-bumpers double-counts.
            # See event.py::_extract_claude_user.
            if fact.error_type != "tool_error":
                delta["user_turn_count"] += 1
        elif event_type == "assistant_message":
            delta["asst_msgs"] += 1
        elif event_type == "tool_call":
            delta["tool_calls"] += 1
        elif event_type == "tool_result":
            delta["tool_results"] += 1
        elif event_type == "subagent_spawn":
            delta["subagent_count"] += 1
        elif event_type == "interruption":
            delta["interruption_count"] += 1
        elif event_type == "plan_update":
            delta["plan_update_count"] += 1
        elif event_type == "tool_denial":
            delta["tool_denial_count"] += 1
        elif event_type == "hook_event":
            # hook_block_count counts hook_event rows whose outcome is
            # one of the blocking-error labels. Non-blocking errors and
            # plain success rows don't count toward the "block" rollup.
            if fact.hook_outcome == "hook_blocking_error":
                delta["hook_block_count"] += 1
        # ``system_message`` / ``permission_mode_change`` /
        # ``agent_question`` carry no per-session shape contribution
        # today; they ride the ``total_events`` count.

        # ------------------------------------------------------------
        # Slash command + skill rollups.
        # ------------------------------------------------------------
        if fact.slash_command is not None:
            delta["slash_commands_count"] += 1
        if fact.skill_name is not None:
            seen_skills.add(fact.skill_name)

        # ------------------------------------------------------------
        # Tool + file rollups.
        # ------------------------------------------------------------
        if fact.tool_name_canonical is not None:
            seen_tools.add(fact.tool_name_canonical)
        if fact.file_path is not None:
            seen_files.add(fact.file_path)

        # ------------------------------------------------------------
        # Token rollups. None-safe; the per-event extractor only sets
        # tokens on assistant_message + the rare codex frame.
        # ------------------------------------------------------------
        if fact.input_tokens:
            delta["total_input_tokens"] += int(fact.input_tokens)
        if fact.output_tokens:
            delta["total_output_tokens"] += int(fact.output_tokens)
        if fact.cache_read_tokens:
            delta["total_cache_read_tokens"] += int(fact.cache_read_tokens)
        if fact.cache_create_tokens:
            delta["total_cache_create_tokens"] += int(fact.cache_create_tokens)

        # ------------------------------------------------------------
        # Dominant model — the model that issued the most tokens in
        # this batch. Carried as a candidate; the UPSERT decides
        # whether to overwrite the existing dominant via COALESCE.
        # The cross-batch reconciliation lives in the backfill /
        # Phase 4 continuous aggregate path.
        # ------------------------------------------------------------
        model = fact.gen_ai_response_model or fact.gen_ai_request_model
        if model:
            model_counts[model] = (
                model_counts.get(model, 0)
                + int(fact.output_tokens or 0)
                + int(fact.input_tokens or 0)
                + 1
            )

        # ------------------------------------------------------------
        # Timeline — the latest occurred_at in the batch drives the
        # repository's ``ended_at = GREATEST(...)`` update.
        # ------------------------------------------------------------
        if max_at is None or fact.occurred_at > max_at:
            max_at = fact.occurred_at

    delta["distinct_tools_used"] = len(seen_tools)
    delta["distinct_skills_used"] = len(seen_skills)
    delta["files_touched_count"] = len(seen_files)
    delta["max_occurred_at"] = max_at

    if model_counts:
        # argmax by aggregate weight — the model with the most
        # token-weighted contribution in the batch.
        delta["dominant_model"] = max(model_counts, key=lambda k: model_counts[k])

    return delta


# ---------------------------------------------------------------------------
# Public API — stuck-loop detection
# ---------------------------------------------------------------------------


def stuck_loop_check(facts: list[FactEvent]) -> tuple[bool, str | None]:
    """Detect a stuck loop in the trailing portion of a fact stream.

    ADR-0023 / Decision 5: a session is stuck-loop when the per-session
    event stream contains three or more consecutive ``tool_call`` events
    with byte-identical ``(tool_name_canonical, tool_call_input_hash)``.
    A separate bash-error rule fires on three consecutive
    ``tool_name_canonical == 'shell'`` events with non-null ``error_type``.

    Walks the input in ``occurred_at`` order — the caller (the
    repository) passes the trailing window of ~10 most recent fact
    rows, so the bounded ``O(N)`` scan stays cheap. Returns
    ``(True, canonical)`` on the first window that trips the
    detector; ``(False, None)`` otherwise. ``canonical`` is the tool
    name that caused the trip — populates
    ``telemetry_fact_sessions.stuck_loop_tool``.

    Decision rules:

    1. **Identical tool repeat.** Three consecutive rows with the
       same ``(tool_name_canonical, tool_call_input_hash)``. Both
       fields must be non-null — a missing canonical means we don't
       know what the call was, and a missing input hash means the
       call had no arguments to compare. We don't trip on
       ``(None, None)`` runs.

    2. **Bash error loop.** Three consecutive rows where
       ``tool_name_canonical == 'shell'`` AND ``error_type IS NOT
       NULL``. Different commands hitting different errors still
       trip the rule — the signal is "the agent is grinding the
       shell into errors", not "the agent is repeating the same
       command".

    Both rules walk independently in one pass — whichever trips first
    wins. If neither trips, the function returns ``(False, None)``.

    Important: the input list is assumed sorted by ``occurred_at``
    ascending. The repository sorts before calling; the backfill
    script's SQL already returns sorted rows.
    """
    if len(facts) < STUCK_LOOP_THRESHOLD:
        return (False, None)

    # ------------------------------------------------------------------
    # Rule 1: identical tool repeat.
    # ------------------------------------------------------------------
    last_key: tuple[str, str] | None = None
    repeat_count = 0
    for fact in facts:
        canonical = fact.tool_name_canonical
        input_hash = fact.tool_call_input_hash
        if canonical is None or input_hash is None:
            # Reset the streak — a non-tool event between two
            # identical calls breaks the consecutive contract.
            last_key = None
            repeat_count = 0
            continue
        key = (canonical, input_hash)
        if key == last_key:
            repeat_count += 1
            if repeat_count >= STUCK_LOOP_THRESHOLD:
                return (True, canonical)
        else:
            last_key = key
            # The first occurrence of a new key is one in the streak.
            repeat_count = 1

    # ------------------------------------------------------------------
    # Rule 2: bash error loop.
    # ------------------------------------------------------------------
    shell_error_streak = 0
    for fact in facts:
        is_shell_error = (
            fact.tool_name_canonical == _SHELL_CANONICAL and fact.error_type is not None
        )
        if is_shell_error:
            shell_error_streak += 1
            if shell_error_streak >= STUCK_LOOP_THRESHOLD:
                return (True, _SHELL_CANONICAL)
        else:
            shell_error_streak = 0

    return (False, None)
