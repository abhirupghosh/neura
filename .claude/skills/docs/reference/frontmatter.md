# Frontmatter Schema (Reference)

Every doc carries typed frontmatter. This drives navigation, search, AI retrieval, freshness checks, and review routing — it isn't decoration.

## Required for every page

```yaml
doc_id: <type>.<slug>              # e.g. feature.payment-link-expiration-v2
title: <human title>
type: feature_spec | adr | runbook | system | capability | how_to | reference | pr_page
status: <see status lifecycle below>
owners:
  - team: <team-handle>            # e.g. payments-platform
  - person: <email>                # optional; team is sufficient
created_at: 2026-MM-DD
last_reviewed_at: 2026-MM-DD
review_due_at: 2026-MM-DD
human_summary: >
  Two-sentence summary in plain language. What is this and why does it matter?
machine_summary: >
  One-sentence summary written for retrieval. Use the entity names that agents will search for.
canonical_url: /docs/<path>.html   # the human surface
markdown_url: /docs/<path>.md      # the agent surface (omit for HTML-only pages like PR pages)
source_commit: <git-sha>           # filled in at build time; OK to leave blank in source
```

## Required for feature specs

In addition to the universal fields:

```yaml
audiences:
  - engineering
  - product
  - security
systems:                           # affected systems (link to system pages)
  - <system-id>
capabilities:                      # affected capabilities (link to capability pages)
  - <capability-id>
related_docs:
  implements:
    - capability.<id>
  depends_on:
    - api.<id>
    - data_model.<id>
    - component.<id>
  governed_by:
    - adr.<number>.<slug>
  tests:
    - testplan.<id>
  runbooks:
    - runbook.<id>
decision_required: >
  One-paragraph statement of what reviewers must approve.
```

## Required for ADRs

```yaml
doc_id: adr.<4-digit-number>.<slug>
type: adr
status: proposed | accepted | rejected | deprecated | superseded
decision_date: 2026-MM-DD
owners:
  - <team-handle>
supersedes:                        # optional
  - adr.<number>.<slug>
superseded_by:                     # optional, set when this ADR is replaced
  - adr.<number>.<slug>
related_features:                  # optional
  - feature.<id>
```

## Required for runbooks

```yaml
doc_id: runbook.<slug>
type: runbook
status: draft | validated | maintained | deprecated | archived
last_validated_at: 2026-MM-DD      # when was this run end-to-end?
last_validated_by: <name>
estimated_duration: 30m            # how long does the procedure take?
destructive: false                 # true if any step modifies prod state irreversibly
```

## Status lifecycle

Different page types have different lifecycles. Use the right one:

```text
Feature spec:
  Draft → In Review → Accepted → Implementing → Shipped → Maintained
                          ↘ Rejected
  Maintained → Deprecated → Superseded → Archived

ADR:
  Proposed → Accepted → Superseded
                ↘ Rejected
                ↘ Deprecated

Runbook:
  Draft → Validated → Maintained
                  ↘ Deprecated → Archived
```

## Relationship vocabulary (typed edges)

Use these verbs for `related_docs` entries — don't invent new ones:

| Verb | From → To | Meaning |
|---|---|---|
| `implements` | feature_spec → capability | The feature delivers the capability |
| `depends_on` | feature_spec / system → api / component / data_model | Hard dependency |
| `governed_by` | feature_spec / system → adr | Decision constrains this work |
| `verified_by` | feature_spec → test_plan | Tests prove the feature works |
| `monitored_by` | feature_spec / system → dashboard | How operations watch this |
| `operated_by` | feature_spec / system → runbook | Procedure for ops |
| `introduces_risk` | feature_spec → risk | Known risk introduced |
| `owns` | system → component | Containment |
| `emits_event` | component → event | Event production |
| `uses_schema` | api / event → data_model | Schema reference |
| `supersedes` | adr → adr | Replaces a prior decision |
| `superseded_by` | adr → adr | Replaced by a later decision |

## doc_id naming convention

`<type>.<slug>` or `<type>.<number>.<slug>` for ADRs.

| Type | Pattern | Example |
|---|---|---|
| feature_spec | `feature.<slug>` | `feature.payment-link-expiration-v2` |
| adr | `adr.<number>.<slug>` | `adr.0042.link-expiration-semantics` |
| runbook | `runbook.<slug>` | `runbook.payment-link-debugging` |
| system | `system.<slug>` | `system.checkout-api` |
| capability | `capability.<slug>` | `capability.link-lifecycle-management` |
| api | `api.<system>.<endpoint>` | `api.checkout.create_link` |
| data_model | `data_model.<slug>` | `data_model.payment_link` |
| pr_page | `pr.<number>` | `pr.66` |

`<slug>` is kebab-case, no leading article ("the"), and matches the file name where applicable.

## When in doubt

If you're not sure which fields apply, copy the closest template from `.claude/skills/docs/templates/` and fill in what makes sense. The governance check at `reference/governance.md` will catch missing required fields.
