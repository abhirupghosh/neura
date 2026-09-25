"""Export a seeded, stratified hand-labelling sample for the project 033 rules.

Writes four files to a **private** directory: ``--out`` (must not exist yet;
created mode 0700) or, by default, a fresh ``mkdtemp`` directory. Every file
is created 0600 with ``O_EXCL | O_NOFOLLOW``, so a pre-planted file or
symlink is refused rather than followed:

* ``prompts.csv`` / ``prompts.jsonl`` — ~200 human prompts with their full
  text (re-derived from raw events; ``telemetry_fact_prompts`` keeps only a
  preview), the rule outputs (``pred_<rule>``) and blank ``a_<rule>`` /
  ``b_<rule>`` / ``gold_<rule>`` columns for two raters and adjudication.
* ``modes.csv`` / ``modes.jsonl`` — ~200 session failure-mode detections
  (equal quota per mode) plus ``--negatives-per-mode`` sampled
  non-detections, with evidence event ids, details, the session's first
  prompt previews, and blank ``label_a`` / ``label_b`` / ``gold`` columns.

Each row also carries ``inclusion_prob`` / ``weight`` (= 1 / inclusion
probability) so ``score_labels.py`` reports design-weighted precision and
recall (see :mod:`neura.telemetry.labeling`).

Sampling rules: :mod:`neura.telemetry.labeling`. The files contain real
prompt text: keep them out of git and delete them after labelling. Score the
filled files with ``scripts/score_labels.py``.

Usage:

    infisical run -- uv run python scripts/export_labeling_sample.py
    infisical run -- uv run python scripts/export_labeling_sample.py --seed 7 \\
        --since 2026-06-01 --prompts 200 --modes 200 --negatives-per-mode 10
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import os
import stat
import sys
import tempfile
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import asyncpg

from neura.telemetry.labeling import PROMPT_RULES, sample_modes, sample_prompts
from neura.telemetry.productivity import derive_session
from neura.telemetry.productivity_derivation import load_sessions, load_user_lines

logger = logging.getLogger("export_labeling_sample")

#: Modes produced by project 033 rules (the rest reuse older signals).
NEW_RULE_MODES = (
    "correction_loop",
    "retry_spiral",
    "search_loop",
    "thrashing",
    "false_progress",
    "post_compaction_loss",
    "scope_creep",
    "avoidable_question",
)
_FEATURE_COLS = (
    "session_id::text AS session_id, prompt_index, user_id, tool, repo_label, kind, "
    "occurred_at, rule_version, chars, words, length_bin, mood, path_refs, identifier_refs, "
    "has_error_trace, acceptance_criteria, verification, constraints, code_fences, "
    "example_markers, has_repro_steps, link_refs, vague_hits, asks, specificity_score, "
    "matches::text AS matches"
)


def _connect_args(env: str) -> tuple[str, bool | str | None]:
    dsn = os.environ.get(env, "").strip()
    if not dsn:
        raise SystemExit(f"{env} is not set. Run under `infisical run --`.")
    dsn = dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    parsed = urlparse(dsn)
    ssl: bool | str | None
    if "sslmode=disable" in parsed.query or "ssl=disable" in parsed.query:
        ssl = False
    elif "require" in parsed.query or parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        ssl = "require"
    else:
        ssl = None
    return parsed._replace(query="").geturl(), ssl


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Export the project 033 labelling sample.")
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--seed", type=int, default=33)
    p.add_argument("--prompts", type=int, default=200)
    p.add_argument("--per-rule-positives", type=int, default=8)
    p.add_argument("--modes", type=int, default=200)
    p.add_argument("--negatives-per-mode", type=int, default=10)
    p.add_argument("--negative-pool", type=int, default=2000)
    p.add_argument("--include-existing", action="store_true", help="Also sample older signals.")
    p.add_argument("--since", type=date.fromisoformat, default=None)
    return p.parse_args(argv)


async def fetch_prompt_texts(
    conn: Any, keys: Sequence[tuple[str, int]]
) -> dict[tuple[str, int], str]:
    """Full text of each ``(session_id, prompt_index)`` via the productivity picker."""
    sids = sorted({sid for sid, _ in keys})
    out: dict[tuple[str, int], str] = {}
    for i in range(0, len(sids), 50):
        chunk = sids[i : i + 50]
        sessions = await load_sessions(conn, chunk)
        lines = await load_user_lines(conn, chunk)
        for s in sessions:
            for p in derive_session(s, lines.get(s.id, ()), ()).prompts:
                out[(s.id, p.prompt_index)] = p.text
    return out


async def fetch_previews(conn: Any, sids: Sequence[str]) -> dict[str, str]:
    rows = await conn.fetch(
        "SELECT session_id::text AS sid, string_agg(preview, ' | ' ORDER BY prompt_index) AS p "
        "FROM telemetry_fact_prompts WHERE session_id = ANY($1::uuid[]) AND prompt_index <= 3 "
        "GROUP BY session_id",
        list(sids),
    )
    return {r["sid"]: r["p"] or "" for r in rows}


PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600
PRIVACY_WARNING = (
    "WARNING: {path} contains REAL, PRIVATE user prompt text. Keep it on this machine, "
    "never commit or share it, and delete the directory once labelling is scored."
)


def prepare_output_dir(out: Path | None) -> Path:
    """A new directory only this user can read (0700).

    ``None`` -> a fresh ``mkdtemp`` directory (unpredictable name). An explicit
    path must not exist yet (no reuse of a shared / pre-created dir, no
    symlink) and its parent must be a real directory.
    """
    if out is None:
        return Path(tempfile.mkdtemp(prefix="prompt-quality-labels-"))
    if os.path.lexists(out):
        raise SystemExit(f"--out {out} already exists; pass a new path (it is created 0700).")
    parent = out.parent
    if parent.is_symlink() or not parent.is_dir():
        raise SystemExit(f"--out parent {parent} must be an existing real directory.")
    os.mkdir(out, PRIVATE_DIR_MODE)
    os.chmod(out, PRIVATE_DIR_MODE)  # mkdir's mode is masked by the umask
    st = os.lstat(out)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise SystemExit(f"--out {out} is not a directory owned by this user.")
    return out


def _open_private(path: Path, *, newline: str | None = None) -> Any:
    """Create ``path`` 0600; refuse an existing file or a symlink."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, PRIVATE_FILE_MODE)
    os.fchmod(fd, PRIVATE_FILE_MODE)
    return os.fdopen(fd, "w", newline=newline)


