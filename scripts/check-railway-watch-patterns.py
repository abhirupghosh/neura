#!/usr/bin/env python3
"""Check whether a Railway config's watch patterns match a changed-file list."""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
import tomllib
from pathlib import Path
from typing import Any


def build_watch_pattern_report(
    *,
    config_path: str,
    changed_files: list[str],
    include_unmatched: bool = False,
) -> dict[str, Any]:
    """Return a metadata-only report for Railway watch-pattern matching."""

    patterns = _watch_patterns(Path(config_path))
    normalized_files = _normalize_changed_files(changed_files)
    matched: list[dict[str, str]] = []
    unmatched: list[str] = []
    for path in normalized_files:
        pattern = _matching_pattern(path, patterns)
        if pattern is None:
            unmatched.append(path)
        else:
            matched.append({"path": path, "pattern": pattern})

    report: dict[str, Any] = {
        "config": {
            "path": _normalize_path(config_path),
            "watch_pattern_count": len(patterns),
        },
        "changed_file_count": len(normalized_files),
        "matched": matched,
        "should_deploy": bool(matched),
    }
    if include_unmatched:
        report["unmatched"] = unmatched
    else:
        report["unmatched_file_count"] = len(unmatched)
    return report


def _watch_patterns(config_path: Path) -> list[str]:
    try:
        payload = tomllib.loads(config_path.read_text())
    except OSError as exc:
        raise ValueError("could not read Railway config") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ValueError("Railway config is not valid TOML") from exc

    build = payload.get("build")
    if not isinstance(build, dict):
        raise ValueError("Railway config is missing [build]")
    patterns = build.get("watchPatterns")
    if not isinstance(patterns, list) or not all(isinstance(item, str) for item in patterns):
        raise ValueError("Railway config is missing build.watchPatterns")
    return [_normalize_path(pattern) for pattern in patterns if _normalize_path(pattern)]


def _normalize_changed_files(changed_files: list[str]) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for raw_path in changed_files:
        path = _normalize_path(raw_path)
        if not path or path in seen:
            continue
        seen.add(path)
        normalized.append(path)
    return normalized


def _normalize_path(path: str) -> str:
    value = path.strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value.strip("/")


def _matching_pattern(path: str, patterns: list[str]) -> str | None:
    for pattern in patterns:
        if _pattern_matches(path, pattern):
            return pattern
    return None


def _pattern_matches(path: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        prefix = pattern[:-3]
        return path == prefix or path.startswith(f"{prefix}/")
    if pattern.endswith("/"):
        return path.startswith(pattern)
    if "/" not in pattern:
        return fnmatch.fnmatchcase(Path(path).name, pattern) or fnmatch.fnmatchcase(path, pattern)
    return fnmatch.fnmatchcase(path, pattern)


def _read_changed_files(path: str) -> list[str]:
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text()
    except OSError as exc:
        raise ValueError("could not read changed-file list") from exc
    return text.splitlines()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compare changed repo paths to a Railway config's build.watchPatterns. "
            "Useful for proving whether a service should deploy for a PR or commit."
        )
    )
    parser.add_argument(
        "--config",
        default="railway.share.toml",
        help="Railway config-as-code TOML file to inspect.",
    )
    parser.add_argument(
        "--changed-files",
        required=True,
        help="Path to newline-delimited changed files, or '-' to read stdin.",
    )
    parser.add_argument(
        "--include-unmatched",
        action="store_true",
        help="Include unmatched changed paths in the JSON report.",
    )
    parser.add_argument(
        "--expect-deploy",
        action="store_true",
        help="Exit 1 if no changed files match watch patterns.",
    )
    parser.add_argument(
        "--expect-no-deploy",
        action="store_true",
        help="Exit 1 if any changed file matches watch patterns.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.expect_deploy and args.expect_no_deploy:
        print("error: choose only one expectation", file=sys.stderr)
        return 2
    try:
        report = build_watch_pattern_report(
            config_path=args.config,
            changed_files=_read_changed_files(args.changed_files),
            include_unmatched=args.include_unmatched,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(report, indent=2, sort_keys=True))
    if args.expect_deploy and not report["should_deploy"]:
        return 1
    if args.expect_no_deploy and report["should_deploy"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
