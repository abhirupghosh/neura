---
doc_id: runbooks.docs-ci-gate
title: "Runbook — Docs CI Gate"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for the `docs` job in `.github/workflows/ci.yml`. Diagnoses and recovers from `neura docs check` and `neura docs index check` failures (frontmatter drift, duplicate doc_id, stale agent index) so docs invariants from project 012 stay enforced.
machine_summary: "Docs CI gate runbook covering the `docs` job — runs `neura docs check` and `neura docs index check` on every push/PR. Failure modes: missing/invalid DocMetadata frontmatter, source_paths.md mismatch or duplicate doc_id, stale `docs/_agent/*.v1.json`. Recovery via `uv run neura docs new` for new docs and `uv run neura docs index build --with-embeddings` for stale artifacts."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- docs-governance
- docs-cli
- ci
related_docs:
  implements: []
  depends_on:
  - docs.index
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.docs-cli-agent-index
  - reviews.pr.index
disclosure_group: procedure
source_paths:
  md: docs/runbooks/docs-ci-gate.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: codex
  change_type: created
  summary: Authored runbook for the new `docs` CI job that gates `neura docs check` and `neura docs index check`.
  content_changed: true
  reviewers: []
  related_pr: null
order: 95
summary: Runbook for the `docs` CI job that enforces frontmatter metadata and agent-index freshness.
---

# Runbook — Docs CI Gate

## Scope

Covers the `docs` job in `.github/workflows/ci.yml`. The job runs two
validators on every push and pull request and is a required check on
`main`:

* `uv run neura docs check --format json` — discovers every Markdown
  file under `docs/` (minus `EXCLUDED_DOC_DIRS` in `src/neura/docs_cli.py`:
  generated, tool-owned, or vendored markdown), and fails on missing or
  invalid frontmatter against the `DocMetadata` Pydantic contract, a
  duplicate `doc_id`, or a `source_paths.md` that does not name the file.
  There are no HTML twins and no pair registry (org docs standard §2).
* `uv run neura docs index check --format json` — verifies
  `docs/_agent/index.v1.json`, `graph.v1.json`, `staleness.v1.json`,
  and `questions.v1.json` are byte-equal to the payloads recomputed
  from the current doc tree. Embeddings (`embeddings.v1.jsonl`) are
  out of scope for the CI gate — they require local Ollama, which is
  not available on GitHub-hosted runners.

This is the contract enforced by project 012 (documentation overhaul).
Without the gate, frontmatter and `docs/_agent/` artifacts decay
silently as docs change.

**In scope:** any change under `docs/` or `docs/_agent/`.

**Out of scope:** embedding payloads (validated separately by
maintainers running `neura docs index build --with-embeddings`
locally), and skill or agent prompt files outside `docs/`.

## Alert / signal

Reach for this runbook when:

* GitHub Actions reports the `Docs` job has failed on a PR or push.
  The failing step is one of:
  * **Validate docs frontmatter** — `neura docs check` exit
    code is non-zero. The JSON output reports `status: "failed"` with a
    `failures` array.
  * **Validate docs agent index** — `neura docs index check` exit code
    is non-zero. The JSON output reports `status: "failed"` with a
    `failures` array naming the stale artifact(s).
* A reviewer comments that they expected the gate to fire on a docs
  change but it did not — this means either the PR didn't touch
  `docs/` or the gate itself is misconfigured (see Escalation).

Reproduce locally before pushing fixes:

```bash
uv run neura docs check --format json
uv run neura docs index check --format json
```

Both must exit 0. The first command's output enumerates every failing
doc; the second names every stale artifact.

## Severity

* **SEV-3** — single PR fails the gate; author fixes their doc or
  rebuilds the agent index before merging. The gate is doing its job.
  No production impact.
* **SEV-2** — the gate is broken (e.g. `neura docs check` raises an
  unhandled exception) and blocking unrelated PRs. Land a workaround
  PR that pins to the last-known-good commit while the docs CLI is
  repaired.
* **SEV-1** — N/A. Docs failures never carry production runtime
  impact. Treat every gate failure as merge-blocking but never paging.

## Cause: frontmatter drift

**Diagnosis.** The first step (`docs check`) fails with one or more
entries in `failures`. Common shapes:

