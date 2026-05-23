---
doc_id: api.template
title: API Reference Doc Template
section: api
type: api-route
doc_kind: api_reference
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "API-reference template \u2014 mount table, routes table (method/path/auth/source), schemas, example, failure modes, governing ADRs."
machine_summary: 'API reference template with sections: mount table, routes table with auth posture, Pydantic schemas, curl example, failure modes.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
- api
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: overview
source_paths:
  md: docs/api/_template.md
  html: docs/api/_template.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---

# {{Router}} — API Reference

> **Companion HTML:** [_template.html](_template.html)
>
> API reference docs document one router or one cluster of related routes.
> Each route gets method + path + auth posture + source link, followed by
> request/response schemas and a short example.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/…` |
| Source | [`src/neura/server/api_…py`][1] |
| Auth | bearer / session / webhook-hmac |
| Audience | engineer / agent / public |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `GET` | `/api/…` | bearer | [`function_name`][2] |
| `POST` | `/api/…` | bearer | … |

## Schemas

```python
class FooIn(BaseModel):
    name: str
```

```python
class FooOut(BaseModel):
    id: UUID
    name: str
```

## Example

```bash
curl -X POST https://api.neura.abhirupghosh.com/api/… \
  -H 'authorization: Bearer …' \
  -d '{"name": "test"}'
```

## Failure modes

- `401` — bearer missing or invalid
- `403` — bearer present but lacks scope
- `422` — request body fails validation

## Governing decisions

- [ADR-NNNN](../decisions/NNNN-…)

[1]: ../../src/neura/server/api_…py
[2]: ../../src/neura/server/api_…py#L…

