---
doc_id: docs.runbooks.github-review-comment-backfill
title: "Runbook — GitHub Review-Comment Backfill"
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-09-21'
last_updated: '2026-09-21'
last_reviewed_at: '2026-09-21'
review_due_at: '2026-12-20'
review_cadence: 90d
human_summary: Runbook for backfilling the GitHub review-feedback corpus — run the PR backfill first, then the resumable comment backfill, with rate-limit budgeting, GraphQL-unavailable degradation, and migration rollback.
machine_summary: Two-step GitHub backfill runbook — backfill_github_prs.py then backfill_github_pr_comments.py — covering migration 073 prerequisites, resume semantics via github_prs.comments_synced_at, 3 REST + 1 GraphQL calls per PR rate-limit arithmetic, NULL resolution columns when GraphQL is unavailable, and downgrade rollback.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- github
- database
- ops
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/runbooks/github-review-comment-backfill.md
  html: docs/runbooks/github-review-comment-backfill.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - neura docs new
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-09-21'
  author: neura-docs-cli
  change_type: created
  summary: Created paired Markdown and HTML documentation scaffold.
  content_changed: true
  reviewers: []
  related_pr: null
order: 999
summary: Backfill the GitHub review-feedback corpus into github_pr_comments — PR rows first, then the resumable, rate-limit-aware comment pass.
---

# Runbook — GitHub Review-Comment Backfill

> **Nobody has run this yet.** This runbook was written alongside the
> script on a feature branch that never contacted github.com or any
> production database. Every command below is unexercised against the
> real world; the behaviour described is what the code does under
> respx-mocked tests. Treat the first production run as the validation
> run: start with `--dry-run` and a single `--repo`.

## Scope

Populating `github_pr_comments` — the review-feedback corpus behind
Project 031 — for PRs that predate the webhook writers. Two scripts, run
in order:

1. `scripts/backfill_github_prs.py` lands `github_prs` rows. It
   deliberately skips comments.
2. `scripts/backfill_github_pr_comments.py` reads those rows and fills in
   the comments.

Out of scope: live webhook ingest (already writing), and any
`design_system` / telemetry database.

## Prerequisites

- Migration `073_github_pr_comment_mining` applied to the **main app
  DB**. It adds the corpus columns on `github_pr_comments` plus the
  `github_prs.comments_synced_at` resume marker.

  ```bash
  infisical run -- uv run alembic current
  # expect: 073_github_pr_comment_mining (head)
  ```

- The GitHub App is installed on every org you want walked, and its
  credentials are present in `github_app_config` (the scripts register
  the config-repo getter themselves — no `GITHUB_APP_*` env vars needed).
- **GraphQL scope.** Thread-resolution state (`is_resolved`,
  `resolved_by`, `is_outdated`, `is_minimized`, `minimized_reason`,
  `thread_id`) is only available through the GraphQL
  `reviewThreads` field, which needs a token permission the REST comment
  endpoints do not. If the installation token lacks it, see
  *When GraphQL is unavailable* below — the run still succeeds.
- Secrets come from Infisical. Every command is prefixed with
  `infisical run --`.

## Steps

### 1. PR rows first

```bash
infisical run -- uv run python scripts/backfill_github_prs.py --since-days 90
```

Expected: per-installation and per-repo progress on stderr, then a
single-line JSON summary on stdout:

```json
{"installations": 1, "repos_walked": 12, "repos_skipped": 0, "prs_seen": 840, "prs_upserted": 840, "errors": []}
```

The comment backfill drives off these rows. A repo with zero
`github_prs` rows is a silent no-op in step 2 — that is the most common
"it did nothing" cause.

### 2. Dry-run the comment backfill on one repo

```bash
infisical run -- uv run python scripts/backfill_github_pr_comments.py \
    --repo abhirupghosh/neura --since-days 90 --dry-run
```

`--dry-run` issues **no writes and no comment fetches** — it counts the
PRs that would be synced and returns before resolving a GitHub client,
so it costs no rate-limit budget on the comment endpoints. With `--repo`
given (as above) it makes **no HTTP call at all**. Without `--repo` it
still calls GitHub once per installation to *discover* repos
(`list_app_installations` + `list_installation_repositories`). Use it to
size the run before spending budget.

### 3. Run it for real

```bash
infisical run -- uv run python scripts/backfill_github_pr_comments.py --since-days 90
```

Without `--repo` the script walks every repo the App can see. Expected
stdout:

```json
{"repos_walked": 12, "repos_skipped": 0, "repos_remaining": 0, "prs_seen": 840, "prs_skipped": 0, "prs_synced": 840, "prs_remaining": 0, "comments": 6120, "threads": 1430, "rate_limited": false, "dry_run": false, "errors": []}
```

### Flags

| Flag | Default | Effect |
|---|---|---|
| `--repo owner/name` | all installations | Restrict to one repo. Repeatable. |
| `--since-days N` | 90 | Only PRs whose `updated_at_remote` falls inside the window. |
| `--max-prs N` | unlimited | Cap the PRs **synced** per repo. Applied after the resume filter, so repeated runs advance through the backlog; the leftovers show up as `prs_remaining`. |
| `--sleep-ms N` | 250 | Pause between PRs. |
| `--dry-run` | off | Count without writing or fetching comments. Read-only repo discovery still calls GitHub unless `--repo` is given. |
| `--force` | off | Ignore the resume marker and re-sync everything. |

## Resume semantics

Each successfully-synced PR stamps `github_prs.comments_synced_at =
now()`. On the next run a PR is skipped when

