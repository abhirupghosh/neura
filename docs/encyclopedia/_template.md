---
doc_id: encyclopedia.template
title: Encyclopedia Doc Template
section: encyclopedia
type: concept
doc_kind: encyclopedia_concept
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Encyclopedia template \u2014 definition-list style with one H2 per concept, source-path citations, governing ADR refs."
machine_summary: Encyclopedia template enforcing one H2 per concept, source links in reference form, governing ADR citations, failure modes section.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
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
  md: docs/encyclopedia/_template.md
  html: docs/encyclopedia/_template.html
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

# {{Area}} — Glossary

> **Companion HTML:** [_template.html](_template.html)
>
> Encyclopedia files are reference, not narrative. One H2 per concept.
> Definition-list style. Every entry links to implementing source paths.

## TL;DR

The shape of this area in one paragraph. Where the code lives, what governs
its design, the canonical entry point.

## Concept A

What it is. Where it lives ([`src/neura/…/foo.py`][1]). Governing ADR
(per [ADR-NNNN](../decisions/NNNN-…)). Common confusions / aliases.

## Concept B

…

## Failure modes

Common ways code in this area breaks at runtime. One bullet per failure.

## References

- [Architecture overview](../architecture/…)
- [Decisions](../decisions/…)

[1]: ../../src/neura/…

