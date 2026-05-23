---
doc_id: reference.skills
title: Skill Discovery & Execution
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Skill discovery, loading, registry, execution. Skills are SKILL.md
  packages (in agent-skills) that codify workflows agents can invoke.
machine_summary: Skills subsystem in src/neura/skills/; SkillDiscovery scans ~/.claude/skills
  and .claude/skills; SkillLoader parses SKILL.md; SkillRegistry holds discovered
  SkillDefinitions; SkillExecutor runs them.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
- skills
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.skills
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/reference/skills.md
  html: docs/reference/skills.html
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

# Skills

> **Companion HTML:** [skills.html](skills.html)

Skill discovery and execution. Skills are SKILL.md packages — versioned bundles
(name, description, version, content) that codify workflows agents invoke. The
canonical skill source is the [agent-skills](https://github.com/abhirupghosh/agent-skills)
repo; per-repo skills live in `.claude/skills/`.

## Components

| Component | Source | Purpose |
|---|---|---|
| `SkillDiscovery` | [`skills/discovery.py`][disc] | Walks `~/.claude/skills/`, `~/.agents/skills/`, and `.claude/skills/` to find SKILL.md packages. |
| `SkillLoader` | [`skills/loader.py`][loader] | Parses a SKILL.md package into a `SkillDefinition`. |
| `SkillRegistry` | [`skills/registry.py`][reg] | Holds discovered skills by name. |
| `SkillExecutor` | [`skills/executor.py`][exec] | Invokes a skill with arguments; returns `SkillResult`. |

## Discovery order

1. Repo-local: `.claude/skills/` (closest to the codebase).
2. User-global: `~/.claude/skills/`.
3. Agent-global: `~/.agents/skills/` (Codex symlink target).

Name conflicts: repo-local wins.

## Persisted state

- `skills` — catalog table; see [`encyclopedia.db.skills`](../encyclopedia/db/skills.md).

## Failure modes

- SKILL.md frontmatter invalid — `SkillLoader` raises; discovery skips.
- Skill execution raises — `SkillExecutor` returns `SkillResult(success=False, error=...)`.
- Unknown skill name — `SkillRegistry.get` raises `KeyError`.

[disc]: ../../src/neura/skills/discovery.py
[loader]: ../../src/neura/skills/loader.py
[reg]: ../../src/neura/skills/registry.py
[exec]: ../../src/neura/skills/executor.py

