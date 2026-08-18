from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PROVIDER_SUBSTRATE_RE = re.compile(r"\b(?:hermes|g\s*-?\s*brain|company[-_ ]?brain)\b", re.I)

BACKEND_RUNTIME_ROOT = REPO_ROOT / "src/neura"
FRONTEND_RUNTIME_ROOT = REPO_ROOT / "frontend/src"

# Intelligence package (and its sanitizer regexes) were product-deleted in PR4b.
# Runtime must not re-introduce provider substrate names in user-facing copy.
EXPECTED_BACKEND_SANITIZER_MATCHES: list[str] = []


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


_RETIRED_LIVE_SURFACE_RE = re.compile(
    r"\b(?:21[- ]tools?|ask_company_brain|query_company_knowledge|"
    r"get_company_page|linear_issue_id)\b"
)
_LIVE_COPY_PATHS = (
    REPO_ROOT / "CLAUDE.md",
    REPO_ROOT / "docs/integrations/neura-mcp-claude-md-snippet.md",
    REPO_ROOT / "src/neura/workbench/workbench_mcp.py",
)


def test_live_workbench_copy_does_not_advertise_retired_mcp_tools() -> None:
    """Pin client-facing copy to the live workbench surface.

    setup.md may still name old tools in the migration table. These files
    are what agents read as the current contract.
    """
    hits: list[str] = []
    for path in _LIVE_COPY_PATHS:
        text = path.read_text(encoding="utf-8")
        if path.name == "neura-mcp-claude-md-snippet.md":
            marker = "## Copy starts here"
            text = text.split(marker, 1)[-1]
        elif path.name == "workbench_mcp.py":
            start = text.find("_INSTRUCTIONS = ")
            end = text.find("Public setup URL:", start)
            text = text[start:end] if start != -1 else ""
        for i, line in enumerate(text.splitlines(), start=1):
            if _RETIRED_LIVE_SURFACE_RE.search(line):
                hits.append(f"{path.relative_to(REPO_ROOT)}:{i}: {line.strip()}")
    assert hits == []
