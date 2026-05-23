---
doc_id: encyclopedia.db.skills
title: '`skills` Table'
section: encyclopedia
type: schema-table
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Skill registry — discovered skills (SKILL.md packages) with name, version,
  owner.
machine_summary: Migration 001 creates skills; populated by the skill loader at startup
  from .claude/skills/ + ~/.claude/skills/.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- agents
- skills
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.skills
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/skills.md
  html: docs/encyclopedia/db/skills.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---

# `skills` table

> **Companion HTML:** [skills.html](skills.html)

Skill registry. One row per discovered SKILL.md package; metadata is read at session start so agents can plan with awareness of available skills.

## Source of truth

- Migration: [`001_initial_schema.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `name` | STRING PK |
| `version` | STRING |
| `description` | TEXT |
| `source / path` | STRING |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `PK on `name``

## RLS posture

Global registry.

## Governing decisions

- (none recorded yet)

## Related

- [Skills reference](../../reference/skills.md)

[mig]: ../../../src/neura/db/migrations/versions/001_initial_schema.py

