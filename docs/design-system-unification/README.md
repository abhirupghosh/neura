---
doc_id: design-system-unification.readme
title: Design system unification (staging)
section: design-system-unification
type: reference
doc_kind: directory_readme
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-06'
last_updated: '2026-08-06'
last_reviewed_at: '2026-08-06'
review_due_at: '2026-11-04'
review_cadence: 90d
human_summary: Router for the staging area that holds design language copied from neura-frontend and
  neura-website before it lands in frontend/.
machine_summary: 'Index of docs/design-system-unification: INVENTORY.md (catalog, candidates, risks, import
  order), vendored from-frontend/ and from-website/ copies, and assets/ (fonts, wordmarks, grain, pixelboard,
  frieze) not yet wired into the app.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- design-system
- frontend
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - design-system-unification.inventory
  - projects.029-deployment-plane.vision-pipelines
disclosure_group: project
source_paths:
  md: docs/design-system-unification/README.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-08-06'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# Design system unification (staging)

Staging area for org design language pulled from **neura-frontend** and **neura-website** before code lands in `frontend/`.

- **[INVENTORY.md](./INVENTORY.md)** — catalog, candidates, risks, import order  
- **from-frontend/** — DESIGN.md, MOTION.md, tokens, globals, components.json  
- **from-website/** — marketing tokens, neuron grammar, styles  
- **assets/** — fonts (Ronzino), wordmarks, grain, pixelboard, frieze (not yet wired into the app)

Pipeline UI direction: `docs/projects/029-deployment-plane/mockups/pipelines.html`
