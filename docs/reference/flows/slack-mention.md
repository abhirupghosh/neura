---
doc_id: reference.flows.slack-mention
title: Slack Mention Flow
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
human_summary: SlackMentionFlow — handles @Neura mentions in channels with a streaming
  agent that posts back into the same thread.
machine_summary: SlackMentionFlow in src/neura/flows/slack_mention.py; consumes Slack
  `app_mention` events; streams agent output back via Slack chat.update.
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
  - reference.flows.slack-thread-reply
  - api.slack-oauth
  - reference.mcp.consumed-slack
disclosure_group: reference
source_paths:
  md: docs/reference/flows/slack-mention.md
  html: docs/reference/flows/slack-mention.html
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

# Slack Mention Flow

> **Companion HTML:** [slack_mention.html](slack_mention.html)

`SlackMentionFlow` lives in [`src/neura/flows/slack_mention.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

A Slack `app_mention` event (the bot is @-mentioned in a channel or thread).

## Inputs

`NormalizedEvent` with `channel_id`, `thread_ts`, `user_id`, `text`, workspace coordinates.

## Steps

1. Lookup the user's bound Slack workspace + permissions.
2. Build the agent prompt from `text` (stripping the mention) plus a small slice of thread history.
3. Post a placeholder message via `chat.postMessage` and remember the `ts`.
4. Run the streaming agent.
5. On each token batch, call `chat.update` with the accumulated text rendered through `md_to_slack`.
6. On finalize, write the final formatted message + any artifact references.
7. Return `FlowResult` with `outputs.message_ts`.

## Outputs

`FlowResult` with `outputs.message_ts`, `outputs.session_id`. Slack message reflects the streamed output.

## Failure modes

- Slack rate limit — backoff + retry; if persistent, fail flow with last-update preserved.
- Agent failure — final message updated to a short error summary.
- Bot lacks channel access — flow returns failure; ops user must reinstall the bot in that channel.

## Related

- [Slack thread reply](slack-thread-reply.md)
- [Slack OAuth API](../../api/slack-oauth.md)

[src]: ../../../src/neura/flows/slack_mention.py

