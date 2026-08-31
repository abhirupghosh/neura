---
doc_id: runbooks.greptile-review-loop
title: "Runbook — Greptile Review Loop"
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
human_summary: Runbook for using the /check-pr-loop slash command to monitor Greptile PR reviews — polling cadence, score gate, address vs dismiss decisions, and what to do when the loop converges or fails to reach 4/5.
machine_summary: Greptile review loop runbook covering /check-pr-loop slash command, 4-cycle 15-min polling, Greptile score threshold (>= 4/5), comment categorization (critical/suggestion/style/info), auto-fix commit message format, false-positive dismissal pattern, and convergence escalation.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- code-review
- greptile
- github
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.production-deploy
disclosure_group: procedure
source_paths:
  md: docs/runbooks/greptile-review-loop.md
  html: docs/runbooks/greptile-review-loop.html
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
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
order: 50
summary: Runbook for the /check-pr-loop workflow — polling Greptile reviews, fixing comments, re-requesting.
---

# Runbook — Greptile Review Loop

> **Companion HTML:** [greptile-review-loop.html](greptile-review-loop.html)

## Scope

Covers driving a Neura PR to "Greptile score >= 4/5 with no
unaddressed critical comments" using the `/check-pr-loop` slash
command (see [`.claude/commands/check-pr-loop.md`][slash-command]).
This is the gate the `neura-dev-workflow` skill enforces before a
human reviewer is invited.

**In scope:** PRs opened against `main` or `develop` in
`abhirupghosh/neura`. Both Greptile plugin (`mcp__greptile__*`)
and the GitHub-comment-fallback path are covered.

**Out of scope:** human-reviewer comments (those follow the
`pr-review-loop` skill from agent-skills, not this runbook),
auto-merging (humans only), and Greptile project configuration
(owned by `infrastructure` agent).

## Alert / signal

Run the loop:

* **Right after `/push-pr`** completes and the PR is created.
  Greptile takes ~2-5 minutes for its first review on a new PR;
  the loop's first cycle skips the 15-min sleep.
* **After every `fix(review): ...` push** that addresses Greptile
  comments. Greptile re-reviews on push; the new review supersedes
  the old.

Operator-side signals:

* `gh pr view <PR_NUMBER> --json reviews` returns a review from
  `greptile[bot]` or `greptileai`.
* Greptile MCP tool (if present) returns a score and per-comment
  list for the PR.
* `gh pr checks <PR_NUMBER>` shows a `greptile` check.

## Severity

* **SEV-3** — Greptile score is 4/5 but one suggestion-level comment
  remains. Acceptable to merge; either address inline or reply
  explaining the conscious deviation.
* **SEV-2** — Greptile score is 3/5 with valid critical comments.
  PR is not mergeable; address comments and push.
* **SEV-1** — Greptile flags a security issue (SQL injection, secret
  in code, missing tenant pin on a RLS-scoped query). Treat as
  blocking regardless of overall score.

## Cause: first-cycle pass (happy path)

**Diagnosis.** PR was opened cleanly. Greptile's first review lands
4/5 or 5/5 with no critical comments.

**Recovery (verification).**

1. **Invoke the loop:**
   ```bash
   # From inside Claude Code, after /push-pr completes:
   /check-pr-loop
   ```
   The first cycle skips the 15-minute wait and immediately fetches
   the Greptile review.
2. **Read the score.** If `>= 4/5` AND zero unaddressed critical
   comments, the loop reports success and exits.
3. **Confirm via `gh`:**
   ```bash
   gh pr view <PR_NUMBER> --json reviews,comments \
     | jq '.reviews[] | select(.author.login | test("greptile"))'
   ```
4. **Mark the PR ready for human review.** Tag the appropriate
   reviewer per the PR template; the human-review queue is a
   separate process (`pr-review-loop` skill).

## Cause: addressable comments (iterate)

**Diagnosis.** Greptile returns 3/5 or lower, or comments tagged
"critical" / "bug". For each comment, decide: address or dismiss.

**Recovery.**

1. **Categorize each Greptile comment**:
   * **Critical bug** — address. Examples: missing `await`, unhandled
     exception that drops user data, RLS bypass.
   * **Suggestion** — address if cheap, reply with rationale if not.
     Examples: "consider extracting this helper", "this could be
     async".
   * **Style** — usually skip; reply with a note about
     `ruff`/conventions.
   * **Informational** — acknowledge but no code change needed.
