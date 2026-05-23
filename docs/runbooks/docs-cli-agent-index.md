---
doc_id: runbooks.docs-cli-agent-index
title: Neura Docs CLI and Agent Index
section: docs
type: guide
doc_kind: operator_guide
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 30d
human_summary: Guide to the Neura docs CLI, paired Markdown/HTML metadata contract, generated agent index artifacts, and local embedding service behavior.
machine_summary: 'Use this guide to operate `neura docs`: validate paired docs, create new pairs, build/check `docs/_agent`, retrieve/read indexed docs, plan a reading sequence, inspect staleness, and understand the Ollama embedding install path.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- docs-governance
- docs-cli
- agent-index
- embeddings
related_docs:
  implements: []
  depends_on:
  - docs.index
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reviews.pr.index
disclosure_group: procedure
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Phase 2 polish - normalized disclosure_group to procedure and deduplicated changelog entries from Phase 1 migration.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: codex-docs-pass
  change_type: created
  summary: Added an authored guide for the docs CLI and generated agent index.
  content_changed: true
  reviewers: []
  related_pr: '153'
order: 80
summary: Guide to validating, querying, rebuilding, and maintaining Neura's paired docs and generated agent index.
source_paths:
  md: docs/runbooks/docs-cli-agent-index.md
  html: docs/runbooks/docs-cli-agent-index.html
---

# Neura Docs CLI and Agent Index

## Scope

The `neura docs` command is the contract between Neura's human documentation and
future code agents. It keeps every meaningful page paired as Markdown and HTML,
indexes the Markdown surface into `docs/_agent`, and exposes retrieval commands
that agents can use without knowing the repo structure in advance.

## Severity

* **SEV-3** — `neura docs check` fails on a single PR; fix the offending pair before merging.
* **SEV-2** — `docs/_agent/` index is stale on `main`; regenerate via `uv run neura docs index build --with-embeddings`.
* **SEV-1** — N/A. Docs failures never carry production runtime impact; treat all failures as PR-blocking but not paging.

## When To Use Each Command

| Need | Command | What It Reads Or Writes |
|---|---|---|
| Validate docs before a PR | `uv run neura docs check --format json` | Reads `.docs-pairs.yaml`, Markdown frontmatter, and HTML metadata comments. |
| Validate only changed pairs | `uv run neura docs check --since origin/main --format json` | Same checks, plus paired-change enforcement for changed files. |
| Create a new pair | `uv run neura docs new --section <section> --slug <slug> --title "<title>"` | Writes a Markdown page, HTML page, and manifest entry. |
| Rebuild agent artifacts | `uv run neura docs index build --with-embeddings --format json` | Writes `docs/_agent/index.v1.json`, chunks, graph, staleness, questions, and embeddings. Also rewrites the `<!-- BEGIN FAQ -->` block in `docs/index.{md,html}` from `docs/_agent/questions.hand.yaml`. |
| Rebuild with a custom hand-authored FAQ source | `uv run neura docs index build --hand-authored-questions <path> --format json` | Same as above, but reads hand-authored FAQ entries from `<path>` instead of the default `docs/_agent/questions.hand.yaml`. |
| Check index freshness | `uv run neura docs index check --format json` | Compares source docs with stored `docs/_agent` artifacts. |
| Find docs for a question | `uv run neura docs retrieve "<query>" --format json --top 5` | Reads the generated lexical index and, when present, embeddings. |
| Build a reading plan | `uv run neura docs plan "<task>" --format json --top 5` | Returns ordered docs plus uncovered query terms and suggested next commands. |
| Read exact lines | `uv run neura docs read <doc_id> --start-line 1 --end-line 80 --format json` | Reads Markdown by stable `doc_id`. |
| Inspect review debt | `uv run neura docs stale --format json` | Reports overdue pages, metadata review state, and embedding freshness. |
| Inspect typed links | `uv run neura docs graph --format json` | Reads `related_docs` edges from metadata. |

## Pairing Contract

`.docs-pairs.yaml` is the registry. Every pair names:

- Markdown path for agents.
- HTML path for reviewers and browser navigation.
- Section, title, order, and summary for indexing.

Markdown frontmatter and the opening HTML metadata comment must describe the same
document. The CLI validates required fields, stable `doc_id`, review dates,
audiences, systems, typed `related_docs`, `source_paths`, metadata quality, and
changelog entries.

When updating a page, update both surfaces in the same commit. If only one side
changes, `docs check --since origin/main` should fail.

## Generated Agent Artifacts

`docs/_agent` is intentionally source-controlled. It lets a future agent retrieve
the docs corpus before it has enough context to rebuild the index.

Generated files:

- `index.v1.json`: document metadata, chunks, search terms, and embedding coverage.
- `chunks/*.jsonl`: one JSONL file per document chunk.
- `graph.v1.json`: typed edges derived from `related_docs`.
- `questions.v1.json`: v2 schema with two sections. `auto_questions` is computed from doc metadata (one entry per system and per doc) and verified exactly by `index check`. `hand_authored_questions` is sourced from `docs/_agent/questions.hand.yaml` when present, otherwise preserved from the existing on-disk file across rebuilds; `index check` only validates the section structure, so hand edits never trigger staleness failures.
- `questions.hand.yaml` (optional, source-controlled): hand-authored cross-quadrant FAQ entries in YAML. Each entry is `{question, doc_ids}`; every `doc_id` must exist in `index.v1.json`. Override with `--hand-authored-questions <path>`.
- `staleness.v1.json`: review-due and metadata-quality report.
- `embeddings.v1.jsonl`: local embedding rows keyed by chunk hash.

The generated artifacts should be regenerated after any content or metadata change:

```bash
uv run neura docs index build --with-embeddings --format json
uv run neura docs index check --format json
```

## Embedding Service Behavior

Embeddings use local Ollama at `http://127.0.0.1:11434` and the default model
`all-minilm`.

`index build --with-embeddings` defaults to `--install-service`. If `ollama` is
missing, the CLI attempts:

- macOS: `brew install ollama`
- Linux: `curl -fsSL https://ollama.com/install.sh | sh`

Normal retrieval does not install software. Semantic retrieval only uses stored
embeddings when they already exist and match the current chunks. Reviewers should
treat the auto-install path as intentional machine setup for the embedding build
step, not as a side effect of reading docs.

## Authoring Rules For Agents

1. Start with `uv run neura docs plan "<task>" --format json`.
2. Read the returned docs by `doc_id`; do not grep randomly unless the plan is
   missing an obvious code area.
3. When editing docs, keep Markdown and HTML facts aligned.
4. Prefer typed `related_docs` edges over prose-only links.
5. Mark generated backfills as `needs_human_review`; mark authored updates as
   `human_reviewed` only after checking the code paths named in the page.
6. Rebuild `docs/_agent` before committing docs changes.

## Code References

- CLI registration: `src/neura/cli.py`
- Docs command implementation: `src/neura/docs_cli.py`
- CLI tests and artifact determinism checks: `tests/test_docs_cli.py`
- Manifest: `.docs-pairs.yaml`

## Escalation

* **SEV-2 trigger**: index stale on `main` for >24h. Anyone with the docs CLI can rebuild; no paging required.
* **Code ownership**: `src/neura/docs_cli.py` owned by `platform`. The Ollama embedding service install path is `engineering`-team-owned.
* **Related**: [`md-doc-author`](../../.claude/skills/md-doc-author/) skill encodes the frontmatter contract this CLI validates.
