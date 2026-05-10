---
name: docs-feature-spec
description: "Use when writing a feature spec — a proposal for a new capability, behavior change, or significant system modification. Generates both the human HTML page and the agent Markdown export. Routes from the docs router."
---

# Feature Spec

The most important page type. A feature spec is the contract between proposer and reviewers: what's changing, why, what could go wrong, how it rolls back. Lives in `docs/features/{slug}.html` plus `docs/features/{slug}.md` (agent surface) plus `docs/features/{slug}.context.json` (retrieval surface).

## When to write one

Write a feature spec when:

- You're proposing a behavior change that affects users, agents, or external systems.
- Multiple reviewers need to align on the design before implementation starts.
- The implementation will span multiple PRs, repos, or services.
- The change introduces or modifies a public API, schema, or event.

**Skip** for: bug fixes, refactors that don't change behavior, internal-only optimizations.

## Steps

1. **Copy the templates:**
   - `.claude/skills/docs/templates/feature-spec.html` → `docs/features/{slug}.html`
   - `.claude/skills/docs/templates/feature-spec.md` → `docs/features/{slug}.md`
2. **Fill in the frontmatter** (in the Markdown file). See `.claude/skills/docs/reference/frontmatter.md` for the full schema. At minimum: `doc_id`, `title`, `type: feature_spec`, `status: draft`, `owner`, `created_at`, `last_reviewed_at`, `review_due_at`, `human_summary`, `machine_summary`, `decision_required`, `related_docs`.
3. **Mirror the metadata into the HTML hero.** Title, subtitle, status pill, owner card, decision-needed callout, freshness card.
4. **Write the body** following the required-sections list below. Keep each section honest about what's known vs. unknown — open questions go in the Open Questions section, not as fudged claims elsewhere.
5. **Generate the agent context pack.** See `.claude/skills/docs/reference/agent-context-pack.md`. Output `docs/features/{slug}.context.json` alongside the .html and .md.
6. **Link both ways:**
   - Update `docs/index.html` to surface the new feature under "Initiatives" (if it warrants a hub card) or under a "Feature specs" section.
   - Add cross-links to/from any ADR, runbook, system page the feature touches.
7. **Run the governance checklist** at `.claude/skills/docs/reference/governance.md`.

## Required sections in order

Feature spec body (HTML + Markdown both):

```text
1. Summary (1–3 sentences — the 30-second read)
2. Decision required (what reviewers must approve)
3. Problem and user need
4. Current behavior
5. Proposed behavior
6. Affected capabilities
7. Affected systems and components
8. API and data model changes
9. Architecture diagrams (C4 context + container at minimum; component for complex)
10. Alternatives considered
11. Risks and mitigations
12. Rollout and migration plan (with rollback plan as a sub-section)
13. Test plan
14. Observability and operations
15. Security and privacy review
16. Open questions
17. Related ADRs, runbooks, tickets, PRs
18. Appendix (optional, hidden behind <details> in HTML)
```

If a section doesn't apply, write **"None — _reason_."** Don't omit the heading. Reviewers expect to find every required section.

## Three human reading modes

The HTML page must support all three:

| Mode | Who | What they see |
|---|---|---|
| **Skim** (~30s) | Triagers, EMs, anyone deciding "should I care?" | Hero, Summary, Decision required, Affected systems |
| **Review** (~3 min) | Approvers, code reviewers | + Risks, Alternatives, Rollout, Test plan |
| **Deep dive** (~15+ min) | Implementers, debuggers, on-call | + APIs, data models, code paths, runbooks, appendices |

Use `<details>` blocks in HTML to defer Deep-dive content. The Markdown export keeps everything inline (agents don't need progressive disclosure — they retrieve by section).

## Required reviewer prompts

Every feature spec generates explicit reviewer questions in a "Review prompts" section. Pattern:

```html
<section aria-labelledby="review-prompts">
  <h2 id="review-prompts">Reviewer prompts</h2>

  <h3>Architecture reviewer</h3>
  <ul>
    <li>Does this introduce a new coupling between X and Y?</li>
    <li>Is the rollback path safe if {edge case}?</li>
  </ul>

  <h3>API reviewer</h3>
  <ul>
    <li>Are the new fields backward compatible?</li>
    <li>Do clients need a migration period?</li>
  </ul>

  <h3>Security reviewer</h3>
  <ul>...</ul>

  <h3>Operations reviewer</h3>
  <ul>...</ul>
</section>
```

These prompts are not optional — they direct reviewers to the highest-value thinking instead of letting them skim.

## Status lifecycle

```text
Draft → In Review → Accepted → Implementing → Shipped → Maintained
                          ↘ Rejected
Maintained → Deprecated → Superseded → Archived
```

Update the `status` field in frontmatter and the status pill in HTML at every transition. When a feature is Shipped, link the merged PRs from the "Related" section.

## Reference

The full design rationale lives in `.context/attachments/pasted_text_2026-05-10_02-12-07.txt` (sections 6 and 17). Read it only if you're proposing a structural change to how feature specs work.
