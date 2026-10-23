---
doc_id: projects.033-prompt-quality-and-rework
title: 033 — Prompt quality, session failure modes and rework (deterministic)
section: projects
type: spec
doc_kind: project_spec
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-09-25'
last_updated: '2026-10-23'
last_reviewed_at: '2026-09-25'
review_due_at: '2026-12-24'
review_cadence: 90d
human_summary: Deterministic measurement, with no LLM spend, of prompt specificity, agent session failure
  modes, the PR review comments that follow, and rework found via SZZ blame, as ground truth for a later
  LLM recommendation layer.
machine_summary: 'Project 033 spec: capture joins over telemetry_fact_prompts and sessions, per-prompt
  quality features, session failure modes, review-comment classification, SZZ rework inside and outside
  PRs, linking outcomes to prompts, validation, build order, jev ingestion scoring (telemetry migration
  021) and commit attribution (telemetry 023_commits, main 078).'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- telemetry
- productivity
- github
related_docs:
  implements: []
  depends_on:
  - projects.032-productivity-dashboard
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.033-prompt-quality-and-rework.insights-ui
disclosure_group: project
source_paths:
  md: docs/projects/033-prompt-quality-and-rework/spec.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-10-23'
  author: devin
  change_type: corrected
  summary: Replaced obsolete trajectory-branch reuse guidance with current session-PR and commit-attribution code references; kept six goal-level trajectory metrics as optional, unimplemented follow-up.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-09-25'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# 033 — Prompt quality, session failure modes and rework (deterministic)

## Goal
Help everyone write better prompts and work better with agents by measuring, without any LLM spend:
1. how specific each human prompt is,
2. which failure modes each agent session shows,
3. how many PR review comments (and which kinds) follow from those sessions, and
4. which merged PRs later needed a fix, revert or cleanup (git blame / SZZ), including outside PR review.

An LLM layer comes later: it reads only flagged prompts/sessions and writes recommendations. The deterministic
features below stay the ground truth it is evaluated against.

## Historical baseline (2026-09-25)
- Telemetry: `telemetry_fact_prompts`, `telemetry_fact_agent_questions`, `telemetry_fact_productivity_sessions`
  (project 032); `telemetry_fact_sessions` (interruptions, tool denials, stuck loops, outcome); rewound branches
  (`telemetry/branching.py`).
- GitHub (main DB): ~3,000 PRs since 2026-05-28 in `github_prs`; ~4,500 comments in `github_pr_comments` with
  `reviewer_kind` (human 1,506 / ai_reviewer 1,303 / ci_bot 1,406 / unknown 315), path/line/thread/commit ids.
- Session → PR join today: branch match covers 290 of 2,938 PR head branches, because `telemetry_sessions.branch`
  keeps the *first* branch seen (`telemetry_repo.py` COALESCE upsert). Session events contain 1,881 distinct
  `github.com/.../pull/N` URLs (mostly `gh pr create` output) that nothing extracts yet.
- Gaps at that time: no commits/SHAs/files per PR; no full-history clone (GitNexus clones are `--depth 1`);
  comment content is unclassified; `is_resolved` NULL on REST-only backfills.

### Current attribution implementation (2026-10-23)
- The hourly `process_session_pr_linkage` job in
  [`src/neura/queue/jobs/session_pr_linkage.py`](../../../src/neura/queue/jobs/session_pr_linkage.py)
  calls `run_incremental` in
  [`src/neura/telemetry/session_pr_derivation.py`](../../../src/neura/telemetry/session_pr_derivation.py).
  It persists PR URL links, branch sightings and commit SHA sightings in `telemetry_session_prs`,
  `telemetry_session_branches` and `telemetry_session_commits`, and matches branches against main-DB PR heads.
  Extraction rules live in
  [`src/neura/telemetry/session_prs.py`](../../../src/neura/telemetry/session_prs.py).
- `resolve` in
  [`src/neura/telemetry/originating_sessions.py`](../../../src/neura/telemetry/originating_sessions.py)
  uses commit evidence before PR-link fallbacks, with pure helpers in
  [`src/neura/telemetry/commit_attribution.py`](../../../src/neura/telemetry/commit_attribution.py).
  The review-comment consumer is
  [`src/neura/github/comment_objective_derivation.py`](../../../src/neura/github/comment_objective_derivation.py).
  See **Commit attribution** below for the evidence precedence and human-steered-root requirement.