def _write(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    with _open_private(path.with_suffix(".csv"), newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in columns})
    with _open_private(path.with_suffix(".jsonl")) as fh:
        for r in rows:
            fh.write(json.dumps({k: r.get(k, "") for k in columns}, default=str) + "\n")


async def _amain(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    out = prepare_output_dir(args.out)
    since = datetime.combine(args.since, datetime.min.time(), tzinfo=UTC) if args.since else None
    dsn, ssl = _connect_args("TELEMETRY_DATABASE_URL")
    conn = await asyncpg.connect(dsn, ssl=ssl, command_timeout=600)
    try:
        feature_rows = [
            dict(r)
            for r in await conn.fetch(
                f"SELECT {_FEATURE_COLS} FROM telemetry_fact_prompt_features "
                "WHERE ($1::timestamptz IS NULL OR occurred_at >= $1)",
                since,
            )
        ]
        prompts = sample_prompts(
            feature_rows,
            n=args.prompts,
            per_rule_positives=args.per_rule_positives,
            seed=args.seed,
        )
        texts = await fetch_prompt_texts(
            conn, [(p["session_id"], int(p["prompt_index"])) for p in prompts]
        )
        for p in prompts:
            p["text"] = texts.get((p["session_id"], int(p["prompt_index"])), "")

        modes = list(NEW_RULE_MODES)
        if args.include_existing:
            modes += ["interruption", "tool_denial", "stuck_loop", "bad_outcome", "rewound_branch"]
        detections = [
            dict(r)
            for r in await conn.fetch(
                "SELECT m.session_id::text AS session_id, m.mode, m.rule_version, m.user_id, "
                "m.tool, m.repo_label, m.count, m.first_at, "
                "m.evidence_event_ids::text[] AS evidence_event_ids, m.details::text AS details "
                "FROM telemetry_fact_session_failure_modes m "
                "WHERE m.mode = ANY($1::text[]) AND m.rule_fired AND ($2::timestamptz IS NULL OR "
                "m.session_id IN (SELECT id FROM telemetry_sessions WHERE last_event_at >= $2))",
                modes,
                since,
            )
        ]
        pool = [
            dict(r)
            for r in await conn.fetch(
                "SELECT q.session_id::text AS session_id, q.user_id, q.tool "
                "FROM telemetry_prompt_quality_sessions q "
                "JOIN telemetry_sessions s ON s.id = q.session_id "
                "WHERE q.session_class = 'interactive' "
                "AND ($1::timestamptz IS NULL OR s.last_event_at >= $1) "
                "ORDER BY md5(q.session_id::text || $2::text) LIMIT $3",
                since,
                str(args.seed),
                args.negative_pool,
            )
        ]
        # True non-detection population per mode (the pool above is a sample of
        # it): interactive sessions in the window minus those where the mode fired.
        interactive_total = await conn.fetchval(
            "SELECT count(*) FROM telemetry_prompt_quality_sessions q "
            "JOIN telemetry_sessions s ON s.id = q.session_id "
            "WHERE q.session_class = 'interactive' "
            "AND ($1::timestamptz IS NULL OR s.last_event_at >= $1)",
            since,
        )
        fired_interactive = {
            r["mode"]: int(r["n"])
            for r in await conn.fetch(
                "SELECT m.mode, count(DISTINCT m.session_id) AS n "
                "FROM telemetry_fact_session_failure_modes m "
                "JOIN telemetry_prompt_quality_sessions q ON q.session_id = m.session_id "
                "JOIN telemetry_sessions s ON s.id = m.session_id "
                "WHERE m.mode = ANY($1::text[]) AND m.rule_fired "
                "AND q.session_class = 'interactive' "
                "AND ($2::timestamptz IS NULL OR s.last_event_at >= $2) GROUP BY m.mode",
                modes,
                since,
            )
        }
        negative_population = {
            mode: max(0, int(interactive_total or 0) - fired_interactive.get(mode, 0))
            for mode in modes
        }
        fired: dict[str, set[str]] = defaultdict(set)
        for d in detections:
            fired[d["mode"]].add(d["session_id"])
        negatives = [
            {**s, "mode": mode}
            for mode in modes
            for s in pool
            if s["session_id"] not in fired[mode]
        ]
        mode_rows = sample_modes(
            detections,
            negatives,
            n=args.modes,
            negatives_per_mode=args.negatives_per_mode,
            seed=args.seed,
            negative_population=negative_population,
        )
        previews = await fetch_previews(conn, sorted({r["session_id"] for r in mode_rows}))
        for r in mode_rows:
            r["prompts_preview"] = previews.get(r["session_id"], "")
            if isinstance(r.get("evidence_event_ids"), list):
                r["evidence_event_ids"] = " ".join(r["evidence_event_ids"])
    finally:
        await conn.close()

    rules = list(PROMPT_RULES)
    prompt_cols = [
        "session_id",
        "prompt_index",
        "user_id",
        "tool",
        "repo_label",
        "occurred_at",
        "rule_version",
        "specificity_score",
        "reason",
        "inclusion_prob",
        "weight",
        "text",
        "matches",
        *[f"pred_{r}" for r in rules],
        *[f"a_{r}" for r in rules],
        *[f"b_{r}" for r in rules],
        *[f"gold_{r}" for r in rules],
        "notes",
    ]
    mode_cols = [
        "session_id",
        "mode",
        "rule_version",
        "user_id",
        "tool",
        "repo_label",
        "reason",
        "inclusion_prob",
        "weight",
        "pred",
        "count",
        "first_at",
        "evidence_event_ids",
        "details",
        "prompts_preview",
        "label_a",
        "label_b",
        "gold",
        "notes",
    ]
    _write(out / "prompts", prompts, prompt_cols)
    _write(out / "modes", mode_rows, mode_cols)
    logger.info(
        "wrote %d prompts and %d mode rows to %s (seed=%d).",
        len(prompts),
        len(mode_rows),
        out,
        args.seed,
    )
    print(PRIVACY_WARNING.format(path=out), file=sys.stderr)
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
