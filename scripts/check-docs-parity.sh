#!/usr/bin/env bash
# scripts/check-docs-parity.sh
#
# Enforces the dual-surface rule from .claude/skills/docs/SKILL.md:
# every page under docs/ exists at both .html and .md.
#
# Exits 0 when parity holds, 1 when any page is missing its sibling.
# Prints a diagnostic table grouped by failure type.
#
# Usage:
#   bash scripts/check-docs-parity.sh                    # check entire docs/
#   bash scripts/check-docs-parity.sh docs/pr/           # check one subdir
#
# Excluded from the parity check (declared one-format-only):
#   - docs/_assets/**          (CSS, images, etc.)
#   - docs/**/*.context.json   (sidecars are optional, not a primary surface)
#
# Run before committing any docs change.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DOCS_ROOT="${1:-$REPO_ROOT/docs}"
DOCS_ROOT="${DOCS_ROOT%/}"

if [[ ! -d "$DOCS_ROOT" ]]; then
  echo "error: directory not found: $DOCS_ROOT" >&2
  exit 2
fi

# Portable across bash 3 (macOS default) and bash 4+ (CI):
# avoid mapfile, use while-read loops with NUL delimiters.
html_count=0
md_count=0
missing_md=()
missing_html=()

while IFS= read -r -d '' html; do
  html_count=$((html_count + 1))
  md="${html%.html}.md"
  if [[ ! -f "$md" ]]; then
    missing_md+=("$html")
  fi
done < <(find "$DOCS_ROOT" -type f -name "*.html" -not -path "$DOCS_ROOT/_assets/*" -print0)

while IFS= read -r -d '' md; do
  md_count=$((md_count + 1))
  html="${md%.md}.html"
  if [[ ! -f "$html" ]]; then
    missing_html+=("$md")
  fi
done < <(find "$DOCS_ROOT" -type f -name "*.md" -not -path "$DOCS_ROOT/_assets/*" -print0)

total_failures=$(( ${#missing_md[@]} + ${#missing_html[@]} ))

if (( total_failures == 0 )); then
  printf "✓ docs parity OK — %d HTML pages, %d Markdown pages, all paired\n" \
    "$html_count" "$md_count"
  exit 0
fi

printf "✗ docs parity FAILED (%d sibling(s) missing)\n\n" "$total_failures" >&2

if (( ${#missing_md[@]} > 0 )); then
  printf "  HTML pages without a .md sibling (need to create the .md):\n" >&2
  for f in "${missing_md[@]}"; do
    rel="${f#$REPO_ROOT/}"
    printf "    %s   →   %s\n" "$rel" "${rel%.html}.md" >&2
  done
  printf "\n" >&2
fi

if (( ${#missing_html[@]} > 0 )); then
  printf "  Markdown pages without a .html sibling (need to create the .html):\n" >&2
  for f in "${missing_html[@]}"; do
    rel="${f#$REPO_ROOT/}"
    printf "    %s   →   %s\n" "$rel" "${rel%.md}.html" >&2
  done
  printf "\n" >&2
fi

printf "Fix: create the missing sibling so every page has both surfaces.\n" >&2
printf "  See .claude/skills/docs/SKILL.md (universal rules) for the dual-surface convention.\n" >&2
exit 1
