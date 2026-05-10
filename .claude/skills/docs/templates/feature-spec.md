---
doc_id: feature.{{slug}}
title: {{Feature Title}}
type: feature_spec
status: draft
owners:
  - team: {{team-handle}}
audiences:
  - engineering
  - product
created_at: {{YYYY-MM-DD}}
last_reviewed_at: {{YYYY-MM-DD}}
review_due_at: {{YYYY-MM-DD + 90 days}}
canonical_url: /docs/features/{{slug}}.html
markdown_url: /docs/features/{{slug}}.md
human_summary: >
  Two-sentence plain-language summary. What is this and why does it matter?
machine_summary: >
  One-sentence summary written for retrieval. Use entity names agents will search for.
decision_required: >
  One-paragraph statement of what reviewers must approve.
systems:
  - {{system-id}}
capabilities:
  - {{capability-id}}
related_docs:
  implements:
    - capability.{{id}}
  depends_on:
    - api.{{id}}
    - data_model.{{id}}
  governed_by:
    - adr.{{number}}.{{slug}}
  verified_by:
    - testplan.{{slug}}
  operated_by:
    - runbook.{{slug}}
---

# Feature Spec: {{Feature Title}}

> {{Same two-sentence summary as `human_summary` above.}}

## Decision required

{{What reviewers must approve. Specific question, not "approve this spec".}}

## Problem and user need

{{Why does this need to exist? Who is affected and how?}}

## Current behavior

{{What happens today. Be precise — quote actual error messages, click paths, API signatures.}}

## Proposed behavior

{{What will happen instead. Same level of precision.}}

## Affected capabilities

- `capability.{{id}}` — {{one-line impact}}

## Affected systems and components

| System | Component | Impact |
|---|---|---|
| `system.{{id}}` | `component.{{id}}` | {{What changes}} |

## API and data model changes

```text
{{Specific API signatures before and after. JSON schema diffs. Database column changes.}}
```

If no changes: **None — _reason_.**

## Architecture diagrams

```mermaid
{{C4 context or container diagram. Source must be in Markdown so agents can read it.}}
```

If no diagram: **Not needed — _reason_.**

## Alternatives considered

1. **{{Alternative name}}** — {{why rejected}}
2. **{{Alternative name}}** — {{why rejected}}

## Risks and mitigations

| Risk | Severity | Likelihood | Mitigation |
|---|---|---|---|
| {{Risk}} | {{High/Med/Low}} | {{High/Med/Low}} | {{How we handle it}} |

## Rollout and migration plan

{{Phased rollout. Feature flags. Migration steps. Timeline.}}

### Rollback plan

{{How to undo if something breaks. Specific commands or env-var flips.}}

## Test plan

- {{Unit tests}}
- {{Integration tests}}
- {{E2E or manual smoke}}

## Observability and operations

- {{Dashboard URL}}
- {{Alert names}}
- {{Logged events}}

## Security and privacy review

{{Data classification. Auth implications. Compliance notes.}}

If none: **None — _reason_.**

## Open questions

- [ ] {{Question 1}}
- [ ] {{Question 2}}

## Reviewer prompts

### Architecture reviewer

- {{Specific question}}
- {{Specific question}}

### API reviewer

- {{Specific question}}

### Security reviewer

- {{Specific question}}

### Operations reviewer

- {{Specific question}}

## Related ADRs, runbooks, tickets, PRs

- ADR: {{adr.id}} — {{title}}
- Runbook: {{runbook.id}} — {{title}}
- Linear: {{TICKET-ID}}
- PRs: {{#NN}}, {{#NN}}

## Appendix

{{Detailed evidence, raw data, prior art. Optional — keep above-the-fold content focused.}}
