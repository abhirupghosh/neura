---
name: docs
description: "Use when creating, updating, or reviewing documentation in docs/ — feature specs, ADRs, runbooks, per-PR pages, or any HTML/Markdown doc. Routes to the right sub-skill so you don't load the entire spec upfront."
---

# Documentation Skill (Router)

Neura's docs follow a **dual-surface** model: every meaningful page exists as both a human HTML view (rich, scannable, progressive disclosure) and an agent Markdown view (clean, deterministic, with structured metadata). The two views are generated from the same canonical content.

**Do not read this entire skill in one shot.** Pick the row that matches your task and Read only that file. Each sub-skill is self-contained.

## Routing

| You want to … | Read this |
|---|---|
| Document a PR you just merged or are about to merge | `.claude/skills/docs/pr-page/SKILL.md` |
| Write a feature spec (new capability, behavior change) | `.claude/skills/docs/feature-spec/SKILL.md` |
| Record an architectural decision | `.claude/skills/docs/adr/SKILL.md` |
| Write an operational runbook | `.claude/skills/docs/runbook/SKILL.md` |
| Look up the required frontmatter schema | `.claude/skills/docs/reference/frontmatter.md` |
| Reuse an HTML component (badge, card, layout) | `.claude/skills/docs/reference/html-components.md` |
| Generate the agent context pack (`.md` + `.context.json`) | `.claude/skills/docs/reference/agent-context-pack.md` |
| Run pre-merge QA on a doc PR | `.claude/skills/docs/reference/governance.md` |

Templates for every page type live in `.claude/skills/docs/templates/`. Don't reinvent the structure — copy a template and fill it in.

## Universal rules (apply to every doc)

These few rules apply across all doc types. The sub-skills don't repeat them — they assume you've internalized these:

1. **Every doc has frontmatter.** Required fields: `doc_id`, `title`, `type`, `status`, `owner`, `created_at`, `last_reviewed_at`, `review_due_at`, `human_summary`, `machine_summary`. See `reference/frontmatter.md` for the full schema.
2. **HTML and Markdown are dual surfaces, not duplicates.** Both are generated from the same source (frontmatter + body). HTML is for humans; Markdown + `.context.json` is for agents. Every human-visible fact must have a Markdown equivalent — if it doesn't, the doc is invalid.
3. **First screen earns the rest of the page.** The top of every HTML page must answer: *what is this, why does it matter, who owns it, what decision is needed, what systems are affected, is it current.*
4. **Three reading modes.** Skim (30 seconds — summary, status, impact), Review (3 minutes — risks, alternatives, rollout), Deep dive (15+ minutes — APIs, data models, runbooks). Use progressive disclosure (`<details>`, expandable sections) for the deep-dive content.
5. **Link via typed edges.** Use the schema vocabulary (`implements`, `depends_on`, `governed_by`, `verified_by`, `supersedes`, etc.) instead of free-form prose links. See `reference/frontmatter.md`.
6. **HTML lives under `docs/`.** Per-PR pages go in `docs/pr/{number}-{slug}.html`. Feature specs in `docs/features/`. ADRs in `docs/adrs/`. Runbooks at the top level of `docs/`. The styling sheet at `docs/_assets/style.css` is shared — link to it via relative path.
7. **Index everything.** Every new HTML page gets a row in the relevant index (`docs/index.html`, `docs/pr/index.html`). Orphan pages are invisible.
8. **Run the parity check before committing.** `bash scripts/check-docs-parity.sh` exits 1 if any `.html` lacks a `.md` sibling (or vice versa) under `docs/`. Both surfaces must move together — when you create or update one, create or update the other in the same commit.

## When in doubt

- The full design rationale (~1000 lines of research and references) lives in `.context/attachments/pasted_text_2026-05-10_02-12-07.txt`. Read it only if you're deciding on a system-level change to how docs work — not for routine page-writing.
- For the existing live example, see `docs/pr/66-driver-config.html` — it's the canonical reference for what a per-PR page should look like.