* `field required: review_due_at` — required frontmatter key missing.
* `doc_id 'runbooks.foo' not found` — a `related_docs` edge points at
  a doc_id that doesn't exist (typo, or the target was renamed).
* `duplicate_doc_id` — two docs claim the same `doc_id`.
* `md_source_path_mismatch` — `source_paths.md` does not name the file
  (usually after a move or rename).

**Recovery.**

1. **Run the validator locally** to see the full failure list:
   ```bash
   uv run neura docs check --format json | jq '.failures'
   ```
2. **Open the offending file** and fix the field. Follow the contract
   in [`docs-cli-agent-index`][docs-cli]: every authored doc needs
   `doc_id`, `title`, `section`, `type`, `doc_kind`, `status`,
   `audiences`, `systems`, `disclosure_group`, `source_paths`,
   `metadata_quality`, and `changelog` at minimum.
3. **Rerun the validator** until `status: "ok"`.
4. **Rebuild `docs/_agent`** (see "Cause: stale index" below) — most
   frontmatter changes invalidate at least `index.v1.json`.

## Cause: missing frontmatter

**Diagnosis.** `docs check` fails with `missing_frontmatter` (or
`invalid_md_metadata`) naming a Markdown file under `docs/`. Every
discovered `.md` must carry the `DocMetadata` block.

**Recovery.**

1. **For a new doc**, scaffold it with the CLI so the frontmatter is
   complete:
   ```bash
   uv run neura docs new <section> <slug>
   ```
2. **For an existing doc**, add or fix its frontmatter; the failure's
   `hint` names the failing fields.
3. **If the file is not an authored doc** (generated output, a tool's own
   record format, or a vendored copy owned by another repo), add its
   directory to `EXCLUDED_DOC_DIRS` in `src/neura/docs_cli.py` with a
   comment saying why. Never use the list to dodge the gate.
4. **Rebuild the index** (see below) so the doc enters `docs/_agent/`.

## Cause: stale index

**Diagnosis.** The second step (`docs index check`) fails with a
`failures` array naming one or more artifacts under `docs/_agent/`:

* `index.v1.json mismatch` — chunks, search terms, or doc metadata
  changed but the index wasn't rebuilt.
* `graph.v1.json mismatch` — a `related_docs` edge changed.
* `staleness.v1.json mismatch` — a `last_reviewed_at` or
  `review_due_at` changed.
* `questions.v1.json mismatch` — generated questions are out of date
  for some document.

**Recovery.**

1. **Rebuild the agent artifacts locally:**
   ```bash
   uv run neura docs index build --format json
   ```
   Omit `--with-embeddings` here unless you have Ollama running.
   The non-embedding artifacts (the ones the gate checks) rebuild in
   a few seconds.
2. **Verify the rebuild matches:**
   ```bash
   uv run neura docs index check --format json
   ```
   Should report `status: "ok"`.
3. **Commit the regenerated `docs/_agent/*.json` files** alongside the
   docs changes that caused the drift. The artifacts are intentionally
   source-controlled — committing them is the recovery.
4. **If you have Ollama running**, also rebuild embeddings so the next
   maintainer's `index check --with-embeddings` stays clean:
   ```bash
   uv run neura docs index build --with-embeddings --format json
   ```
   This is optional for the CI gate to pass.

## Escalation

* **SEV-2 trigger**: the `docs` job is failing on PRs that don't touch
  docs at all — the CLI itself is broken. Roll back the most recent
  PR that touched `src/neura/docs_cli.py` or the `docs check`
  command, file a fix PR, and reopen the blocked PRs.
* **Code ownership**: `.github/workflows/ci.yml` (`docs` job) owned by
  `platform`. CLI implementation owned by `platform`
  (`src/neura/docs_cli.py`). Frontmatter contract owned by the
  `md-doc-author` skill maintainers.
* **Branch protection follow-up**: this gate must be promoted to a
  required check on `main` via
  ```bash
  gh api repos/abhirupghosh/neura/branches/main/protection
  ```
  or the GitHub UI. Until that's done, the gate is advisory only —
  PRs can be merged with a red `docs` job.
* **Past incidents**: none recorded yet. Update this section when the
  gate fires in anger.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | codex | Created runbook to accompany the new `docs` CI job. |

[docs-cli]: docs-cli-agent-index.md
