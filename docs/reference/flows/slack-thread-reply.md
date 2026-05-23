---
doc_id: reference.flows.slack-thread-reply
title: Slack Thread Reply Flow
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
human_summary: SlackThreadReplyFlow — handles replies in threads where Neura already
  participated, without re-mentioning the bot.
machine_summary: SlackThreadReplyFlow in src/neura/flows/slack_thread_reply.py; filters
  Slack message events to threads with a prior bot message; runs the streaming agent
  in continuation mode.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
- slack-integration
- agents
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.slack-mention
disclosure_group: reference
source_paths:
  md: docs/reference/flows/slack-thread-reply.md
  html: docs/reference/flows/slack-thread-reply.html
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

# Slack Thread Reply Flow

> **Companion HTML:** [slack_thread_reply.html](slack_thread_reply.html)

`SlackThreadReplyFlow` lives in [`src/neura/flows/slack_thread_reply.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

A Slack `message` event whose `thread_ts` indicates a thread where the bot previously participated (so users can keep talking without re-mentioning the bot).

## Inputs

`NormalizedEvent` with thread coordinates + the new user message.

## Steps

1. Filter: skip if the thread does not contain a prior bot message.
2. Load the thread context (recent N messages).
3. Build the agent prompt with the conversation as history + the new message as user turn.
4. Stream-update a placeholder reply via `chat.postMessage` + `chat.update`.
5. Return `FlowResult` similar to slack_mention.

## Outputs

`FlowResult` with `outputs.message_ts`.

## Failure modes

- Same as slack_mention plus: false-positive trigger (thread lacks bot history) is filtered upstream.

## Related

- [Slack mention flow](slack-mention.md)

[src]: ../../../src/neura/flows/slack_thread_reply.py

