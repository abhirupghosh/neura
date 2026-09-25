"""Pure productivity-metric math for the dashboard (project 032).

No I/O. :mod:`neura.telemetry.productivity_derivation` feeds these
functions rows read from the telemetry DB and writes what they return;
the API layer uses :func:`summarize_person` and the percentile helper.

Every rule here is a port of the offline ``team-productivity-report``
script (``build_report.py``), whose numbers were checked by hand against
production data. Where that script has a quirk (the percentile index, the
per-session dedup key, the question-answer regexes) it is kept on purpose
so the dashboard reproduces the workbook; each quirk is called out inline.

Timestamps are unix epoch seconds (``float``) throughout; hours are
aware UTC ``datetime`` values truncated to the hour.
"""

from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from neura.telemetry.prompt_classifier import (
    HUMAN_CLASSES,
    classify_message,
    classify_session,
    extract_user_text,
)

ENGAGED_GAP_SEC = 15 * 60
ENGAGED_TAIL_SEC = 5 * 60

ASK_TOOL_NAMES: tuple[str, ...] = (
    "AskUserQuestion",
    "request_user_input",
    "request_user_input_async",
    "ask_user_question",
    "ExitPlanMode",
    "exit_plan_mode",
)
PLAN_APPROVAL_TOOLS = frozenset({"exitplanmode", "exit_plan_mode"})
SUBAGENT_CLASSES = frozenset({"claude_subagent_transcript", "subagent_session"})
HEADLESS_CLASSES = frozenset({"headless_agent", "grok_agent", "guardian_review"})
STEERED_CLASS = "interactive"
NO_PROMPT_CLASS = "interactive_no_prompt"

AGENT_MARKERS: tuple[str, ...] = (
    "Generated with [Claude Code]",
    "Generated with Claude Code",
    "Codex",
    "claude.ai/code/session",
    "Co-Authored-By: Claude",
    "\U0001f916",
)

# Hourly metrics stored in ``telemetry_productivity_hourly``.
HOURLY_INT_METRICS: tuple[str, ...] = (
    "human_prompts",
    "slash_commands",
    "prompt_chars",
    "prompt_words",
    "distinct_sessions_steered",
    "sessions_started_steered",
    "engaged_minutes",
    "agent_minutes_steered",
    "agent_minutes_background",
    "peak_concurrent_steered",
    "parallel_minutes_2plus",
    "subagent_runs",
    "headless_runs",
    "agent_questions_asked",
    "agent_questions_answered",
)
HOURLY_FLOAT_METRICS: tuple[str, ...] = (
    "agent_run_minutes_after_prompts",
    "human_wait_minutes",
    "question_answer_minutes",
)
HOURLY_METRICS: tuple[str, ...] = HOURLY_INT_METRICS + HOURLY_FLOAT_METRICS
# Rolled up with max, not sum (per user); the org series takes the max of
# the per-user values, as the report does.
MAX_METRICS = frozenset({"peak_concurrent_steered"})


# ---------------------------------------------------------------- helpers


def pct(values: Iterable[float | None], q: float) -> float | None:
    """The report's percentile: ``sorted[min(n - 1, int(q * n))]``, Nones dropped.

    Not the textbook nearest-rank definition (the median of ten values is
    the sixth, not the fifth); kept so dashboard numbers match the workbook.
    """
    a = sorted(v for v in values if v is not None)
    if not a:
        return None
    return a[min(len(a) - 1, int(q * len(a)))]


def length_bucket(chars: int) -> str:
    for limit, label in (
        (20, "a. <20 chars"),
        (80, "b. 20-79"),
        (200, "c. 80-199"),
        (500, "d. 200-499"),
        (1500, "e. 500-1499"),
        (5000, "f. 1.5k-5k"),
    ):
        if chars < limit:
            return label
    return "g. 5k+"


def repo_label(repo_name: str | None, cwd: str | None) -> str:
    if repo_name:
        return repo_name
    trimmed = (cwd or "").rstrip("/")
    return "(no repo) " + (trimmed.split("/")[-1] if trimmed else "-")


