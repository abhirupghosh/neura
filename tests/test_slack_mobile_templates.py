"""Mobile contract tests for Slack message templates.

T-D10 requires every Slack-facing message template to render through
``md_to_slack`` and stay readable on Slack mobile.  Future production cron
templates should replace the representative cron fixtures here or register a
new fixture before shipping.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pytest

from neura.meetings.slack_templates import build_pre_meeting_brief_blocks
from neura.slack.client import SlackClient
from neura.slack.markdown import md_to_slack

BlockKind = Literal["section", "context", "header"]

_MOBILE_LINE_CHARS = 46
_RAW_MARKDOWN_LINK = re.compile(r"\[[^\]]+\]\([^)]+\)")
_LONG_TOKEN = re.compile(r"\S{81,}")


@dataclass(frozen=True)
class TemplateBlock:
    kind: BlockKind
    markdown: str


@dataclass(frozen=True)
class TemplateAction:
    text: str
    value: str = ""
    url: str = ""


@dataclass(frozen=True)
class SlackTemplateContract:
    template_id: str
    phase: str
    blocks: tuple[TemplateBlock, ...]
    preview: str
    max_blocks: int
    max_mobile_lines: int
    actions: tuple[TemplateAction, ...] = ()
    source_refs: tuple[str, ...] = ()
    is_cron_template: bool = False


def _block(kind: BlockKind, markdown: str) -> TemplateBlock:
    return TemplateBlock(kind=kind, markdown=textwrap.dedent(markdown).strip())


def _render_blocks(contract: SlackTemplateContract) -> list[dict[str, Any]]:
    rendered: list[dict[str, Any]] = []
    for block in contract.blocks:
        text = md_to_slack(block.markdown)
        if block.kind == "section":
            rendered.extend(SlackClient._mrkdwn_blocks(text))
        elif block.kind == "context":
            rendered.append(
                {
                    "type": "context",
                    "elements": [{"type": "mrkdwn", "text": text}],
                }
            )
        else:
            plain_text = re.sub(r"[*_~`]", "", text)
            rendered.append({"type": "header", "text": {"type": "plain_text", "text": plain_text}})

    if contract.actions:
        rendered.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": action.text},
                        **({"url": action.url} if action.url else {}),
                        **({"value": action.value} if action.value else {}),
                    }
                    for action in contract.actions
                ],
            }
        )

    return rendered


def _block_texts(blocks: list[dict[str, Any]]) -> list[str]:
    texts: list[str] = []
    for block in blocks:
        if block["type"] == "section":
            texts.append(block["text"]["text"])
        elif block["type"] == "context":
            texts.extend(element["text"] for element in block["elements"])
        elif block["type"] == "header":
            texts.append(block["text"]["text"])
    return texts


def _mobile_line_count(texts: list[str]) -> int:
    lines = 0
    for text in texts:
        for line in text.splitlines() or [""]:
            lines += max(1, math.ceil(len(line) / _MOBILE_LINE_CHARS))
    return lines


def _snapshot(contract: SlackTemplateContract) -> dict[str, Any]:
    blocks = _render_blocks(contract)
    return {
        "id": contract.template_id,
        "phase": contract.phase,
        "preview": contract.preview,
        "block_types": [block["type"] for block in blocks],
        "texts": _block_texts(blocks),
        "actions": [action.text for action in contract.actions],
    }


SLACK_TEMPLATE_CONTRACTS: tuple[SlackTemplateContract, ...] = (
    SlackTemplateContract(
        template_id="slack_message_renderer_start",
        phase="current",
        blocks=(_block("section", "\u23f3 Thinking..."),),
        preview="Thinking...",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/slack/renderer.py::SlackMessageRenderer.start",),
    ),
    SlackTemplateContract(
        template_id="slack_message_renderer_tool_call",
        phase="current",
        blocks=(_block("section", "\U0001f527 **Read**: `src/neura/slack/renderer.py`"),),
        preview="Read: src/neura/slack/renderer.py",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/slack/renderer.py::SlackMessageRenderer.on_tool_call",),
    ),
    SlackTemplateContract(
        template_id="slack_message_renderer_tool_result",
        phase="current",
        blocks=(_block("section", "\U0001f4cb found 3 matches"),),
        preview="found 3 matches",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/slack/renderer.py::SlackMessageRenderer.on_tool_result",),
    ),
    SlackTemplateContract(
        template_id="slack_message_renderer_complete",
        phase="current",
        blocks=(
            _block(
                "section",
                """
                **Answer:** use the existing Slack renderer.

                - Convert markdown before sending.
                - Keep the message short.
                - Link to [full context](https://neura.local/runs/run-1).
                """,
            ),
        ),
        preview="Answer: use the existing Slack renderer.",
        max_blocks=1,
        max_mobile_lines=6,
        source_refs=("src/neura/slack/renderer.py::SlackMessageRenderer.on_complete",),
    ),
    SlackTemplateContract(
        template_id="slack_message_renderer_error",
        phase="current",
        blocks=(_block("section", "\u274c Agent error: session failed"),),
        preview="Agent error: session failed",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/slack/renderer.py::SlackMessageRenderer.on_error",),
    ),
    SlackTemplateContract(
        template_id="slack_chat_harness_unconnected_user",
        phase="current",
        blocks=(
            _block(
                "section",
                """
                I can read this thread, but I cannot answer with user-specific Neura
                context until this Slack user is connected to a Neura account.
                """,
            ),
        ),
        preview="I can read this thread, but I cannot answer with user-specific Neura context.",
        max_blocks=1,
        max_mobile_lines=4,
        source_refs=("src/neura/slack/chat_harness.py::SlackChatHarness.run",),
    ),
    SlackTemplateContract(
        template_id="agent_system_unavailable",
        phase="current",
        blocks=(_block("section", "Agent system not available. Please try again later."),),
        preview="Agent system not available. Please try again later.",
        max_blocks=1,
        max_mobile_lines=2,
        source_refs=(
            "src/neura/flows/slack_mention.py::SlackMentionFlow.execute",
            "src/neura/flows/slack_thread_reply.py::SlackThreadReplyFlow.execute",
        ),
    ),
    SlackTemplateContract(
        template_id="cli_coding_task_start",
        phase="current",
        blocks=(_block("section", "Starting CLI agent session..."),),
        preview="Starting CLI agent session...",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/flows/cli_coding_task.py::CLICodingTaskFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="cli_coding_task_error",
        phase="current",
        blocks=(_block("section", "Failed to start CLI agent: worktree unavailable"),),
        preview="Failed to start CLI agent: worktree unavailable",
        max_blocks=1,
        max_mobile_lines=2,
        source_refs=("src/neura/flows/cli_coding_task.py::CLICodingTaskFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="cli_output_renderer_start",
        phase="current",
        blocks=(_block("section", "Starting codex agent session `session-123`..."),),
        preview="Starting codex agent session session-123...",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/slack/cli_renderer.py::CLIOutputRenderer.start",),
    ),
    SlackTemplateContract(
        template_id="cli_output_renderer_status",
        phase="current",
        blocks=(_block("section", "Agent session `session-123` \u2014 Running"),),
        preview="Agent session session-123 - Running",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/slack/cli_renderer.py::CLIOutputRenderer.on_status_change",),
    ),
    SlackTemplateContract(
        template_id="coding_task_start",
        phase="current",
        blocks=(
            _block(
                "section",
                """
                Starting coding task on `abhirupghosh/neura`...
                Branch: `neura/fix-slack-mobile-tests-1234`
                """,
            ),
        ),
        preview="Starting coding task on abhirupghosh/neura.",
        max_blocks=1,
        max_mobile_lines=3,
        source_refs=("src/neura/flows/coding_task.py::CodingTaskFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="coding_task_failure",
        phase="current",
        blocks=(_block("section", "Coding task failed: pytest failed"),),
        preview="Coding task failed: pytest failed",
        max_blocks=1,
        max_mobile_lines=1,
        source_refs=("src/neura/flows/coding_task.py::CodingTaskFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="coding_task_pr_created",
        phase="current",
        blocks=(
            _block(
                "section",
                """
                PR created:
                <https://gh.local/pr/42|#42 [Neura] Fix Slack templates>
                """,
            ),
        ),
        preview="PR created: #42 [Neura] Fix Slack templates",
        max_blocks=1,
        max_mobile_lines=3,
        source_refs=("src/neura/flows/coding_task.py::CodingTaskFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="merge_cleanup_merged",
        phase="current",
        blocks=(
            _block(
                "section",
                """
                PR merged and cleaned up:
                <https://github.com/abhirupghosh/neura/pull/42|abhirupghosh/neura#42>
                (`neura/branch` -> `main`)
                """,
            ),
        ),
        preview="PR merged and cleaned up: abhirupghosh/neura#42",
        max_blocks=1,
        max_mobile_lines=4,
        source_refs=("src/neura/flows/merge_cleanup.py::MergeCleanupFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="review_response_approved",
        phase="current",
        blocks=(
            _block(
                "section",
                "PR abhirupghosh/neura#42 has been approved by reviewer.",
            ),
        ),
        preview="PR abhirupghosh/neura#42 has been approved.",
        max_blocks=1,
        max_mobile_lines=2,
        source_refs=("src/neura/flows/review_response.py::ReviewResponseFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="review_response_fix_applied",
        phase="current",
        blocks=(
            _block(
                "section",
                "Review round 2 for abhirupghosh/neura#42: fix applied.",
            ),
        ),
        preview="Review round 2 for abhirupghosh/neura#42: fix applied.",
        max_blocks=1,
        max_mobile_lines=2,
        source_refs=("src/neura/flows/review_response.py::ReviewResponseFlow.execute",),
    ),
    SlackTemplateContract(
        template_id="pr_tracker_ci_status",
        phase="current",
        blocks=(
            _block(
                "section",
                """
                :white_check_mark: CI status for **abhirupghosh/neura#42**
                changed: `pending` -> `success`
                """,
            ),
        ),
        preview="CI status changed for abhirupghosh/neura#42.",
        max_blocks=1,
        max_mobile_lines=3,
        source_refs=("src/neura/github/pr_tracker.py::PRTracker._notify_check_change",),
    ),
    SlackTemplateContract(
        template_id="pr_tracker_review",
        phase="current",
        blocks=(_block("section", "**reviewer** approved **abhirupghosh/neura#42**"),),
        preview="reviewer approved abhirupghosh/neura#42.",
        max_blocks=1,
        max_mobile_lines=2,
        source_refs=("src/neura/github/pr_tracker.py::PRTracker._notify_review",),
    ),
    SlackTemplateContract(
        template_id="sub_agent_renderer_flush",
        phase="current",
        blocks=(_block("section", "[backend-testing] Added Slack mobile contract coverage"),),
        preview="backend-testing: Added Slack mobile contract coverage",
        max_blocks=1,
        max_mobile_lines=2,
        source_refs=("src/neura/slack/sub_agent_renderer.py::SubAgentRenderer._flush_batch",),
    ),
    SlackTemplateContract(
        template_id="pre_meeting_brief",
        phase="representative-cron",
        blocks=(
            _block("header", "10:00 AM - Priya from Acme"),
            _block("context", ":calendar: 30 min - Zoom - Sapna G also attending"),
            _block(
                "section",
                """
                **Try opening with:** "Quick follow-up on the Oct 4 demo before we dive in?"

                **Know this:**
                - Open ask: Acme wants pricing for 50 seats
                - Last touchpoint Oct 19: Slack thread, Sapna led
                - Recent Acme news: Series B round posted
                """,
            ),
            _block(
                "context",
                ":speech_balloon: <slack://channel?team=T0&id=C0|Last Oct 19 thread> - :linear: <https://linear.app/sai/issue/NEURA-419|NEURA-419>",
            ),
        ),
        preview='Try opening with: "Quick follow-up on the Oct 4 demo before we dive in?"',
        max_blocks=7,
        max_mobile_lines=14,
        actions=(
            TemplateAction("Open full brief", url="https://neura.local/meetings/m-abc"),
            TemplateAction("Snooze briefs", value="snooze_acme"),
        ),
        is_cron_template=True,
    ),
    SlackTemplateContract(
        template_id="outlook_email_digest",
        phase="representative-cron",
        blocks=(
            _block("header", "Today's email digest - 12 unread, 3 prioritized"),
            _block("context", ":email: Prioritized for engineering follow-up"),
            _block(
                "section",
                """
                **High priority**
                - Priya at Acme, 8:42 AM: needs pricing answer today
                - GitHub, 8:10 AM: PR review requested on NEURA-419
                - Sapna, 7:55 AM: confirm customer kickoff owner
                """,
            ),
            _block(
                "section",
                """
                **FYI**
                - Weekly vendor newsletter skipped
                - Linear digest has no blocking items
                - Benefits reminder due Friday
                """,
            ),
        ),
        preview="Today's email digest: 12 unread, 3 prioritized.",
        max_blocks=7,
        max_mobile_lines=16,
        actions=(
            TemplateAction("Open inbox", url="https://neura.local/inbox"),
            TemplateAction("Adjust priorities", value="adjust_priorities"),
            TemplateAction("Pause for today", value="pause_digest_today"),
        ),
        is_cron_template=True,
    ),
    SlackTemplateContract(
        template_id="comms_monitor_alert",
        phase="representative-cron",
        blocks=(
            _block(
                "section",
                """
                **Priya from Acme has waited 2h 14m.**
                > Can you confirm whether pricing covers 50 seats?
                """,
            ),
            _block(
                "section",
                """
                **Suggested response:** "Yes - I am confirming with Sapna and will send
                the 50-seat pricing today."
                """,
            ),
        ),
        preview="Priya from Acme has waited 2h 14m.",
        max_blocks=3,
        max_mobile_lines=8,
        actions=(
            TemplateAction("Reply in Slack", url="slack://channel?team=T0&id=D0"),
            TemplateAction("Send suggestion", value="send_suggestion"),
            TemplateAction("Ignore", value="ignore_alert"),
        ),
        is_cron_template=True,
    ),
    SlackTemplateContract(
        template_id="brain_lint_weekly_report",
        phase="representative-cron",
        blocks=(
            _block("header", "Brain lint - 7 findings this week"),
            _block("section", "**Contradictions:** 2 people merges, 1 account owner conflict"),
            _block("section", "**Stale pages:** Acme, Globex, NEURA-419 need refresh"),
            _block("context", "Low-priority weekly report - no action required today"),
        ),
        preview="Brain lint: 7 findings this week.",
        max_blocks=8,
        max_mobile_lines=8,
        actions=(
            TemplateAction("Open admin queue", url="https://neura.local/admin/brain-lint"),
            TemplateAction("Snooze", value="snooze_brain_lint"),
        ),
        is_cron_template=True,
    ),
    SlackTemplateContract(
        template_id="onboarding_day1_ready",
        phase="representative-cron",
        blocks=(_block("section", "**Welcome!** Open your Onboarding Brain when you're ready."),),
        preview="Welcome! Open your Onboarding Brain when you're ready.",
        max_blocks=3,
        max_mobile_lines=3,
        actions=(TemplateAction("Open Onboarding Brain", url="https://neura.local/onboarding"),),
        is_cron_template=True,
    ),
    SlackTemplateContract(
        template_id="onboarding_day7_checkin",
        phase="representative-cron",
        blocks=(
            _block(
                "section",
                "How's it going? Anything you wish your Onboarding Brain had told you on Day 1?",
            ),
        ),
        preview="How's it going? Anything you wish your Onboarding Brain had told you on Day 1?",
        max_blocks=3,
        max_mobile_lines=3,
        actions=(
            TemplateAction("Share feedback", url="https://neura.local/onboarding/feedback"),
            TemplateAction("Not now", value="dismiss_onboarding_checkin"),
        ),
        is_cron_template=True,
    ),
)


EXPECTED_SNAPSHOT_DIGESTS: dict[str, str] = {
    "slack_message_renderer_start": "77a893917f0cce63e325d9575baa631d",
    "slack_message_renderer_tool_call": "e0204b12f58de25d1fc75753db3faae8",
    "slack_message_renderer_tool_result": "ff48868a22977437e22b531e9f3d827b",
    "slack_message_renderer_complete": "9a2391bb05f25849ec668f1827d2cbb2",
    "slack_message_renderer_error": "bb5edcd32e716012aa6c4dcffba9ca86",
    "slack_chat_harness_unconnected_user": "712a32d312b860d021d233c17ae6b3e1",
    "agent_system_unavailable": "cd2de0c1c796e04e3e26137cddc4e9d2",
    "cli_coding_task_start": "9fe3d688ae5b65bf447fbf02b5eda56e",
    "cli_coding_task_error": "95babd7df2414b1f39c0f70c8acebec4",
    "cli_output_renderer_start": "6bbeb4c39743ece3dac7f9a68a47fe55",
    "cli_output_renderer_status": "c91afea23e4f80543233a9503b1620d5",
    "coding_task_start": "0553afac177dc976fc404df0e9e40814",
    "coding_task_failure": "1c8b0f89774b50fbf84851ccb08e9fb6",
    "coding_task_pr_created": "1a5a6b7722ff94e86d38dc8b3ffbe4bf",
    "merge_cleanup_merged": "81e909e63290c419ef38bc990da5caa1",
    "review_response_approved": "11b60f17e45be88c16c8d1d38dbf542f",
    "review_response_fix_applied": "71c9724652cd6df52339abdbc9d718db",
    "pr_tracker_ci_status": "3b5138af9307eb5dfc67d6ab26393bc2",
    "pr_tracker_review": "c93f56e5598479de66b47f77b9eb8d71",
    "sub_agent_renderer_flush": "0ed1c79948b93aa3baf2958351737f9e",
    "pre_meeting_brief": "d50daf3f6aecfffd5a1059709d241bd7",
    "outlook_email_digest": "5604e5b784cc67a8a318c181bcc7b83a",
    "comms_monitor_alert": "bf5733eefbbdc37b37fe9ddd123e9f66",
    "brain_lint_weekly_report": "783586609aaa5c09d1a132d956dbb296",
    "onboarding_day1_ready": "cbf4455eb9d27b46c7aaaa2f27462b1d",
    "onboarding_day7_checkin": "37b7dcc7acb4a3900cae0f2ed33aba3a",
}


@pytest.mark.parametrize("contract", SLACK_TEMPLATE_CONTRACTS, ids=lambda c: c.template_id)
def test_slack_templates_match_mobile_snapshots(contract: SlackTemplateContract) -> None:
    """Snapshot the mobile-relevant shape of every registered template."""
    payload = json.dumps(_snapshot(contract), sort_keys=True, separators=(",", ":")).encode()
    assert (
        hashlib.sha256(payload).hexdigest()[:32] == EXPECTED_SNAPSHOT_DIGESTS[contract.template_id]
    )


@pytest.mark.parametrize("contract", SLACK_TEMPLATE_CONTRACTS, ids=lambda c: c.template_id)
def test_slack_templates_meet_mobile_contract(contract: SlackTemplateContract) -> None:
    """Assert D7/D10 constraints without calling Slack APIs."""
    blocks = _render_blocks(contract)
    texts = _block_texts(blocks)
    rendered_text = "\n".join(texts)

    assert len(contract.preview) < 250
    assert len(blocks) <= contract.max_blocks
    assert _mobile_line_count(texts) <= contract.max_mobile_lines
    assert all(len(text) <= 3000 for text in texts)
    assert all(len(action.text) <= 30 for action in contract.actions)
    assert len(contract.actions) <= 3
    assert "```" not in rendered_text
    assert _RAW_MARKDOWN_LINK.search(rendered_text) is None
    assert "**" not in rendered_text

    long_tokens = [
        token
        for token in _LONG_TOKEN.findall(rendered_text)
        if not (token.startswith("<") and "|" in token and token.endswith(">"))
    ]
    assert long_tokens == []


def test_planned_cron_templates_are_registered_for_mobile_contract() -> None:
    """Keep future org-brain cron surfaces opted into the T-D10 contract."""
    expected_cron_ids = {
        "pre_meeting_brief",
        "outlook_email_digest",
        "comms_monitor_alert",
        "brain_lint_weekly_report",
        "onboarding_day1_ready",
        "onboarding_day7_checkin",
    }
    registered = {
        contract.template_id for contract in SLACK_TEMPLATE_CONTRACTS if contract.is_cron_template
    }
    assert registered == expected_cron_ids


def test_actual_pre_meeting_brief_template_meets_mobile_contract() -> None:
    """Pin the production Phase 3 builder, not just the representative fixture."""
    blocks = build_pre_meeting_brief_blocks(
        {
            "title": "Identity resolver ship review starts soon",
            "context": ":calendar: 30 min - Zoom - Sapna G also attending",
            "opener": "Quick follow-up on the identity resolver ship path?",
            "bullets": [
                "Sapna owns the identity resolver follow-through",
                "The open ask is a Friday ship checkpoint",
                "Linear write-back stays draft until approved",
            ],
            "source_links": ":page_facing_up: Notion notes - :speech_balloon: Slack canvas",
            "meeting_url": "https://neura.local/meetings/phase3-identity-resolver",
        }
    )
    texts = _block_texts(blocks)
    rendered_text = "\n".join(texts)
    section_text = blocks[2]["text"]["text"]
    actions = blocks[-1]["elements"]

    assert [block["type"] for block in blocks] == [
        "header",
        "context",
        "section",
        "context",
        "actions",
    ]
    assert len(blocks) == 5
    assert _mobile_line_count(texts) <= 14
    assert "*Try opening with:*" in rendered_text
    assert "*Know this:*" in rendered_text
    assert sum(1 for line in section_text.splitlines() if line.startswith("- ")) == 3
    assert actions[0]["text"]["text"] == "Open brief"
    assert actions[1]["text"]["text"] == "Brief settings"
    assert _RAW_MARKDOWN_LINK.search(rendered_text) is None


def test_current_literal_slack_call_sites_have_contract_entries() -> None:
    """Fail when a new literal Slack template ships without a mobile contract."""
    covered_refs = {ref for contract in SLACK_TEMPLATE_CONTRACTS for ref in contract.source_refs}
    discovered_refs = _discover_literal_slack_template_refs()
    assert discovered_refs <= covered_refs


def _discover_literal_slack_template_refs() -> set[str]:
    roots = (
        Path("src/neura/flows"),
        Path("src/neura/slack"),
        Path("src/neura/github/pr_tracker.py"),
    )
    refs: set[str] = set()
    for root in roots:
        files = [root] if root.is_file() else sorted(root.glob("*.py"))
        for path in files:
            tree = ast.parse(path.read_text(), filename=str(path))
            visitor = _SlackTemplateCallVisitor(path)
            visitor.visit(tree)
            refs.update(visitor.refs)
    return refs


class _SlackTemplateCallVisitor(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.stack: list[str] = []
        self.refs: set[str] = set()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        call_name = _call_name(node.func)
        if call_name in {"post_message", "update_message"}:
            text_node = _keyword_value(node, "text")
        elif call_name == "_safe_slack_post":
            text_node = node.args[2] if len(node.args) >= 3 else None
        else:
            text_node = None

        if isinstance(text_node, ast.Constant | ast.JoinedStr):
            self.refs.add(f"{self.path}::{'.'.join(self.stack)}")

        self.generic_visit(node)


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _keyword_value(node: ast.Call, keyword: str) -> ast.AST | None:
    for item in node.keywords:
        if item.arg == keyword:
            return item.value
    return None
