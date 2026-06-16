from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PROVIDER_SUBSTRATE_RE = re.compile(r"\b(?:hermes|g\s*-?\s*brain|company[-_ ]?brain)\b", re.I)

BACKEND_RUNTIME_ROOT = REPO_ROOT / "src/neura"
FRONTEND_RUNTIME_ROOT = REPO_ROOT / "frontend/src"

EXPECTED_BACKEND_SANITIZER_MATCHES = sorted(
    [
        (
            "src/neura/intelligence/activity.py: "
            'r"\\b(?:hermes|gbrain|company[-_ ]brain|brain|mcp|openai|anthropic|claude|"'
        ),
        (
            "src/neura/intelligence/memory_query.py: "
            '_PROVIDER_COPY_RE = re.compile(r"(?i)\\b'
            '(?:hermes|gbrain|company[-_ ]brain)\\b")'
        ),
        (
            "src/neura/intelligence/reasoning_activity.py: "
            'r"\\b(?:hermes|gbrain|company[-_ ]brain|openrouter|anthropic|openai|model|"'
        ),
        (
            "src/neura/intelligence/schedule_reconciliation.py: "
            '_PROVIDER_COPY_RE = re.compile(r"(?i)\\b'
            '(?:hermes|gbrain|company[-_ ]brain|mcp)\\b")'
        ),
        (
            "src/neura/intelligence/schedule_reconciliation.py: "
            'r"\\b(?:hermes|gbrain|company[-_ ]brain|mcp|token|secret|password|passwd|"'
        ),
        (
            "src/neura/intelligence/status.py: "
            'r"hermes|gbrain|company[-_ ]brain|brain|mcp|openai|anthropic|claude|"'
        ),
        (
            "src/neura/intelligence/status.py: "
            'r"\\b(?:hermes|gbrain|company[-_ ]brain|brain|mcp|openai|anthropic|claude|"'
        ),
    ]
)


def _source_files(root: Path) -> list[Path]:
    suffixes = {".html", ".json", ".md", ".py", ".ts", ".tsx"}
    ignored_parts = {"__pycache__", ".next", "node_modules"}
    return [
        path
        for path in root.rglob("*")
        if path.is_file()
        and path.suffix in suffixes
        and not any(part in ignored_parts for part in path.parts)
        and ".test." not in path.name
    ]


def _provider_name_matches(paths: list[Path]) -> list[str]:
    matches: list[str] = []
    for path in paths:
        relative = path.relative_to(REPO_ROOT).as_posix()
        for line in path.read_text(encoding="utf-8").splitlines():
            if PROVIDER_SUBSTRATE_RE.search(line):
                matches.append(f"{relative}: {line.strip()}")
    return matches


def test_frontend_runtime_does_not_name_hidden_provider_substrates() -> None:
    matches = _provider_name_matches(_source_files(FRONTEND_RUNTIME_ROOT))

    assert matches == []


def test_backend_provider_names_stay_limited_to_known_sanitizer_patterns() -> None:
    paths = _source_files(BACKEND_RUNTIME_ROOT)
    matches = _provider_name_matches(paths)

    assert sorted(matches) == EXPECTED_BACKEND_SANITIZER_MATCHES
