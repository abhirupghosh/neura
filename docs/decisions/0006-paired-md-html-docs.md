---
doc_id: decisions.0006-paired-md-html-docs
title: 0006. Paired MD/HTML Docs + .docs-pairs.yaml Manifest
section: decisions
type: adr
doc_kind: adr_madr
status: superseded
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-03'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Every authored doc ships as a paired .md (agent-readable, source-of-truth)
  + .html (browser-readable, generated) artifact. The .docs-pairs.yaml manifest at
  the repo root enumerates every pair; the neura docs check CLI enforces pair parity,
  frontmatter completeness, and reference-link resolution.
machine_summary: docs/ tree maintains 1:1 MD↔HTML pairing tracked by .docs-pairs.yaml.
  neura.docs_cli validates Pair records (md_path + html_path), parses YAML frontmatter
  as DocMetadata (Pydantic), and runs check/index/plan/explain/read commands. doc_id
  is the stable canonical identifier (format area.slug); related_docs uses typed sub-keys
  (implements, depends_on, governed_by, verified_by, supersedes, superseded_by, related_to).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- docs-platform
- docs-governance
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0012-three-layer-docs-schema-rule
disclosure_group: decisions
source_paths:
  md: docs/decisions/0006-paired-md-html-docs.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — paired MD/HTML docs with .docs-pairs.yaml manifest,
    neura docs CLI as the validation gate, frontmatter contract from md-doc-author
    skill.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: claude
  change_type: updated
  summary: Amended §6 and the implementation outline — the generated docs/_agent index and the docs plan/explain/read/index commands were removed.
  content_changed: true
  reviewers: []
  related_pr: null
order: 60
summary: Architecture decision — every doc is a paired MD+HTML artifact tracked by
  .docs-pairs.yaml and validated by the neura docs CLI.
---

# 0006. Paired MD/HTML Docs + `.docs-pairs.yaml` Manifest

- Status: superseded — by the org docs standard (`abhirupghosh/agent-skills`
  `standards/docs-standards.md` §2 and §7.1): markdown is the only authored
  surface, HTML is generated output only, and pair registries are banned. The
  HTML twins and `.docs-pairs.yaml` were deleted; `neura docs` now discovers
  markdown under `docs/` from the file tree. The record below is kept as history.
- Decision date: 2026-Q1 (docs platform inception, adopted from pepper exemplar)
- Deciders: @abhirup
- Historical ticket: tracked under project 012 (this overhaul) and pepper's `docs-enhancements` exemplar
- Shipped surface: `src/neura/docs_cli.py`, `.docs-pairs.yaml`, `~/.claude/skills/md-doc-author/SKILL.md`

## Context

Docs that serve both humans and agents must satisfy disjoint constraints:

- **Agents** want stable, machine-traversable metadata (doc_id, typed relationships, structured frontmatter) and reliable cross-reference resolution. Markdown with YAML frontmatter is the lingua franca.
- **Humans** want browseable, navigable HTML with consistent styling, working links, and a presentation that survives offline reading.
- **CI** needs a single canonical truth and a single validation gate — not a divergent "MD says X, HTML says Y" failure mode where the renderer's bugs become docs bugs.

Pepper's `docs-enhancements` worktree established a pattern that solves all three: every doc is a *pair*. The MD file carries the canonical content + frontmatter; the HTML file is its rendered companion. A manifest enumerates every pair; a CLI validates the invariants.

The forcing constraint is that we have no static-site generator in the build pipeline (no Astro, no MkDocs, no Hugo). HTML is hand-shaped to match the MD content. Drift between MD and HTML is the failure mode the manifest + CLI prevent.

## Decision

Every authored doc lives as two co-located files: `<slug>.md` and `<slug>.html`. The repo-root `.docs-pairs.yaml` manifest enumerates every pair. The `neura docs` CLI is the single validation gate for pair parity, frontmatter completeness, and reference-link resolution.

### §1 — One MD, one HTML, per doc

Every doc file under `docs/` has exactly one paired file with the same stem and the other extension. The MD is the source of truth (`source_of_truth: markdown_frontmatter` in frontmatter); the HTML carries a `<!--- … --->` frontmatter mirror block at the top so agents that fetch the HTML get the same metadata.

### §2 — `.docs-pairs.yaml` is the authoritative manifest

The manifest at the repo root lists every pair plus section metadata:

```yaml
version: 1
sections:
  - id: docs
    label: Docs root
    md_root: docs/
    html_root: docs/
pairs:
  - md_path: docs/decisions/0006-paired-md-html-docs.md
    html_path: docs/decisions/0006-paired-md-html-docs.html
    section: docs
  - ...
```

Adding a new doc requires updating the manifest. The CLI rejects MD-without-HTML and HTML-without-MD (orphan files). The manifest is the answer to "what docs exist?" for every downstream tool.

### §3 — `neura docs check` is the validation gate

The [`neura docs check`][docs-cli] command (implemented in `src/neura/docs_cli.py`) validates:

- Pair parity (every manifest entry has both files; every doc file is in the manifest).
- Frontmatter completeness (all required fields present, types correct, `doc_id` matches the pattern `[a-z0-9][a-z0-9_.-]*`).
- Typed `related_docs` sub-keys are from the allowed set (`implements | depends_on | governed_by | verified_by | supersedes | superseded_by | related_to`).
- `sync_mode` ↔ `source_of_truth` coherence (`generated` requires `manifest_generated_metadata`; `manual` requires `markdown_frontmatter` or `immutable_markdown_html_registry`).
- No duplicate `doc_id` across the tree.

