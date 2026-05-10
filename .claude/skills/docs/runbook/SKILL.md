---
name: docs-runbook
description: "Use when writing an operational runbook: a step-by-step procedure an on-call engineer or agent runs to deploy, debug, recover, or migrate. Routes from the docs router."
---

# Operational Runbook

A runbook is task-oriented: someone with the right credentials should be able to follow it top-to-bottom and complete the task without prior context. Lives at `docs/{name}-runbook.md` (or `docs/runbooks/{name}.md` once the directory exists).

## When to write one

Write a runbook when:

- A procedure will be repeated by humans or agents (deployment, cutover, incident recovery, periodic maintenance).
- The procedure has decision points the operator must navigate (if/then branches).
- The procedure spans multiple systems or commands and order matters.
- The procedure has a non-trivial rollback path.

**Skip** for: one-off scripts, tasks fully automated by CI, anything that can be safely re-run via `make` or `npm` script without consequence.

## Steps

1. **Copy the template** at `.claude/skills/docs/templates/runbook.md` to `docs/{name}-runbook.md` (or appropriate path).
2. **Fill in the frontmatter.** Required: `doc_id` (`runbook.{name}`), `type: runbook`, `status`, `owner`, `created_at`, `last_reviewed_at`, `review_due_at`, `human_summary`, `machine_summary`. See `.claude/skills/docs/reference/frontmatter.md`.
3. **Write the Prerequisites section first.** What credentials, tools, env access does the operator need? Anything not on this list shouldn't be assumed later in the runbook.
4. **Write the procedure as numbered steps.** One action per step. Include the exact command, expected output, and what to do if the output differs.
5. **Add a Rollback section.** What to do if any step fails. Don't assume the operator will figure it out — be explicit.
6. **Add a Verification section** at the end. How does the operator know the procedure succeeded? Specific metrics, queries, or UI checks.
7. **Add a Troubleshooting section.** Known failure modes and how to recover from each.
8. **Cross-link** from any ADR, feature spec, or PR page that references this procedure.

## Required sections in order

```text
1. Prerequisites (credentials, tools, env access, knowledge prereqs)
2. Procedure (numbered steps with commands and expected output)
3. Verification (how to confirm success)
4. Rollback (what to do if a step fails)
5. Troubleshooting (known failure modes + recovery)
6. Related docs (ADRs, feature specs, dashboards)
```

Optional:
- Pre-cutover checklist (for cutover/migration runbooks)
- Post-cutover monitoring (what to watch for the next 24h)

## Conventions

- **Every command is copy-pasteable.** No prose interleaved with bash that breaks copy-paste. Use fenced code blocks.
- **Include expected output.** "You should see `OK` printed" — so the operator knows when something's wrong.
- **One command per step.** If a step has 3 commands, it's really 3 steps. Split it.
- **Use real env-var names from the runtime.** Not placeholders like `<YOUR_TOKEN>`. Reference the actual variable: `${RAILWAY_TOKEN}`. The operator knows where to set it.
- **Time-box each step.** "This takes ~30 seconds" — so the operator knows whether to wait or investigate.
- **Be explicit about destructive operations.** Mark them with a callout: `> ⚠️ Destructive: this drops the schema. Confirm you have a backup.`
- **Write for the on-call who's paged at 3am.** Short sentences, no jargon, no assumed context beyond what's in Prerequisites.

## Status lifecycle

```text
Draft → Validated → Maintained
              ↘ Deprecated → Archived
```

- **Draft**: written but not yet executed end-to-end.
- **Validated**: someone ran it successfully at least once. Record who and when in the frontmatter (`last_validated_by`, `last_validated_at`).
- **Maintained**: the canonical runbook for the procedure. Re-validate every `review_due_at`.
- **Deprecated**: replaced or no longer needed. Link the replacement.

## Reference

The canonical example in this repo is `docs/railway-postgres-cutover.md`. When in doubt, follow its structure (Prerequisites → numbered steps → verification commands at each step → Rollback at the end).

The design rationale lives in `.context/attachments/pasted_text_2026-05-10_02-12-07.txt` (section 4.1, "Runbooks").
