# Documentation Governance Checklist (Reference)

Run this before requesting review on any doc PR. CI will eventually enforce most of these — until then, run them by hand.

## Required for every page

- [ ] **Frontmatter is complete.** All required fields per `.claude/skills/docs/reference/frontmatter.md` for the page's `type`.
- [ ] **`doc_id` is unique** across the docs corpus. Grep `docs/` for the value before merging.
- [ ] **Owner is specified** (team or person). Anonymous docs rot.
- [ ] **`human_summary` exists** and is at most two sentences.
- [ ] **`machine_summary` exists** and is one sentence written with retrieval entities.
- [ ] **HTML and Markdown are in parity.** Every human-visible fact in the HTML has a Markdown equivalent (see the parity table in `agent-context-pack.md`).
- [ ] **First screen earns the rest of the page.** A reader who reads only the hero + summary should know what this is, why it matters, who owns it, and what decision is needed (if any).
- [ ] **Three reading modes supported** (for long pages). Skim content above the fold, review content in the next screens, deep-dive content in `<details>` or appendices.
- [ ] **All internal links resolve.** Click through every `href` to a relative path. None should 404.
- [ ] **Indexed.** Page appears in the relevant index (`docs/index.html` for top-level, `docs/pr/index.html` for PR pages, etc.).
- [ ] **`last_reviewed_at` is today** (or the date you actually reviewed it).
- [ ] **`review_due_at` is set** to a sensible future date (default: 90 days).
- [ ] **No `TODO`, `FIXME`, or `XXX`** in checked-in content unless wrapped in an explicit "Open Questions" section.

## Required for feature specs

In addition to the universal checks:

- [ ] **All required sections present** (Summary, Decision required, Problem, Current behavior, Proposed behavior, Affected systems, API changes, Architecture, Alternatives, Risks, Rollout, Test plan, Observability, Security, Open questions, Related). Sections that don't apply are written as `## <Heading>\n\nNone — _<reason>_.` rather than omitted.
- [ ] **Decision required** is a single, specific question (not "approve this spec").
- [ ] **Rollback plan** is documented under the Rollout section.
- [ ] **Architecture diagram** is included as Mermaid/PlantUML source (so agents can read it) plus a rendered SVG/image (for humans). At minimum a C4 context diagram.
- [ ] **Reviewer prompts** section exists with at least architecture, API, security, and operations prompts.
- [ ] **Status pill matches the frontmatter `status`** in HTML.
- [ ] **All `related_docs` entries point to docs that actually exist.**

## Required for ADRs

- [ ] **Single decision** documented. If you wrote two decisions in one ADR, split it.
- [ ] **`status` is set** to `proposed`, `accepted`, `rejected`, `deprecated`, or `superseded`.
- [ ] **Decision section is one or two sentences** of the actual choice.
- [ ] **Consequences cover both positive and negative.** "Only positive consequences" is a smell — every real decision has tradeoffs.
- [ ] **Alternatives considered are listed** with one-line reasons each was rejected.
- [ ] **`supersedes` and `superseded_by` are bidirectional.** If ADR-0050 supersedes ADR-0042, then ADR-0042's frontmatter must include `superseded_by: adr.0050.<slug>`.
- [ ] **Body is in present tense.** "We use X" not "we will use X."

## Required for runbooks

- [ ] **Prerequisites section** lists all credentials, tools, env access, and knowledge prereqs.
- [ ] **Procedure has numbered steps.** One action per step.
- [ ] **Every command is in a code block** and copy-pasteable.
- [ ] **Expected output documented** for each non-trivial step.
- [ ] **Rollback section exists** even if the procedure is non-destructive (just say "no rollback needed because…").
- [ ] **Verification section exists** describing how to confirm success.
- [ ] **Destructive operations are flagged** with a callout.
- [ ] **`last_validated_at` and `last_validated_by` are filled** if the runbook has been executed end-to-end.

## Required for per-PR pages

- [ ] **Hero includes** title, subtitle, type/initiative pills, GitHub PR link, commit hashes, file/line stats, "stacked on" parent.
- [ ] **Summary section** is 1–3 sentences.
- [ ] **Detailed changes** are grouped by concept in `.card` blocks (not file-by-file).
- [ ] **Tests added section** lists the new test files and what they cover.
- [ ] **Verification table** with PASS/PENDING badges.
- [ ] **Stack-nav at bottom** points to the previous and next PR in the stack (or back to the index for standalone PRs).
- [ ] **Row added to `docs/pr/index.html`** in the relevant initiative table.

## Cross-cutting checks

- [ ] **No secrets, tokens, or PII in any doc.** Run a quick visual scan for `sk-`, `ghp_`, `xoxb-`, email addresses you don't recognize, IP addresses, etc.
- [ ] **No screenshots without text equivalents.** Visual-only facts violate the HTML/Markdown parity rule.
- [ ] **Status lifecycle is consistent.** If a feature is `Shipped`, the PRs that shipped it are linked from the spec.
- [ ] **Stale docs warned.** If you're updating a doc whose `review_due_at` has passed, also update `last_reviewed_at`.
- [ ] **Heading hierarchy is semantic.** `<h1>` once, then `<h2>`, `<h3>` in order. Don't skip levels.

## What CI will enforce (eventually)

These are not yet automated. Plan to add as GitHub Actions checks:

- `doc_id` uniqueness across the corpus
- Required frontmatter fields per `type`
- Internal link resolution (no 404s)
- Stale-page detection (`review_due_at` in the past)
- HTML/Markdown parity check (every HTML page has a `.md` counterpart for non-PR types)
- Bidirectional `supersedes` / `superseded_by` consistency for ADRs
- Required sections present in feature specs and runbooks
- Heading order and semantic hierarchy

## When the checklist fails

Don't merge. Fix the failing items first. Most failures are quick — missing field, broken link, dropped section. The few that are slow (writing a missing rollback plan, generating an architecture diagram) are exactly the ones that block reviewers later if shipped without.

## Reference

The full set of checks is derived from sections 13.3 and 17 of `.context/attachments/pasted_text_2026-05-10_02-12-07.txt`.