CI runs `neura docs check` on every PR touching `docs/`. Failure blocks merge.

### §4 — Frontmatter contract is centralized in `md-doc-author` skill

The full frontmatter shape, required fields, and writing conventions live in `~/.claude/skills/md-doc-author/SKILL.md` §3 (sourced from `agent-skills`). The neura repo's docs follow this contract verbatim. The skill is the source of truth for *how to write* a doc; the CLI is the source of truth for *whether a doc is valid*.

### §5 — Generated docs (e.g., schema reference) opt out of MD-as-truth

For docs auto-generated from another source — for example, per-table DB schema docs generated from SQLAlchemy `mapped_column(comment=…)` — frontmatter declares `sync_mode: generated` and `source_of_truth: manifest_generated_metadata`. The CLI validates the manifest's `generated_from` pointer instead of treating the MD body as canonical. See `docs/architecture/schema/*` for the canonical examples.

### §6 — Agent navigation via `neura docs plan/explain/read`

> **Amended 2026-10-03:** the generated index in `docs/_agent/` and the `neura docs plan`, `explain`, `read`, `retrieve`, `stale`, `graph` and `index` commands were removed. Agents rarely used them, and keeping the index fresh cost more in regen commits and CI reruns than it returned. Agents now navigate from `docs/index.md` and the per-directory `CLAUDE.md` routers. The text below is kept as the original decision record.

Agents do not navigate `docs/` by globbing. They call:

- `neura docs plan "<task>"` — returns the most-relevant 3–5 docs for a task with rationale.
- `neura docs explain <path-or-doc-id>` — returns frontmatter + structured summary of one doc.
- `neura docs read <path-or-doc-id>` — returns the full body.

The CLI follows typed `related_docs` edges and the manifest's `recommended_next_docs` hints. This is the canonical access pattern documented in the top-level `CLAUDE.md`.

## Consequences

### Positive

- Single canonical truth (MD) eliminates drift; HTML is mechanically derivable.
- The manifest + CLI catch orphan files, duplicate IDs, and missing frontmatter at PR time — not at runtime when an agent tries to navigate.
- Agent access patterns are CLI-mediated, so we can evolve doc storage (move from filesystem to a doc DB) without breaking agent callers.
- Typed `related_docs` makes the doc graph machine-traversable: an architecture doc that cites an ADR via `governed_by` is a structurally different edge from a runbook that cites the same ADR via `verified_by`.

### Negative

- Every doc edit requires two files. The HTML pair is mostly minimal today (per project 012's non-goal: HTML revamp is out of scope), but every MD authoring step still has an HTML companion to update.
- Adding a new doc requires manifest edit + frontmatter + HTML stub. Templates and the scaffolder reduce the toil but don't eliminate it.
- The CLI is Python — agents in non-Python contexts (frontend, browser console) need a separate path or must shell out.

### Neutral

- The MD-as-canonical / HTML-as-companion split lets a future "HTML revamp" project (`/html-doc-revamp` skill) polish the HTML surface without touching the MD source.

## Alternatives considered

1. **MD-only (no HTML pair).** Considered, rejected. The HTML pair guarantees offline-readable browser rendering without depending on GitHub's MD renderer or a build step. Pepper's exemplar uses paired docs and has proven the pattern at 146 .md files.
2. **HTML-only (generated from MD on every push).** Rejected because (a) introduces a build dependency we don't have, (b) drifts when the build is skipped or fails, (c) the manifest pattern is engine-agnostic.
3. **Single-file with `<frontmatter>` HTML islands.** Rejected — splits poorly across editors, makes diffs noisy, and inverts the source-of-truth direction.

## Implementation outline

1. `.docs-pairs.yaml` at repo root enumerates every pair. PRs that add docs must update the manifest.
2. `src/neura/docs_cli.py` parses the manifest, walks the tree, and validates pair parity + frontmatter + typed relationships. Pydantic models: `Pair`, `Section`, `DocMetadata`, `Manifest`, `CheckFailure`, `CheckResult`.
3. CI workflow runs `uv run neura docs check` on every PR. Local pre-commit runs the same command (optional but encouraged).
4. `~/.claude/skills/md-doc-author/SKILL.md` is the writing-side contract: what fields are required, how to choose `doc_id`, how to populate `related_docs`.
5. ~~The `neura docs index build` command regenerates `docs/_agent/` (index.v1.json, graph.v1.json, embeddings.v1.jsonl) after structural changes.~~ Removed 2026-10-03 (see §6).
6. Tests at `tests/test_docs_cli.py` cover manifest validation, frontmatter parsing, and the `check` command's failure modes.

## Open questions

- Whether to auto-generate the HTML pair from MD via a `neura docs render` command. Today the HTML is hand-shaped; a renderer would eliminate the two-file toil but introduces a build step. Deferred to a separate `/html-doc-revamp` project.
- Whether to enforce reference-link resolution in `neura docs check` (currently best-effort, not blocking). Strict resolution would catch dead links at PR time but adds overhead to every check run.

[docs-cli]: ../../src/neura/docs_cli.py
