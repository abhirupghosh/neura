---
name: docs-adr
description: "Use when recording an architectural decision: why a choice was made, what alternatives were considered, what the consequences are. Routes from the docs router."
---

# Architecture Decision Record (ADR)

A short, focused record of *one* architectural decision. ADRs accumulate into a decision log that gives future engineers (and agents) the *why* behind the codebase. They live in `docs/adrs/{number}-{slug}.md` plus `docs/adrs/{number}-{slug}.html`.

## When to write one

Write an ADR when:

- A choice is made between two or more credible alternatives that could each have worked.
- The decision will be hard or expensive to reverse later.
- A future engineer reading the code might reasonably ask "why did we do it this way?"
- A feature spec or PR cites a non-obvious architectural choice.

**Skip** for: implementation details, naming choices, trivial config picks. ADRs are for *decisions that constrain future choices*.

## Steps

1. **Pick the next ADR number.** Look at `docs/adrs/` — find the highest existing number, add 1. Zero-pad to 4 digits (`0042`).
2. **Pick a slug.** 2–4 kebab-case words capturing the decision (`link-expiration-semantics`, `postgres-dialect-routing`).
3. **Copy the template** at `.claude/skills/docs/templates/adr.md` to `docs/adrs/{number}-{slug}.md`.
4. **Fill in the frontmatter.** Required: `doc_id` (`adr.{number}.{slug}`), `type: adr`, `status`, `decision_date`, `owners`, `supersedes` (if applicable), `related_features`. See `.claude/skills/docs/reference/frontmatter.md` for the full schema.
5. **Write the body** following the required-sections list below.
6. **Generate the HTML view** by copying `.claude/skills/docs/templates/adr.html` (a thin wrapper that renders the same content with the standard nav + status badge).
7. **Update related docs:**
   - If this ADR supersedes another, update the superseded ADR's `status` to `superseded` and add a forward link.
   - If this ADR is governed by a feature spec, add it to the spec's `related_docs.governed_by` list.
8. **Add to the ADR index** at `docs/adrs/index.html` (if it exists; otherwise create one following the pattern of `docs/pr/index.html`).
9. **Run the governance checklist** at `.claude/skills/docs/reference/governance.md`.

## Required sections in order

```text
1. Context (the situation that forced a decision; what was true before)
2. Decision (the choice made — one or two sentences)
3. Consequences
   - Positive (what this enables)
   - Negative (what this constrains, costs, or makes harder)
   - Neutral (other notable effects)
4. Alternatives considered (each with a brief reason it was rejected)
5. Related decisions (supersedes, superseded by, conflicts with)
```

Optional:
- Open questions (when the decision is partial or pending follow-up)
- References (RFCs, papers, prior discussions)

## Status lifecycle

```text
Proposed → Accepted → Superseded
              ↘ Rejected
              ↘ Deprecated
```

- **Proposed**: under discussion. May be merged so the discussion is captured, but it isn't binding.
- **Accepted**: the team has agreed. This is now the way.
- **Superseded**: another ADR replaces this one. Add a `supersedes` link in the new ADR and a `superseded_by` link in this one.
- **Rejected**: kept for historical record. Useful for future engineers asking "why don't we do X?"
- **Deprecated**: still in effect but discouraged. Often a step before Superseded.

## Conventions

- **One ADR per decision.** If you find yourself documenting two decisions in one ADR, split it.
- **Keep it short.** Most ADRs are 1–3 pages. If yours is longer, you're probably writing a feature spec instead.
- **Write in the present tense.** "We use Postgres for X" not "We will use Postgres for X." This makes ADRs durable.
- **Don't update the body after acceptance.** If circumstances change, write a new ADR that supersedes this one. Editing accepted ADRs erases history.
- **Include the *why*, not just the *what*.** "We use Postgres" is a decision; "We use Postgres because pgvector + RLS + asyncpg are mature and Railway supports it" is an ADR.

## Reference

The original ADR framing (Michael Nygard, 2011) is the canonical reference; we follow it. The design rationale for our specific format is in `.context/attachments/pasted_text_2026-05-10_02-12-07.txt` (section 8).