```
comments_synced_at IS NOT NULL AND comments_synced_at >= updated_at_remote
```

— i.e. our cache is at least as fresh as the last remote change we know
of. Consequences:

- **Aborting is cheap.** Ctrl-C, then rerun the same command; it picks up
  where it left off.
- **Rerunning is free.** A second pass over an unchanged repo performs
  zero writes and reports `prs_skipped` equal to `prs_seen`.
- **New activity is picked up.** A PR that gained a comment has a newer
  `updated_at_remote` and is re-synced.
- **`--force` ignores all of it** — use it after a schema change that
  needs every row rewritten.

A row with a NULL `updated_at_remote` (written by a pre-NEURA-621 sync) is
always re-synced: we cannot prove freshness, and a hole in the corpus is
worse than a duplicate fetch.

## When GraphQL is unavailable

The GraphQL pass is best-effort by construction. `_sync_review_threads`
swallows `GitHubAPIError(403)` (rate limit) and `(502)` (any other
GraphQL error, including a missing scope), logs
`github.sync_review_threads_unavailable` once with the PR number, and
returns 0.

- Every REST-sourced comment row still lands.
- The six resolution columns stay **NULL**.
- `threads` in the summary stays at 0 — that is how you spot it.
- A thread failure is **not** a PR failure: it never appears in
  `errors`, and the PR is still marked synced.

To fill the columns in later, grant the scope and rerun with `--force`.
Check what is missing:

```sql
SELECT count(*) FILTER (WHERE thread_id IS NULL) AS unresolved,
       count(*) AS total
FROM github_pr_comments
WHERE kind = 'review_comment';
```

## Rate-limit budget

Per PR the script issues **3 REST calls + 1 GraphQL call**:

| Call | API | Cost |
|---|---|---|
| `GET /repos/{o}/{r}/issues/{n}/comments` | REST | 1 |
| `GET /repos/{o}/{r}/pulls/{n}/comments` | REST | 1 |
| `GET /repos/{o}/{r}/pulls/{n}/reviews` | REST | 1 |
| `reviewThreads` | GraphQL | 1 point |

REST and GraphQL have **separate budgets**. A GitHub App installation
gets 5,000 REST requests/hour (more on large installations), so:

```
max PRs per hour ≈ 5000 / 3 ≈ 1660
```

Comment surfaces with more than 100 items paginate, adding a call each,
so budget conservatively — call it ~1,200 PRs/hour. At the default
`--sleep-ms 250` the wall-clock ceiling is `3600 / 0.25 = 14,400` PRs/hour,
so the API budget binds first, not the sleep.

`GitHubClient._request` already sleeps on a 403 whose body mentions a
rate limit, honouring `Retry-After` up to 120s — the script does not
duplicate that. What it adds on top: after **two consecutive**
rate-limit signals it stops cleanly, prints the summary with
`"rate_limited": true`, and **exits 0**. Rerun later; the resume marker
means you pay only for what is left.

A "signal" is a `GitHubAPIError` with status 403 *or* the bare
`TypeError` the client currently raises once its rate-limit retries are
exhausted (`raise last_exc` with `last_exc` still `None` at
`src/neura/github/client.py`). The latter is the primary-rate-limit
path, so it has to count — otherwise the stop can never fire on a real
rate limit. Read `prs_remaining` together with `repos_remaining`: the
first covers only the repo that tripped the limit, the second counts the
repos that were never listed.

## Verification

```sql
-- Corpus is populated and classified.
SELECT reviewer_kind, count(*)
FROM github_pr_comments
GROUP BY 1 ORDER BY 2 DESC;

-- Resolution state arrived (0 here means GraphQL was unavailable).
SELECT count(*) FROM github_pr_comments WHERE thread_id IS NOT NULL;

-- Resume markers are stamped.
SELECT count(*) FILTER (WHERE comments_synced_at IS NOT NULL) AS synced,
       count(*) AS total
FROM github_prs;
```

A second run of the same command should report `prs_synced: 0`.

## Rollback

The backfill itself is idempotent and writes only cache rows — there is
nothing to undo. To remove the schema:

```bash
infisical run -- uv run alembic downgrade 072_gitnexus_snapshots
```

`073`'s `downgrade()` drops `github_prs.comments_synced_at`, the two new
indexes, the three CHECK constraints, and every column it added. The
comment rows themselves survive (the table predates this migration);
only the mining columns disappear.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `prs_seen: 0` | No `github_prs` rows for that repo, or all outside `--since-days`. | Run `backfill_github_prs.py` first; widen `--since-days`. |
| `repos_skipped` > 0 with `no GitHub App installation` | The App is not installed on that owner. | Install it, or pass `--repo` for the ones that are. |
| `threads: 0` with a healthy `comments` count | GraphQL unavailable (scope or budget). | Grant the scope, rerun with `--force`. |
| `rate_limited: true` | Two consecutive rate-limit signals. | Rerun later — the resume marker makes it cheap. Check `repos_remaining` too: repos after the one that stopped were never listed. |
| Everything skipped after a schema change | Resume markers are still current. | `--force`. |

## Escalation

Backfill failures are not user-facing: the corpus is an analytics input,
not a serving path. There is no SEV. Take it to the platform team in the
normal course.

## Changelog

| Date | Author | Kind | Summary | Content changed | Reviewers |
|---|---|---|---|---|---|
| 2026-09-21 | neura-docs-cli | created | Created paired Markdown and HTML documentation scaffold. | true |  |