- The six goal-level trajectory metrics in
  [#406](https://github.com/abhirupghosh/neura/issues/406) remain **optional, unimplemented follow-up**,
  not shipped functionality. If pursued, build on the attribution data above, not a separate trajectory schema.
  [#330](https://github.com/abhirupghosh/neura/pull/330) was closed unmerged; its branch is not an
  implementation dependency. Salvaging its reference docs and implementing those metrics are outside this update.

## Pipeline

### 1. Capture (joins)
- Extract PR URLs from tool output (`tool_result`, `exec_command_end`) → `telemetry_session_prs(session_id, repo, pr_number, source='url'|'branch'|'sha', first_seen)`.
- Record every branch a session is on (`telemetry_session_branches(session_id, branch, first_seq)`), not just the first.
- Full-history bare mirrors per repo (`--filter=blob:none`), commit→PR map from squash-merge ` (#N)` suffixes on
  `git log --first-parent`, fallback `GET /repos/{o}/{r}/commits/{sha}/pulls`; store `github_pr_commits(repo, pr_number, sha)`.

### 2. Prompt quality features (per human prompt)
Regex/lexicon features: path or file reference, backticked identifiers, pasted error/stack trace, acceptance criteria
(`should|must|expect|done when|so that`), verification instruction (`run tests|pytest|verify|screenshot|curl`),
constraints (`don't|only|without|must not`), examples/code fences, repro steps, ticket/PR links, length bin,
question vs imperative, vagueness lexicon (`fix it|clean up|better|somehow|etc|stuff`), multiple asks.
Evidence: verification in the prompt was the top predictor of adopted code in 265 OSS PR prompts (arXiv 2606.19644);
knowledge gaps appeared in 44.6% of prompts in ineffective conversations vs 12.6% in effective ones (arXiv 2501.11709).

### 3. Session failure modes
| Mode | Deterministic rule |
|---|---|
| Correction loop | user turn after agent turn matches `^(no\b|not what|that's not|I meant|I said|wrong|actually,|instead|revert|undo)` or `still (broken|failing|wrong)` |
| Retry spiral | same normalised command fails ≥3 times consecutively |
| Search loop | ≥10 consecutive read/search calls with no edit and no validation run |
| Thrashing | ≥3 edits to the same file/hunk not surviving to the final diff; `git restore/reset/checkout --` in-session |
| False progress | agent claims `tests pass|done|fixed` while the last test exited non-zero or none ran |
| Post-compaction loss | correction turn or re-read of already-read files after a compaction marker |
| Scope creep | changed files never mentioned by any prompt |
| Avoidable question | agent question whose answer (path/value) appears in an earlier prompt |
| Existing | interruptions, tool denials, stuck loops, rewound branches, outcome |
Evidence: arXiv 2605.29442, 2607.09510, 2607.06184, 2603.24631, 2511.00197.

### 4. Review comment classification
First match wins: spec mismatch (`not what (was|we) (asked|wanted)|out of scope|the (ticket|issue|spec) (says|asks)|misunderstood`),
defect, missing tests, design, docs, nit, question, ack. Human and AI-reviewer comments are counted separately.
"Addressed" = resolved OR outdated OR a later commit changed lines within ±10 of the comment OR reply matches
`done|fixed|updated` as an affirmative statement: not a question, and no negation or future marker such as "hasn't",
"not … yet" or "will be" in the five preceding words. Backfill comments via GraphQL so resolution is populated.
Thread-state patches, reply-state patches and reply deletions re-derive the thread root's fact inline. They also mark
it stale for `scripts/backfill_comment_facts.py`. Structured AI markers (Greptile badges, CodeRabbit category lines)
count only for AI-reviewer authors and only outside quoted or fenced text. Every pattern runs in linear time, and bodies
are capped at 20,000 characters because classification runs inside the webhook and sync write path.
Taxonomy: Turzo & Bosu 2023 (arXiv 2302.11686).

### 5. Rework via SZZ (inside and outside PRs)
- Fix labelling: exact — `Revert "…"`, `This reverts commit <sha>`, "introduced by <sha>/#N"; heuristic — `fix:`/`hotfix`
  prefix or branch, fix/regression keywords, bug-labelled linked issue; `chore:|refactor:|style:|docs:` = rework, not defect.
- Inducing commit: R-SZZ (PySZZ) — blame deleted/modified lines of the fix at `fix^` with `-w -M -C`, auto-built
  `.git-blame-ignore-revs` (formatter/mass-rename commits), skip blank/comment/import/generated/lockfile lines, candidates
  must predate the fix, keep most recent; >10 candidates → low confidence. Also emit B-SZZ as high-recall set.
  Published: R-SZZ precision 0.66, 0.73 with date filter (Rosa et al., ICSE 2021, arXiv 2102.03300).
- Metrics per person and per agent-vs-human PR: defect-inducing PR ratio (7/30 days), revert rate, 21-day churn
  (GitClear), chore follow-up ratio. Exclude fixes inside the same PR or stacked PRs opened before merge.
  Reference: agent PRs get verified fixes at 1.62× the odds of human PRs in the same repos (arXiv 2609.26847).

### 6. Linking outcomes to prompts
Outcome per PR: comments per 100 changed lines (human / AI separately), spec-mismatch share, review rounds, follow-up
commits after first review, later fixes (SZZ). Explanatory: the originating sessions' prompt features and failure modes.
Controls: log PR size, repo, reviewer, author, task type, touches-tests, period, multi-session PRs. Methods:
negative-binomial with size offset and random effects; within-author comparisons (same person's specific vs vague prompts);
coarsened exact matching; Benjamini–Hochberg across features; repo-clustered bootstrap CIs.

## Validation
Hand-label ~200 prompts, session turns, comments and SZZ links; report precision/recall (Wilson intervals) per rule
and two-rater κ before any number reaches the UI.

## Build order
1. Capture: PR-URL extraction + session branches + backfill; commit→PR map; GraphQL comment backfill.
2. Prompt features, failure-mode rules, comment classifier (facts tables, same hourly job as 032).
3. SZZ: mirrors, fix labelling, blame, rework metrics.
4. Validation sample, then "Prompt quality" and "Rework" tabs in /productivity.
5. Later: LLM recommendations over flagged items, evaluated against these features.

## Known gaps
- **Commit-touch evidence is off in production (deferred to step 3).** `addressed` can also use "a later commit
  changed lines within ±10 of the comment" (`commit_touch`). But `github_pr_commits` stores only SHAs and timestamps.
  The deriver has a `touched_lines` hook for diffs, and nothing in production supplies it yet. Step 3 builds the git
  mirrors and supplies it from `git diff <sha>^ <sha> -- <path>`. Until then, `addressed` rests on resolved, outdated
  or reply evidence alone. Rows with later commits but no diff carry the informational token
  `later_commit_unverified`, which never counts as addressed: `detect_addressed` decides `addressed` before it
  appends the token. Until step 3 ships, addressed rates are a lower bound.

## jev ingestion scoring (telemetry migration 021)
Validation against two raters (Sonnet + `typesafe-ai/jev`) kept three prompt rules as trustworthy (precision ≥ 0.75:
`path_ref`, `error_trace`, `constraint`) and showed the semantic ones are not (`vague` 0.05; `link_ref`, `repro_steps`
broken; `identifier_ref`/`example`/`verification` weak) and most failure-mode rules sit at 0–0.26 precision. jev agreed
with Sonnet on 76–97% of labels per feature at ~0.1 s and $0.042 / 1M input tokens, so the hourly job now asks it.
The deterministic rows are unchanged; they stay the audit trail.

- **Gate.** Only when `JEV_ENABLED=true` and `AI_GATEWAY_API_KEY` is set (`client_from_settings`); every request asks
  for zero data retention and answers not routed to a ZDR provider are refused (`neura/telemetry/jev.py`).
- **Question sets** (`neura/telemetry/jev_questions.py`, versioned; bump the version when wording changes):
  `prompt_semantic.v2` (booleans for vague, acceptance_criteria, verification, multiple_asks, question,
  identifier_ref, example, repro_steps; five independent spec-criterion booleans — names_components,
  states_done_criteria, says_how_to_verify, states_constraints, gives_context — with
  `spec_score = mean(probabilities)` and the per-criterion probabilities stored in `spec_criteria_probs`; a
  `choice` task type). Jev's `score` type is not used: its criteria are ordered levels (it returns an interpolated
  rung index), not a checklist. The coach (`prompt_coach.v2`) asks the same five booleans; `failure_mode_confirm.v1` (one boolean per mode, only the candidate's own mode is asked, against a
  ≤ 20k-char window of the rule timeline with the rule's evidence marked `>>>`), `session_outcome.v1` (first ask,
  final agent message, changed files, last test/lint/build outcomes → `choice` outcome + "beyond the ask").
- **Candidates.** Rules are high-recall candidate generators: widened thresholds (`CANDIDATE_THRESHOLDS`: retry 2,
  search 7, thrash 2, compaction re-reads 2, scope creep 1 file) add rows with `rule_fired = false`. Readers that
  count strict rule detections filter `rule_fired`.
- **Tables.** `telemetry_fact_prompt_jev`; nullable jev columns on `telemetry_fact_session_failure_modes`
  (`confirmed = jev_prob >= 0.5` is computed in `telemetry_session_failure_modes_effective`, not stored, so the
  migration never rewrites that live table); `telemetry_fact_session_outcomes` (sessions idle ≥ 2 h);
  `telemetry_prompt_quality_jev_retry`. Answers are keyed by an input hash, so re-derivation never re-asks an
  unchanged question and disabling jev never erases answers.
- **Effective reads.** `telemetry_prompt_quality_effective`: the rule for path_ref / error_trace / constraint, jev
  probability ≥ 0.5 for the semantic features (NULL until jev scored the prompt; never a fallback to the imprecise
  rule), plus `spec_score` and `task_type`. `telemetry_session_failure_modes_effective`: jev-confirmed rows plus
  `interruption` / `tool_denial` (mechanical counts, not re-judged).
- **Backfill.** `scripts/backfill_prompt_quality.py --jev` (full re-derivation with scoring, resumable) or `--jev-only`
  (only steered sessions whose jev pass is missing or stale, own resumable cursor). Token use is in the progress log
  and the run's state row (`jev_tokens`).

## Commit attribution (telemetry migration 023_commits, main migration 078)
Linking a review comment to its session through the PR alone ("opened it", "worked on its branch") left most comments
unattributed. Commits are what reviewers comment on, so `originating_sessions.resolve` now tries commit evidence
first, for every tool:

1. **Trailer** — `Claude-Session:` / `Agent-Session:` in a PR commit message (full messages come from GitHub;
   `github_pr_commits` keeps only headlines).
2. **Commit log** — `telemetry_commits`, one row per `(repo, sha)` from the agent-skills `post-commit` hook
   (`POST /api/telemetry/commits`, or `type='git_commit'` events in `/events`): harness (`human` when no agent),
   its external session id, branch, cwd, time.
3. **SHA in output** — `telemetry_session_commits`: the `[branch abc1234] msg` line a session printed when it
   committed, extracted by the session→PR derivation for any captured tool (Codex included); short SHAs are
   prefix-matched (unique match, ≥ 7 chars) against the PR's full SHAs in the same repo.
4. The existing created-PR / tried-create / head-branch rules.
5. **Fuzzy** (`medium`) — a session of the committer (commit-log user, else the PR author's linked user) in the same
   repo or cwd, active within 30 minutes before a PR commit.

Inline comments are first attributed to the PR commit that last touched the commented line (GraphQL `blame` at the
comment's original commit); rules 1–3 run on that commit alone (`<rule>@line`) before all PR commits. Every rule still
rolls up to a human-steered root with a prompt before the comment. A comment with no session is queued `no_session`
with `unattributed_reason` (`written_by_hand`, `author_no_telemetry`, `bot`, `tool_not_captured`, `no_match`), shown as
the review panel's "Why not linked" lens. Backfill: `scripts/backfill_session_prs.py` (re-derives SHA sightings), then
`scripts/backfill_comment_objective.py --include-queued --reattribute`.
