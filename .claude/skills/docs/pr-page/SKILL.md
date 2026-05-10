---
name: docs-pr-page
description: "Use when documenting a PR: creating a new HTML page under docs/pr/{number}-{slug}.html that captures what shipped, why, and how to verify it. Routes from the docs router."
---

# Per-PR Documentation Page

Used to document a significant PR after it's been opened or merged. Output is a self-contained HTML page that lives in `docs/pr/` and gets indexed in `docs/pr/index.html`.

## When to write one

Write a PR page when **any** of these are true:

- The PR introduces or changes a public API, schema, or contract.
- The PR is part of a multi-PR initiative (e.g. a stack like #66–#69).
- The PR ships a non-trivial behavior change a reviewer would benefit from seeing in context.
- The PR will be cited from a runbook, ADR, or feature spec.

**Skip** for: routine bug fixes, dependency bumps, doc-only changes, single-file refactors.

## Steps

1. **Copy the template** at `.claude/skills/docs/templates/pr-page.html` to `docs/pr/{pr-number}-{slug}.html`. Slug is 2–4 kebab-case words describing the change (`66-driver-config`, `67-migrations-and-repos`).
2. **Fill in the hero section** (title, subtitle, pills, GitHub link, commit refs, file/line stats, "stacked on" reference).
3. **Write the Summary section** in 1–3 sentences. Treat this as the "30-second read" — what shipped and the *one* reason it matters. Reviewers who only read this should be able to triage the PR.
4. **Write the Detailed changes section.** Use one `.card` per concept (one new module, one rewritten subsystem, one config change). Each card has an `<h3>` with the file path or feature name and a `<span class="commit-ref">` for the commit hash. Don't list every file — group by concept.
5. **Write the Tests added section** — files added/modified, how many cases, what they cover at a one-line summary level.
6. **Write the Verification table** — empirical proof the PR works. Use `<span class="check">PASS</span>` or `<span class="warn">PENDING</span>` badges. Each row should be a check a reviewer (or you, post-merge) actually ran.
7. **Add the stack-nav at the bottom.** If the PR is in a stack, link to previous and next; otherwise link back to the archive index. See the template for markup.
8. **Update `docs/pr/index.html`** — add a row to the appropriate initiative table. If the PR isn't in an existing initiative, create a new `<h2>` section.
9. **Cross-link.** If the PR belongs to an initiative summary (e.g. `docs/postgres-cutover-changelog.md`), link both ways.

## Required frontmatter

PR pages don't use YAML frontmatter (they're HTML), but they MUST carry the equivalent metadata in the hero:

- Title in `<h1>`
- One-line subtitle in `.subtitle`
- Pills for type/initiative/step
- GitHub PR link
- Commit hashes
- Diff stats (`N files · +X / −Y`)
- "Stacked on" parent (or `main`)

This metadata mirrors what `reference/frontmatter.md` defines for non-HTML pages. Keep them aligned.

## Required sections in order

```text
1. Hero (title, subtitle, meta)
2. Summary (1–3 sentences, the 30-second read)
3. Detailed changes (cards grouped by concept)
4. Tests added
5. Verification (table with PASS/PENDING badges)
6. Deferred / out of scope (if applicable)
7. Stack-nav at bottom
```

Optional sections (use sparingly when relevant):
- Why this PR exists (when it's not obvious from the title — e.g. PR #69's SSL fix)
- Cutover-day runbook (when there's a manual op tied to the PR)

## Conventions

- Use `<h2>` for top-level sections, `<h3>` only inside `.card`.
- One concept per card. If you find yourself writing 4+ paragraphs in one card, split it.
- Code samples with `<pre><code>...</code></pre>`. For inline file paths use `<code>`.
- Verify badges are scannable — a reviewer looking only at the table column should know the PR's health.
- Keep the page focused on *this* PR. Cross-cutting context belongs in the initiative summary, not duplicated here.

## After writing

1. Open the file locally to confirm it renders (`open docs/pr/{number}-{slug}.html`).
2. Click through every internal link — they should all resolve.
3. Run the governance checklist at `.claude/skills/docs/reference/governance.md`.
4. Commit on the same branch as the PR being documented (or in a follow-up doc PR if the PR has already merged).

## Reference

The canonical example is `docs/pr/66-driver-config.html` (and the rest of the #66–#69 series). When in doubt, copy the structure from there.