def hour_of(ts: float) -> datetime:
    """UTC hour bucket for an epoch-second timestamp."""
    return datetime.fromtimestamp(int(ts // 3600) * 3600, UTC)


def preview(text: str, limit: int = 160) -> str:
    return re.sub(r"\s+", " ", text or "")[:limit]


def is_agent_marked(body: str | None) -> bool:
    return bool(body) and any(m in body for m in AGENT_MARKERS)


# ---------------------------------------------------------------- sessions


@dataclass(frozen=True)
class SessionInput:
    id: str
    user_id: str
    tool: str
    kind: str | None = None
    originator: str | None = None
    cwd: str | None = None
    repo_owner: str | None = None
    repo_name: str | None = None


@dataclass(frozen=True)
class UserLine:
    """One raw ``user_message`` event: epoch seconds + payload."""

    ts: float
    payload: Mapping[str, Any]


@dataclass
class PromptFact:
    prompt_index: int
    ts: float
    kind: str
    chars: int
    words: int
    length_bucket: str
    agent_run_sec: float
    human_wait_sec: float | None
    preview: str
    #: Full prompt text (not stored in ``telemetry_fact_prompts``; read by the
    #: prompt-quality derivation so its features key on the same prompt_index).
    text: str = field(default="", repr=False)


@dataclass
class SessionFacts:
    session: SessionInput
    session_class: str
    repo_label: str
    active_minutes: list[int]
    prompts: list[PromptFact] = field(default_factory=list)

    @property
    def first_active_ts(self) -> float | None:
        return self.active_minutes[0] * 60 if self.active_minutes else None

    @property
    def last_active_ts(self) -> float | None:
        return (self.active_minutes[-1] + 1) * 60 if self.active_minutes else None


def compact_user_payload(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Shrink a raw ``user_message`` payload to what the classifier reads.

    Returns ``None`` for a tool result (never a prompt). The extracted text
    replaces the content blocks, so images and long tool output are not kept
    in memory while a batch of sessions is derived; running
    :func:`extract_user_text` on the result yields the same text again.
    """
    text, is_tool_result = extract_user_text(payload)
    if is_tool_result:
        return None
    inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
    return {
        "type": payload.get("type"),
        "payload": {"type": inner.get("type"), "synthetic_reason": inner.get("synthetic_reason")},
        "isSidechain": payload.get("isSidechain"),
        "agentId": payload.get("agentId"),
        "isMeta": payload.get("isMeta"),
        "synthetic_reason": payload.get("synthetic_reason"),
        "userType": payload.get("userType"),
        "message": text,
    }


def derive_session(
    session: SessionInput,
    lines: Iterable[UserLine],
    active_minutes: Iterable[int],
) -> SessionFacts:
    """Classify a session and extract its human prompts with run / wait times.

    ``active_minutes`` are epoch minutes with any event of the session.
    """
    msgs: list[tuple[float, str, Mapping[str, Any]]] = []
    for line in lines:
        text, is_tool_result = extract_user_text(line.payload)
        if is_tool_result:
            continue
        msgs.append((line.ts, text, line.payload))
    msgs.sort(key=lambda m: m[0])
    act = sorted(set(int(m) for m in active_minutes))

    cls: str = classify_session(
        tool=session.tool,
        kind=session.kind,
        originator=session.originator,
        messages=[(t, p) for _, t, p in msgs],
    )
    picked: list[tuple[float, str, str]] = []
    if cls == STEERED_CLASS:
        seen: set[tuple[str, int]] = set()
        for ts, text, payload in msgs:
            c = classify_message(tool=session.tool, text=text, payload=payload)
            if c not in HUMAN_CLASSES:
                continue
            # The report dedups on the first 200 chars within a 3 s window
            # (Python's banker's rounding included).
            key = (text[:200], round(ts / 3))
            if key in seen:
                continue
            seen.add(key)
            picked.append((ts, text, c))
        if not picked:
            cls = NO_PROMPT_CLASS

    facts = SessionFacts(
        session=session,
        session_class=cls,
        repo_label=repo_label(session.repo_name, session.cwd),
        active_minutes=act,
    )
    for i, (ts, text, c) in enumerate(picked):
        nxt = picked[i + 1][0] if i + 1 < len(picked) else None
        start_minute = int(ts // 60)
        inside = [x for x in act if x >= start_minute and (nxt is None or x < nxt // 60)]
        end = (max(inside) + 1) * 60 if inside else ts
        if nxt is not None:
            end = min(max(end, ts), nxt)
        facts.prompts.append(
            PromptFact(
                prompt_index=i + 1,
                ts=ts,
                kind=c,
                chars=len(text),
                words=len(text.split()),
                length_bucket=length_bucket(len(text)),
                agent_run_sec=end - ts,
                human_wait_sec=(nxt - end) if nxt is not None else None,
                preview=preview(text),
                text=text,
            )
        )
    return facts


# ---------------------------------------------------------------- questions


@dataclass
class QuestionFact:
    source_event_id: str
    ts: float
    tool_name: str
    tool_call_id: str | None
    is_plan_approval: bool
    in_subagent: bool
    questions: int
    options: int
    answered: bool
    answered_ts: float | None
    answer_latency_sec: float | None
    rejected: bool
    answer_chars: int
    picked_first_option: bool
    custom_answer: bool
    question_preview: str
    answer_preview: str


_Q_KEY_RE = re.compile(r'\\?"question\\?"\s*:')
_LABEL_RE = re.compile(r'\\?"label\\?"\s*:\s*\\?"([^"\\]{1,80})')
_ANSWERED_RE = re.compile(r"(User has answered[^\"]*?:.*?)(?:\\n\\n|\"}|$)")
_OUTPUT_RE = re.compile(r'\\?"(?:output|content)\\?"\s*:\s*\\?"(.{0,600})')
_REJECTED_RE = re.compile(r"user (doesn't want|rejected|declined)|tool use was rejected", re.I)
_QUESTION_TEXT_RE = re.compile(r'question\\?"\s*:\s*\\?"([^"\\]{0,200})')
_ESCAPES_RE = re.compile(r"\\[nt]|\s+")
_ANSWER_PAIR_RE = re.compile(r'"([^"]*)"\s*=\s*"([^"]*)"')


def pair_answers(
    call_ids: Sequence[str],
    candidates: Iterable[tuple[float, str]],
) -> dict[str, tuple[float, str]]:
    """Pair tool-call ids with the first later event that answers them.

    ``candidates`` are ``(epoch_ts, payload_text)`` for the session's
    user-message / tool-result / response-item / event-msg events, in time
    order. An event answers a call when its text contains the call id and
    looks like a result (``tool_result`` or ``output`` appears in it) — the
    report's rule. The stored answer text is the first 2500 characters.
    """
    answers: dict[str, tuple[float, str]] = {}
    ids = [c for c in call_ids if c]
    for ts, text in candidates:
        if "tool_result" not in text and "output" not in text:
            continue
        for cid in ids:
            if cid not in answers and cid in text:
                answers[cid] = (ts, text[:2500])
    return answers


def derive_question(
    *,
    source_event_id: str,
    ts: float,
    tool_name: str,
    tool_call_id: str | None,
    is_sidechain: bool | None,
    call_payload: Mapping[str, Any] | str,
    answer: tuple[float, str] | None,
) -> QuestionFact:
    """Parse one agent-question tool call and its paired answer (if any)."""
    call = call_payload if isinstance(call_payload, str) else json.dumps(call_payload)
    call = call[:3000]
    n_questions = max(1, len(_Q_KEY_RE.findall(call)))
    labels = _LABEL_RE.findall(call)
    ans = answer[1] if answer else ""
    atext = ""
    m = _ANSWERED_RE.search(ans)
    if m:
        atext = m.group(1)
    elif ans:
        m = _OUTPUT_RE.search(ans)
        atext = m.group(1) if m else ""
    # Claude's wrapper echoes each question: ``"<question>"="<answer>"``. Judge
    # the pick on the selected answer(s) only; a first-option label that
    # appears inside the echoed question is not a pick. Other formats fall
    # back to the whole extracted text.
    picked = _ANSWER_PAIR_RE.findall(atext.replace('\\"', '"'))
    if picked:
        atext = "; ".join(value for _question, value in picked)
        first_opt = bool(labels) and any(v.strip() == labels[0] for _q, v in picked)
    else:
        first_opt = bool(labels) and labels[0] in atext
    q_match = _QUESTION_TEXT_RE.search(call)
    latency = (answer[0] - ts) if answer else None
    return QuestionFact(
        source_event_id=source_event_id,
        ts=ts,
        tool_name=tool_name,
        tool_call_id=tool_call_id,
        is_plan_approval=tool_name.lower() in PLAN_APPROVAL_TOOLS,
        in_subagent=bool(is_sidechain),
        questions=n_questions,
        options=len(labels),
        answered=answer is not None,
        answered_ts=answer[0] if answer else None,
        answer_latency_sec=latency,
        rejected=bool(_REJECTED_RE.search(ans)),
        answer_chars=len(atext),
        picked_first_option=first_opt,
        custom_answer="other" in atext.lower() and not first_opt,
        question_preview=_ESCAPES_RE.sub(" ", q_match.group(1) if q_match else "")[:160],
        answer_preview=_ESCAPES_RE.sub(" ", atext)[:160],
    )


# ---------------------------------------------------------------- hourly rollup


@dataclass(frozen=True)
class HourlySession:
    session_id: str
    session_class: str
    active_minutes: Sequence[int]


@dataclass(frozen=True)
class HourlyPrompt:
    session_id: str
    ts: float
    kind: str
    chars: int
    words: int
    agent_run_sec: float
    human_wait_sec: float | None
    prompt_index: int


@dataclass(frozen=True)
class HourlyQuestion:
    ts: float
    answered: bool
    answer_latency_sec: float | None


def engaged_blocks(prompt_ts: Iterable[float], gap_sec: int = ENGAGED_GAP_SEC) -> list[tuple]:
    """Merge prompt timestamps into ``(start, end)`` blocks while gaps <= ``gap_sec``."""
    pts = sorted(prompt_ts)
    if not pts:
        return []
    blocks: list[tuple[float, float]] = []
    a = b = pts[0]
    for t in pts[1:]:
        if t - b > gap_sec:
            blocks.append((a, b))
            a = t
        b = t
    blocks.append((a, b))
    return blocks


def compute_user_hourly(
    sessions: Iterable[HourlySession],
    prompts: Iterable[HourlyPrompt],
    questions: Iterable[HourlyQuestion],
    *,
    gap_sec: int = ENGAGED_GAP_SEC,
) -> dict[datetime, dict[str, float]]:
    """One user's ``hour -> metrics`` map (UTC hours), the report's ``hours`` table.

    The caller restricts the result to the hours it is rewriting; inputs
    should reach back far enough (a day is plenty) that engaged blocks
    crossing the window start are merged correctly.
    """
    hours: dict[datetime, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    minute_sessions: Counter[int] = Counter()
    for s in sessions:
        act = sorted(s.active_minutes)
        steered = s.session_class == STEERED_CLASS
        for mi in act:
            h = hours[hour_of(mi * 60)]
            if steered:
                h["agent_minutes_steered"] += 1
                minute_sessions[mi] += 1
            else:
                h["agent_minutes_background"] += 1
        if act and s.session_class in SUBAGENT_CLASSES:
            hours[hour_of(act[0] * 60)]["subagent_runs"] += 1
        if act and s.session_class in HEADLESS_CLASSES:
            hours[hour_of(act[0] * 60)]["headless_runs"] += 1

    prompt_list = list(prompts)
    steered_by_hour: dict[datetime, set[str]] = defaultdict(set)
    for p in prompt_list:
        hk = hour_of(p.ts)
        h = hours[hk]
        h["human_prompts"] += 1
        h["prompt_chars"] += p.chars
        h["prompt_words"] += p.words
        h["slash_commands"] += p.kind == "slash"
        h["agent_run_minutes_after_prompts"] += round(p.agent_run_sec / 60, 2)
        if p.human_wait_sec is not None:
            h["human_wait_minutes"] += round(p.human_wait_sec / 60, 2)
        if p.prompt_index == 1:
            h["sessions_started_steered"] += 1
        steered_by_hour[hk].add(p.session_id)
    for hk, sids in steered_by_hour.items():
        hours[hk]["distinct_sessions_steered"] = len(sids)

    for mi, n in minute_sessions.items():
        h = hours[hour_of(mi * 60)]
        h["peak_concurrent_steered"] = max(h["peak_concurrent_steered"], n)
        h["parallel_minutes_2plus"] += n >= 2

    for a, b in engaged_blocks((p.ts for p in prompt_list), gap_sec):
        t = a
        while t < b + ENGAGED_TAIL_SEC:
            hours[hour_of(t)]["engaged_minutes"] += 1
            t += 60

    for q in questions:
        h = hours[hour_of(q.ts)]
        h["agent_questions_asked"] += 1
        h["agent_questions_answered"] += bool(q.answered)
        if q.answer_latency_sec is not None:
            h["question_answer_minutes"] += q.answer_latency_sec / 60

    return {hk: {m: float(v.get(m, 0)) for m in HOURLY_METRICS} for hk, v in hours.items()}


# ---------------------------------------------------------------- summary


def _r(value: float | None, ndigits: int | None = None) -> float | None:
    if value is None:
        return None
    return round(value, ndigits) if ndigits is not None else round(value)


def _ratio(num: float, den: float, ndigits: int | None) -> float | None:
    return _r(num / den, ndigits) if den else None


def prompt_stats(prompts: Iterable[Mapping[str, Any]], local_date: Any) -> dict[str, Any]:
    """One person's prompt aggregates over a window.

    The Python reference for
    :meth:`neura.db.repositories.productivity_repo.ProductivityRepository.summary_prompt_stats`,
    which computes the same keys in SQL so the summary never loads prompt rows.
    Percentiles are of the raw seconds; :func:`summarize_stats` converts them
    to minutes (rounding is monotonic, so ``round(pct(x))`` equals the
    report's ``pct(round(x))``).

    ``prompts`` rows carry ``occurred_at`` (aware datetime), ``session_id``,
    ``kind``, ``chars``, ``words``, ``agent_run_sec`` and ``human_wait_sec``;
    ``local_date`` maps a datetime to the caller's local date.
    """
    rows = list(prompts)
    chars = [int(p["chars"]) for p in rows]
    per_s = list(Counter(p["session_id"] for p in rows).values())
    run = [float(p["agent_run_sec"]) for p in rows]
    wait = [
        float(p["human_wait_sec"]) if p.get("human_wait_sec") is not None else None for p in rows
    ]
    return {
        "n": len(rows),
        "active_days": len({local_date(p["occurred_at"]) for p in rows}),
        "slash": sum(p["kind"] == "slash" for p in rows),
        "chars_sum": sum(chars),
        "chars_p50": pct(chars, 0.5),
        "chars_p90": pct(chars, 0.9),
        "words_p50": pct([int(p["words"]) for p in rows], 0.5),
        "over_500": sum(c >= 500 for c in chars),
        "under_20": sum(c < 20 for c in chars),
        "sessions": len(per_s),
        "per_session_p50": pct(per_s, 0.5),
        "per_session_p90": pct(per_s, 0.9),
        "run_sec_p50": pct(run, 0.5),
        "run_sec_p90": pct(run, 0.9),
        "wait_sec_p50": pct(wait, 0.5),
        "wait_sec_p75": pct(wait, 0.75),
    }


def question_stats(questions: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """One person's agent-question aggregates (reference for the SQL version).

    Rows carry ``session_class``, ``is_plan_approval``, ``answered``,
    ``answer_latency_sec`` and ``picked_first_option``. Only non-plan
    questions in steered sessions count as asks.
    """
    rows = list(questions)
    asks = [q for q in rows if not q["is_plan_approval"] and q["session_class"] == STEERED_CLASS]
    answered = [q for q in asks if q["answered"]]
    return {
        "asks": len(asks),
        "answered": len(answered),
        "latency_sec_p50": pct(
            [
                float(q["answer_latency_sec"])
                for q in asks
                if q.get("answer_latency_sec") is not None
            ],
            0.5,
        ),
        "picked_first": sum(bool(q["picked_first_option"]) for q in answered),
        "plan_approvals": sum(bool(q["is_plan_approval"]) for q in rows),
    }


EMPTY_PROMPT_STATS: dict[str, Any] = prompt_stats([], lambda d: d)
EMPTY_QUESTION_STATS: dict[str, Any] = question_stats([])


def _minutes2(sec: Any) -> float | None:
    return None if sec is None else round(float(sec) / 60, 2)


def summarize_stats(
    *,
    prompts: Mapping[str, Any],
    questions: Mapping[str, Any],
    session_classes: Mapping[str, int],
    engaged_minutes: float,
    agent_minutes: float,
    prs: Sequence[Mapping[str, Any]],
    issues_opened: int | None,
    prs_reviewed_for_others: int | None,
) -> dict[str, float | None]:
    """The headline metrics for one person from pre-aggregated inputs.

    ``prompts`` / ``questions`` are :func:`prompt_stats` /
    :func:`question_stats` shaped (or the SQL rows with the same keys);
    ``session_classes`` counts sessions active in the window by class.
    ``prs`` are authored PRs created in the window: ``created_at``,
    ``merged_at``, ``additions``, ``deletions``, ``comments``,
    ``review_threads``, ``reviews``, ``body``. GitHub fields are ``None``
    when the person has no GitHub login mapped.
    """
    n = int(prompts["n"] or 0)
    nd = int(prompts["active_days"] or 0)
    n_sessions = int(prompts["sessions"] or 0)
    eng = engaged_minutes / 60
    agent_all = agent_minutes / 60
    asks = int(questions["asks"] or 0)
    answered = int(questions["answered"] or 0)
    has_gh = issues_opened is not None
    merged = [r for r in prs if r.get("merged_at")]
    hours_to_merge = [
        round((r["merged_at"] - r["created_at"]).total_seconds() / 3600, 1)
        for r in merged
        if r.get("created_at")
    ]

    def gh(value: Any) -> Any:
        return value if has_gh else None

    def mean_of(key: str) -> float | None:
        return _r(statistics.mean(r[key] or 0 for r in prs), 1) if prs else None

    return {
        "active_days": nd,
        "human_prompts": n,
        "prompts_per_active_day": _ratio(n, nd, 1),
        "slash_commands": int(prompts["slash"] or 0),
        "prompt_chars_median": prompts["chars_p50"],
        "prompt_chars_mean": _r(int(prompts["chars_sum"]) / n) if n else None,
        "prompt_chars_p90": prompts["chars_p90"],
        "prompt_words_median": prompts["words_p50"],
        "prompts_over_500_chars_pct": _ratio(100 * int(prompts["over_500"] or 0), n, 1),
        "prompts_under_20_chars_pct": _ratio(100 * int(prompts["under_20"] or 0), n, 1),
        "total_chars_typed": int(prompts["chars_sum"] or 0),
        "steered_sessions": n_sessions,
        "steered_sessions_per_active_day": _ratio(n_sessions, nd, 1),
        "prompts_per_session_median": prompts["per_session_p50"],
        "prompts_per_session_mean": _r(n / n_sessions, 1) if n_sessions else None,
        "prompts_per_session_p90": prompts["per_session_p90"],
        "subagent_runs": sum(int(session_classes.get(c, 0)) for c in SUBAGENT_CLASSES),
        "headless_agent_runs": sum(int(session_classes.get(c, 0)) for c in HEADLESS_CLASSES),
        "agent_run_per_prompt_median_min": _minutes2(prompts["run_sec_p50"]),
        "agent_run_per_prompt_p90_min": _minutes2(prompts["run_sec_p90"]),
        "human_wait_median_min": _minutes2(prompts["wait_sec_p50"]),
        "human_wait_p75_min": _minutes2(prompts["wait_sec_p75"]),
        "engaged_hours": _r(eng, 1),
        "engaged_hours_per_active_day": _ratio(eng, nd, 1),
        "agent_hours_all_sessions": _r(agent_all, 1),
        "agent_hours_per_engaged_hour": _ratio(agent_all, eng, 1),
        "agent_questions_asked": asks,
        "questions_per_100_prompts": _ratio(100 * asks, n, 1),
        "questions_answered_pct": _ratio(100 * answered, asks, None),
        "question_answer_latency_median_min": _minutes2(questions["latency_sec_p50"]),
        "picked_first_option_pct": (
            _r(100 * int(questions["picked_first"] or 0) / answered) if answered else None
        ),
        "plan_approvals": int(questions["plan_approvals"] or 0),
        "prs_opened": gh(len(prs)),
        "prs_merged": gh(len(merged)),
        "prs_merged_per_active_day": gh(_ratio(len(merged), nd, 2)),
        "median_hours_to_merge": gh(pct(hours_to_merge, 0.5)),
        "merged_lines_changed": gh(
            sum(int(r.get("additions") or 0) + int(r.get("deletions") or 0) for r in merged)
        ),
        "comments_per_pr_mean": gh(mean_of("comments")),
        "review_threads_per_pr_mean": gh(mean_of("review_threads")),
        "reviews_per_pr_mean": gh(mean_of("reviews")),
        "agent_marked_prs_pct": gh(
            _r(100 * sum(is_agent_marked(r.get("body")) for r in prs) / len(prs)) if prs else None
        ),
        "issues_opened": issues_opened,
        "prs_reviewed_for_others": prs_reviewed_for_others,
        "merged_prs_per_engaged_hour": gh(_ratio(len(merged), eng, 2)),
        "prompts_per_merged_pr": gh(_ratio(n, len(merged), 1)),
    }


def summarize_person(
    *,
    prompts: Sequence[Mapping[str, Any]],
    sessions: Sequence[Mapping[str, Any]],
    questions: Sequence[Mapping[str, Any]],
    engaged_minutes: float,
    agent_minutes: float,
    prs: Sequence[Mapping[str, Any]],
    issues_opened: int | None,
    prs_reviewed_for_others: int | None,
    local_date: Any,
) -> dict[str, float | None]:
    """The headline metrics for one person from raw fact rows (the reference path).

    ``sessions`` rows carry ``session_class``; see :func:`prompt_stats`,
    :func:`question_stats` and :func:`summarize_stats` for the rest.
    """
    return summarize_stats(
        prompts=prompt_stats(prompts, local_date),
        questions=question_stats(questions),
        session_classes=Counter(s["session_class"] for s in sessions),
        engaged_minutes=engaged_minutes,
        agent_minutes=agent_minutes,
        prs=prs,
        issues_opened=issues_opened,
        prs_reviewed_for_others=prs_reviewed_for_others,
    )


SUMMARY_KEYS: tuple[str, ...] = (
    "active_days",
    "human_prompts",
    "prompts_per_active_day",
    "slash_commands",
    "prompt_chars_median",
    "prompt_chars_mean",
    "prompt_chars_p90",
    "prompt_words_median",
    "prompts_over_500_chars_pct",
    "prompts_under_20_chars_pct",
    "total_chars_typed",
    "steered_sessions",
    "steered_sessions_per_active_day",
    "prompts_per_session_median",
    "prompts_per_session_mean",
    "prompts_per_session_p90",
    "subagent_runs",
    "headless_agent_runs",
    "agent_run_per_prompt_median_min",
    "agent_run_per_prompt_p90_min",
    "human_wait_median_min",
    "human_wait_p75_min",
    "engaged_hours",
    "engaged_hours_per_active_day",
    "agent_hours_all_sessions",
    "agent_hours_per_engaged_hour",
    "agent_questions_asked",
    "questions_per_100_prompts",
    "questions_answered_pct",
    "question_answer_latency_median_min",
    "picked_first_option_pct",
    "plan_approvals",
    "prs_opened",
    "prs_merged",
    "prs_merged_per_active_day",
    "median_hours_to_merge",
    "merged_lines_changed",
    "comments_per_pr_mean",
    "review_threads_per_pr_mean",
    "reviews_per_pr_mean",
    "agent_marked_prs_pct",
    "issues_opened",
    "prs_reviewed_for_others",
    "merged_prs_per_engaged_hour",
    "prompts_per_merged_pr",
    # Project 033 headlines (``insights.summary_headlines``); null when n < 5.
    "clarity_score",
    "satisfied_rate",
    "preventable_comment_share",
)


def finite(value: Any) -> float | None:
    """Coerce a numeric (int / float / Decimal) to a JSON-safe float or None."""
    if value is None:
        return None
    f = float(value)
    return f if math.isfinite(f) else None
