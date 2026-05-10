---
doc_id: runbook.{{slug}}
title: {{Procedure name}}
type: runbook
status: draft
owners:
  - team: {{team-handle}}
created_at: {{YYYY-MM-DD}}
last_reviewed_at: {{YYYY-MM-DD}}
review_due_at: {{YYYY-MM-DD + 90 days}}
last_validated_at: {{YYYY-MM-DD or null}}
last_validated_by: {{name or null}}
estimated_duration: 30m
destructive: false
canonical_url: /docs/{{slug}}-runbook.html
markdown_url: /docs/{{slug}}-runbook.md
human_summary: >
  Two-sentence summary of what this runbook does and when to run it.
machine_summary: >
  One-sentence retrieval-friendly summary.
related_docs:
  governed_by:
    # - adr.NNNN.slug
  related_features:
    # - feature.slug
---

# {{Procedure name}}

> {{Same two-sentence summary as `human_summary`.}}

## Prerequisites

- [ ] {{Credential or access — e.g. Railway CLI logged in, GitHub admin on the repo}}
- [ ] {{Tool installed — e.g. `uv`, `bun`, `psql`}}
- [ ] {{Knowledge prereq — e.g. familiarity with Better Auth migrations}}
- [ ] {{Pre-cutover sanity check — e.g. backup confirmed within last 24h}}

## Procedure

### 1. {{First action}}

```bash
{{exact command}}
```

**Expected output:**

```text
{{What you should see. If you see something else, jump to Troubleshooting.}}
```

**Time:** {{~10s}}

### 2. {{Second action}}

```bash
{{exact command}}
```

**Expected output:**

```text
{{...}}
```

**Time:** {{~30s}}

<!-- Continue numbered steps. One action per step. -->

### N. {{Final action}}

```bash
{{exact command}}
```

## Verification

How to confirm the procedure succeeded:

```bash
{{verification command}}
```

You should see {{specific output}}. If anything else, see Troubleshooting.

Additional checks:
- {{Dashboard URL — what metric should look like}}
- {{Log query — what should NOT appear}}

## Rollback

> ⚠️ **{{If this procedure is destructive, prominent warning here.}}**

If any step fails, follow these steps to roll back:

### From step 1

{{Roll back instruction}}

### From step 2

{{Roll back instruction}}

If rollback fails: {{escalation path — paging name, Slack channel}}.

## Troubleshooting

### Symptom: {{specific error message or behavior}}

**Cause:** {{root cause}}
**Fix:** {{exact recovery steps}}

### Symptom: {{another}}

**Cause:** {{...}}
**Fix:** {{...}}

## Related docs

- ADR: {{adr.id}} — {{title}}
- Feature spec: {{feature.id}} — {{title}}
- Dashboard: {{URL}}
- Alert: {{name}}