2. **For comments to address, edit the code.** Use the same agent
   patterns as feature work — read the file, edit it, run
   `uv run ruff check src tests` and `uv run pytest` locally.
3. **For comments to dismiss as false positives, reply via `gh`:**
   ```bash
   gh pr review <PR_NUMBER> --comment --body "$(cat <<'EOF'
   Greptile: this is a conscious deviation. <Reason — usually one of:
   - Project convention is to use X here (see CLAUDE.md §Y).
   - The flagged pattern is required by <library/version>.
   - Test coverage for this branch is in <test file>.
   EOF
   )"
   ```
4. **Commit and push the addressed comments:**
   ```bash
   git add -A
   git commit -m "fix(review): address Greptile feedback [<owner/repo#N>]"
   git push
   ```
5. **Wait for Greptile to re-review** (~15 min). The loop's next
   cycle picks up the new review automatically.
6. **Repeat until score >= 4/5 and no unaddressed critical comments**,
   up to 4 cycles total.

## Cause: Greptile flags a security issue

**Diagnosis.** Greptile comment includes terms like "SQL injection",
"missing tenant pin", "secret in code", or "RLS bypass". Even if
the overall score is high, security comments are blocking.

**Recovery.**

1. **Stop the loop.** Do not push further until the security comment
   is resolved.
2. **For SQL injection / missing tenant pin**: review the affected
   query. Confirm parameter binding is used everywhere, and confirm
   the surrounding code uses `SET LOCAL app.current_tenant_id` per
   [`rls-verification`][rls-verify].
3. **For accidentally-committed secrets**: rotate immediately per
   [`secret-rotation`][secret-rotation] "emergency" flavor, then
   amend the PR to remove the secret. (If the secret already pushed
   to a public branch, rotation is the priority; the git history
   rewrite is secondary.)
4. **For RLS bypass**: route to [`rls-verification`][rls-verify]
   to confirm the policy is correct, then update the code path
   to honor RLS.
5. **Log the bug** via `/log-bug` so future agents learn the pattern.

## Cause: loop fails to converge (4 cycles, still <4/5)

**Diagnosis.** After 4 cycles (~60 minutes), Greptile is still
returning a score below 4/5. Usually one of:

* A comment is being interpreted as addressable but Greptile keeps
  re-flagging it (signal vs noise mismatch).
* A new comment lands every cycle (the PR is too large; Greptile
  surfaces new issues as it reads further).
* A comment is genuinely intractable in the current PR scope.

**Recovery.**

1. **Stop the loop.** The `/check-pr-loop` slash command exits after
   4 cycles automatically.
2. **Summarize state** to the user: which comments were addressed,
   which remain, and your assessment of each remaining one.
3. **Decide with the merge author**:
   * **Split the PR** — if the loop won't converge because the diff
     is too large, carve out the controversial subset into a
     follow-up PR.
   * **Override Greptile** — if remaining comments are all false
     positives, post a summary reply on the PR explaining the
     decision and tag a human reviewer. Greptile score isn't
     hard-required for merge if the human approves.
   * **Pause** — if you genuinely need more time (e.g. a refactor
     surfaces new tests that need writing), comment the GitHub Issue
     and come back later.
4. **Add a bug-journal entry** if a recurring Greptile pattern is
   showing up across PRs (e.g. "Greptile keeps flagging X but our
   convention is Y"). This helps future agents calibrate.

## Escalation

* **SEV-1 trigger**: Greptile flags a confirmed security issue.
  Block the PR; route to the appropriate security runbook
  ([`rls-verification`][rls-verify] or
  [`secret-rotation`][secret-rotation]).
* **SEV-2 trigger**: 4-cycle convergence failure with critical
  comments remaining. Notify the merge author; do not auto-merge.
* **Code ownership**: `/check-pr-loop` slash command at
  [`.claude/commands/check-pr-loop.md`][slash-command]. Greptile
  config is in the Greptile dashboard, owned by `infrastructure`.
* **Past incidents / linked work**: scan
  `.claude/bugs/JOURNAL.md` for `greptile` tag.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[slash-command]: ../../.claude/commands/check-pr-loop.md
[rls-verify]: rls-verification.md
[secret-rotation]: secret-rotation.md
