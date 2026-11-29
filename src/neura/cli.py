"""Neura command-line entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from neura.codex.cli import register_codex_parser, run_codex_command
from neura.docs_cli import register_docs_parser, run_docs_command
from neura.eval.brainbench import EvalThresholds, evaluate_cases, load_qrels, misses_thresholds
from neura.mesh.cli import register_mesh_parser, run_mesh_command
from neura.sessions.cli import register_sessions_parser, run_sessions_command
from neura.sessions.workbench_client import (
    register_mcp_parser,
    register_workbench_parser,
    run_mcp_command,
    run_workbench_command,
)


def main(argv: list[str] | None = None) -> None:
    """Run the Neura CLI."""
    parser = argparse.ArgumentParser(prog="neura")
    subparsers = parser.add_subparsers(dest="command", required=True)
    eval_parser = subparsers.add_parser("eval", help="Run org-brain retrieval evals")
    eval_parser.add_argument(
        "--qrels",
        default="tests/fixtures/qrels.jsonl",
        help="Path to BrainBench-style qrels JSONL",
    )
    eval_parser.add_argument("--k", type=int, default=5, help="Evaluation cutoff")
    eval_parser.add_argument("--min-p-at-5", type=float, default=0.45)
    eval_parser.add_argument("--min-r-at-5", type=float, default=0.95)
    eval_parser.add_argument("--max-leak-rate", type=float, default=0.01)
    eval_parser.add_argument(
        "--report-only",
        action="store_true",
        help="Emit metrics but do not fail non-zero on threshold misses",
    )
    eval_parser.add_argument(
        "--allow-unsafe-results",
        action="store_true",
        help=(
            "Do not filter invisible chunks before metric calculation; "
            "useful for leak-rate canaries"
        ),
    )
    register_docs_parser(subparsers)
    register_codex_parser(subparsers)
    register_sessions_parser(subparsers)
    register_mesh_parser(subparsers)
    register_workbench_parser(subparsers)
    register_mcp_parser(subparsers)
    args = parser.parse_args(argv)

    if args.command == "eval":
        exit_code = asyncio.run(_run_eval(args))
        raise SystemExit(exit_code)
    if args.command == "docs":
        raise SystemExit(run_docs_command(args))
    if args.command == "codex":
        raise SystemExit(run_codex_command(args))
    if args.command == "sessions":
        raise SystemExit(run_sessions_command(args))
    if args.command == "mesh":
        raise SystemExit(run_mesh_command(args))
    if args.command == "workbench":
        raise SystemExit(run_workbench_command(args))
    if args.command == "mcp":
        raise SystemExit(run_mcp_command(args))


async def _run_eval(args: argparse.Namespace) -> int:
    qrels_path = Path(args.qrels)
    cases = load_qrels(qrels_path)
    metrics = await evaluate_cases(
        cases,
        k=args.k,
        enforce_visibility=not args.allow_unsafe_results,
    )
    payload = metrics.as_dict()
    payload["qrels"] = str(qrels_path)
    payload["k"] = args.k
    print(json.dumps(payload, sort_keys=True))

    misses = misses_thresholds(
        metrics,
        EvalThresholds(
            precision_at_5=args.min_p_at_5,
            recall_at_5=args.min_r_at_5,
            leak_rate=args.max_leak_rate,
        ),
    )
    if misses and not args.report_only:
        print(f"neura eval failed thresholds: {', '.join(misses)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    main()
