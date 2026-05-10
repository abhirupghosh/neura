---
doc_id: adr.{{NNNN}}.{{slug}}
title: {{Decision title}}
type: adr
status: proposed
decision_date: {{YYYY-MM-DD}}
owners:
  - {{team-handle}}
created_at: {{YYYY-MM-DD}}
last_reviewed_at: {{YYYY-MM-DD}}
review_due_at: {{YYYY-MM-DD + 90 days}}
canonical_url: /docs/adrs/{{NNNN}}-{{slug}}.html
markdown_url: /docs/adrs/{{NNNN}}-{{slug}}.md
human_summary: >
  Two-sentence plain-language summary of the decision and why it matters.
machine_summary: >
  One-sentence summary using entity names for retrieval.
supersedes:
  # - adr.NNNN.slug
related_features:
  # - feature.slug
---

# ADR-{{NNNN}}: {{Decision title}}

> {{Same two-sentence summary as `human_summary`.}}

**Status:** Proposed
**Decision date:** {{YYYY-MM-DD}}
**Owners:** {{team}}

## Context

{{The situation that forced a decision. What was true before? What pressures led to needing a choice?
Write in past or present tense. Be specific — name actual systems, code paths, error rates.}}

## Decision

{{The choice made — one or two sentences. Present tense: "We use X" not "We will use X".}}

## Consequences

### Positive

- {{What this enables that wasn't possible before.}}
- {{What this makes easier.}}

### Negative

- {{What this constrains, costs, or makes harder.}}
- {{What clients or downstream systems have to do differently.}}

### Neutral

- {{Other notable effects that aren't strictly positive or negative.}}

## Alternatives considered

### Alternative 1: {{Name}}

{{One paragraph describing the alternative.}}

**Rejected because:** {{One-sentence reason.}}

### Alternative 2: {{Name}}

{{One paragraph.}}

**Rejected because:** {{One-sentence reason.}}

## Related decisions

- **Supersedes:** {{adr.NNNN.slug}} — {{title}}, if any.
- **Superseded by:** {{adr.NNNN.slug}}, if any (filled in when this ADR is replaced).
- **Conflicts with:** {{adr.NNNN.slug}}, if any.
- **Related:** {{Other ADRs that touch the same area but don't supersede.}}

## References

- {{Link to the discussion that produced this decision (Slack, Linear, RFC).}}
- {{External references — RFCs, papers, prior art.}}
