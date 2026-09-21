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
machine_summary: Two-step GitHub backfill runbook — backfill_github_prs.py then backfill_github_pr_comments.py — covering migration 073 prerequisites, resume semantics via a fetch-start github_prs.comments_synced_at marker, the per-PR 3 REST requests + ~52 GraphQL points arithmetic that makes GraphQL (~95 PRs/hour) the binding budget, NULL resolution columns and threads_incomplete when the GraphQL pass is unavailable or truncated, rate-limit versus permission-403 handling, and downgrade rollback.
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
{"repos_walked": 12, "repos_skipped": 0, "repos_remaining": 0, "prs_seen": 840, "prs_skipped": 0, "prs_synced": 840, "prs_remaining": 0, "comments": 6120, "threads": 1430, "threads_incomplete": 0, "rate_limited": false, "dry_run": false, "errors": []}
```

### Flags

| Flag | Default | Effect |
|---|---|---|
| `--repo owner/name` | all installations | Restrict to one repo. Repeatable. |
| `--since-days N` | 90 | Only PRs whose `updated_at_remote` falls inside the window. |
| `--max-prs N` | unlimited | Cap the PRs **successfully synced** per repo. Applied after the resume filter and counted against successes, so a PR that fails every run cannot starve the ones behind it; the leftovers show up as `prs_remaining`. Attempts past the cap are bounded (25 failures), so a repo where everything fails still stops. |
| `--sleep-ms N` | 250 | Pause between PRs. |
| `--dry-run` | off | Count without writing or fetching comments. Read-only repo discovery still calls GitHub unless `--repo` is given. |
| `--force` | off | Ignore the resume marker and re-sync everything. |

## Resume semantics

Each successfully-synced PR stamps `github_prs.comments_synced_at` with
the instant that PR's **fetch started** — not the instant the checkpoint
was written. A comment edited in between would otherwise bump the PR's
remote `updated_at` to a moment still earlier than a completion-time
marker, and the PR would never be re-selected. On the next run a PR is
skipped when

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

The GraphQL pass is best-effort — but only for the failures that are not
a rate limit. `_sync_review_threads` swallows `GitHubAPIError(502)` (any
non-rate-limit GraphQL error, including a missing scope) and a truncating
pagination cap, logs `github.sync_review_threads_unavailable` or
`github.sync_review_threads_truncated` with the PR number, and reports
the PR as **incomplete**.

- Every REST-sourced comment row still lands.
- The six resolution columns stay **NULL**.
- `threads_incomplete` in the summary counts those PRs — `threads: 0`
  alone cannot, because a PR with no review threads looks identical.
- A thread failure of this kind is **not** a PR failure: it never appears
  in `errors`, and the PR is still marked synced.

A **rate limit is different**: it propagates, so the PR lands in `errors`,
is *not* stamped, and counts toward the two-strike stop. See the budget
section below — GraphQL, not REST, is what runs out first.

Truncation has two sources, both logged as
`github.sync_review_threads_truncated`: more than 500 review threads on
one PR (the paginator's 5 × 100 cap), or more than 50 comments in a
single thread (the nested `comments` connection is not paginated at all).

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

| Call | API | Cost | Of what budget |
|---|---|---|---|
| `GET /repos/{o}/{r}/issues/{n}/comments` | REST | 1 request | 5,000 requests/hour |
| `GET /repos/{o}/{r}/pulls/{n}/comments` | REST | 1 request | 5,000 requests/hour |
| `GET /repos/{o}/{r}/pulls/{n}/reviews` | REST | 1 request | 5,000 requests/hour |
| `reviewThreads` | GraphQL | **~52 points** | 5,000 points/hour |

REST and GraphQL have **separate budgets**, and the one that binds is
GraphQL — by more than an order of magnitude.

GitHub prices a GraphQL call on the nodes it is *asked* for, not the ones
it returns: sum the `first:` values across nested connections, divide by
100, round up. Our query asks for `reviewThreads(first: 100)` with a
nested `comments(first: 50)`, plus the PR's own `comments(first: 100)`:

```
nodes  = 100 + (100 × 50) + 100 = 5,200
points = ceil(5200 / 100)        = 52
```

So the two ceilings are:

```
REST:    5000 / 3  ≈ 1,660 PRs/hour   (≈1,200 once comment surfaces paginate)
GraphQL: 5000 / 52 ≈    95 PRs/hour   ← this is the one you hit
```

At the default `--sleep-ms 250` the wall-clock ceiling is
`3600 / 0.25 = 14,400` PRs/hour, so the API budget binds long before the
sleep does. **Budget a large repo at ~95 PRs/hour and expect a multi-run
backfill**; `--max-prs 90` per run with an hour between runs is the
comfortable shape. `--dry-run` costs nothing on either budget.

`GitHubClient._request` already sleeps on a 403 whose body mentions a
rate limit, honouring `Retry-After` up to 120s — the script does not
duplicate that. What it adds on top: after **two consecutive**
rate-limit signals it stops cleanly, prints the summary with
`"rate_limited": true`, and **exits 0**. Rerun later; the resume marker
means you pay only for what is left.

A "signal" (`neura.github.sync.is_rate_limit_error`) is:

- a `GitHubAPIError` whose message carries GitHub's rate-limit or
  abuse-detection wording — including the `GitHubAPIError(403, "GraphQL
  rate limit: …")` synthesised from an HTTP-200 `RATE_LIMITED` GraphQL
  response, which is how the GraphQL ceiling announces itself;
- HTTP 429;
- the bare `TypeError` the client raises once its rate-limit retries are
  exhausted (`raise last_exc` with `last_exc` still `None` at
  `src/neura/github/client.py`) — that is the primary-rate-limit path, so
  it has to count or the stop can never fire.

A bare **403 is not** a signal. By the time a 403 escapes the client it
is one whose body did *not* mention a rate limit: a permission error
("Resource not accessible by integration"), SAML enforcement, an
archived repo. Those are per-PR errors the run steps over — treating
them as throttling used to abort the entire run, including every
accessible repo behind the inaccessible one.

Read `prs_remaining` together with `repos_remaining`: the first covers
every stale PR the run did not check point in the repos it listed
(failures included), the second counts the repos that were never listed
at all.

### Collateral: the PR review page shares the GraphQL budget

`GET /api/admin/orchestration/proxy/prs/{owner}/{repo}/{n}/comments` calls
the same `reviewThreads` query and, unlike the sync, does **not** degrade
on a rate limit — it maps the 403 to an HTTP error for the whole
response. Exhausting GraphQL with a large backfill (or with the project
"Sync" button on a big repo) therefore breaks the PR review page for
everyone until the budget refills. Run large backfills off-peak, and
prefer `--max-prs` over one unbounded pass.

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
| `threads_incomplete` > 0 | GraphQL unavailable (missing scope, malformed response) or truncated for those PRs. | Grant the scope, then rerun with `--force` — a plain rerun skips them, because the REST half did land and the PR is stamped. Grep the logs for `github.sync_review_threads_unavailable` / `_truncated`. |
| `rate_limited: true` | Two consecutive rate-limit signals. Most likely the **GraphQL** budget (~95 PRs/hour), not REST. | Wait an hour and rerun — the resume marker makes it cheap, and rate-limited PRs are not stamped. Check `repos_remaining` too: repos after the one that stopped were never listed. |
| A 403 in `errors`, `rate_limited: false` | A permission error, not throttling: the App cannot read that repo or PR. | Expected; the run steps over it. Fix the installation's repo access if the whole repo is affected. |
| `prs_remaining` > 0 with `rate_limited: false` and no `--max-prs` | Some PRs failed. | Read `errors`; rerun after fixing. The count includes failures, not just the untouched tail. |
| Everything skipped after a schema change | Resume markers are still current. | `--force`. |

## Escalation

Backfill failures are not user-facing: the corpus is an analytics input,
not a serving path. There is no SEV. Take it to the platform team in the
normal course.

## Changelog

| Date | Author | Kind | Summary | Content changed | Reviewers |
|---|---|---|---|---|---|
| 2026-09-21 | neura-docs-cli | created | Created paired Markdown and HTML documentation scaffold. | true |  |
