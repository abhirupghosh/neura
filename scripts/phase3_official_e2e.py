#!/usr/bin/env python3
"""Official Phase 3 Meeting Intelligence E2E harness.

The default mode is a non-network preflight. Set ``--live`` to execute the
credentialed Microsoft Graph -> Neura -> Slack -> Notion -> Linear flow.
Secrets are never written to the result artifact.

**The live run needs an identity that already holds admin in ``users``.**
Flows 3.1-3.4 call ``POST /api/proxy/admin/seed-test-data`` and
``POST /api/admin/cron/{name}/run-now``, and the backend reads the stored
``users.role`` for those gates — the ``X-User-Role`` header this script used
to send is ignored. A per-run ephemeral identity is therefore always a
viewer. Set ``NEURA_PHASE3_E2E_USER_ID`` and ``NEURA_PHASE3_E2E_USER_EMAIL``
to a stable row that an operator granted admin once:

    INSERT INTO users (id, email, name, password_hash, role, is_active)
    VALUES ('e2e-admin', 'e2e-admin@abhirupghosh.com', 'Phase 3 E2E', '!', 'admin', true)
    ON CONFLICT (email) DO UPDATE SET role = 'admin', is_active = true;

Leaving them unset still exercises the non-admin flows; the admin steps
return 403.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

DEFAULT_TENANT_ID = "platform"
RESULT_FILENAME = "phase3-official-e2e-result.json"
LOCAL_SLACK_PREVIEW_URL = "local://slack-mobile-contract"
FROM_NEURA_LINEAR_LABEL_NAME = "from-neura"
SLACK_MOBILE_LINE_CHARS = 46
SLACK_MOBILE_MAX_LINES = 14
SLACK_MOBILE_LINE_HEIGHT_PX = 54
SLACK_MOBILE_MAX_HEIGHT_PX = 852

REQUIRED_ENV = {
    "neura": (
        "NEURA_PHASE3_E2E_BACKEND_URL",
        "NEURA_PHASE3_E2E_FRONTEND_URL",
        "API_AUTH_TOKEN",
    ),
    "outlook_graph": (
        "OUTLOOK_GRAPH_ACCESS_TOKEN",
        "OUTLOOK_E2E_USER_ID",
        "NEURA_PHASE3_E2E_ATTENDEE_EMAIL",
    ),
    "slack": (
        "SLACK_BOT_TOKEN",
        "NEURA_PHASE3_E2E_SLACK_CHANNEL",
    ),
    "notion": ("NOTION_INSTALLATION_ACCESS_TOKEN", "NOTION_E2E_PARENT_PAGE_ID"),
    "linear": ("LINEAR_API_KEY", "LINEAR_TEAM_ID"),
}


@dataclass(frozen=True)
class Phase3Config:
    backend_url: str
    frontend_url: str
    api_auth_token: str
    identity_signing_key: str
    user_id: str
    user_email: str
    graph_token: str
    outlook_user_id: str
    attendee_email: str
    slack_bot_token: str
    slack_channel: str
    slack_preview_url: str
    notion_token: str
    notion_parent_page_id: str
    linear_api_key: str
    linear_team_id: str
    tenant_id: str = DEFAULT_TENANT_ID
    run_id: str = ""
    meeting_id: str = ""

    @classmethod
    def from_env(cls, env: dict[str, str], *, run_id: str) -> Phase3Config:
        safe_run_id = "".join(ch if ch.isalnum() else "-" for ch in run_id.lower()).strip("-")
        user_id = env.get("NEURA_PHASE3_E2E_USER_ID") or _bounded_e2e_user_id(safe_run_id)
        user_email = (
            env.get("NEURA_PHASE3_E2E_USER_EMAIL") or f"codex-e2e-{safe_run_id}@abhirupghosh.com"
        )
        return cls(
            backend_url=env["NEURA_PHASE3_E2E_BACKEND_URL"].rstrip("/"),
            frontend_url=env["NEURA_PHASE3_E2E_FRONTEND_URL"].rstrip("/"),
            api_auth_token=env["API_AUTH_TOKEN"],
            # Same fallback the backend and the dashboard proxy use.
            identity_signing_key=env.get("PROXY_IDENTITY_SIGNING_KEY") or env["API_AUTH_TOKEN"],
            user_id=user_id,
            user_email=user_email,
            graph_token=env["OUTLOOK_GRAPH_ACCESS_TOKEN"],
            outlook_user_id=env["OUTLOOK_E2E_USER_ID"],
            attendee_email=env["NEURA_PHASE3_E2E_ATTENDEE_EMAIL"],
            slack_bot_token=env["SLACK_BOT_TOKEN"],
            slack_channel=env["NEURA_PHASE3_E2E_SLACK_CHANNEL"],
            slack_preview_url=env.get("NEURA_PHASE3_E2E_SLACK_PREVIEW_URL")
            or LOCAL_SLACK_PREVIEW_URL,
            notion_token=env["NOTION_INSTALLATION_ACCESS_TOKEN"],
            notion_parent_page_id=env["NOTION_E2E_PARENT_PAGE_ID"],
            linear_api_key=env["LINEAR_API_KEY"],
            linear_team_id=env["LINEAR_TEAM_ID"],
            tenant_id=env.get("NEURA_PHASE3_E2E_TENANT_ID", DEFAULT_TENANT_ID),
            run_id=run_id,
            meeting_id=env.get("NEURA_PHASE3_E2E_MEETING_ID", f"phase3-official-{run_id}"),
        )


def missing_env(env: dict[str, str]) -> dict[str, list[str]]:
    missing: dict[str, list[str]] = {}
    for group, names in REQUIRED_ENV.items():
        group_missing = [name for name in names if not env.get(name)]
        if group_missing:
            missing[group] = group_missing
    return missing


def auth_headers(config: Phase3Config) -> dict[str, str]:
    """Build the proxy identity headers for a live run.

    No ``X-User-Role``: the backend ignores it (``users.role`` is the only
    admin authority), so sending it would only suggest this harness can grant
    itself privilege. Admin steps need ``NEURA_PHASE3_E2E_USER_ID`` /
    ``NEURA_PHASE3_E2E_USER_EMAIL`` pointed at a row that already holds admin
    — see the module docstring.
    """
    signature = hmac.new(
        config.identity_signing_key.encode(),
        config.user_id.encode(),
        hashlib.sha256,
    ).hexdigest()
    return {
        "Authorization": f"Bearer {config.api_auth_token}",
        "X-User-Id": config.user_id,
        "X-User-Id-Signature": signature,
        "X-User-Email": config.user_email,
        "X-User-Name": "Codex E2E",
        "X-User-Is-Active": "true",
    }


def _bounded_e2e_user_id(safe_run_id: str) -> str:
    digest = hashlib.sha256(safe_run_id.encode()).hexdigest()[:16]
    return f"codex-e2e-{digest}"


def graph_event_payload(
    *,
    subject: str,
    start_at: datetime,
    attendee_email: str,
) -> dict[str, Any]:
    end_at = start_at + timedelta(minutes=30)
    return {
        "subject": subject,
        "body": {
            "contentType": "text",
            "content": "Neura Phase 3 E2E synthetic calendar event.",
        },
        "start": {"dateTime": start_at.isoformat(), "timeZone": "UTC"},
        "end": {"dateTime": end_at.isoformat(), "timeZone": "UTC"},
        "location": {"displayName": "Zoom"},
        "attendees": [
            {
                "emailAddress": {
                    "address": attendee_email,
                    "name": "Priya Phase3 E2E",
                },
                "type": "required",
            }
        ],
    }


def notion_page_payload(*, parent_page_id: str, title: str, action_text: str) -> dict[str, Any]:
    return {
        "parent": {"page_id": parent_page_id},
        "properties": {
            "title": {
                "title": [
                    {
                        "text": {
                            "content": title,
                        }
                    }
                ]
            }
        },
        "children": [
            {
                "object": "block",
                "type": "paragraph",
                "paragraph": {
                    "rich_text": [
                        {
                            "type": "text",
                            "text": {"content": f"TODO: {action_text}"},
                        }
                    ]
                },
            }
        ],
    }


def validate_pre_meeting_blocks(blocks: list[dict[str, Any]], *, low_data: bool) -> list[str]:
    errors: list[str] = []
    if len(blocks) != 5:
        errors.append(f"expected 5 Slack blocks, got {len(blocks)}")
    section_text = _first_section_text(blocks)
    if "*Try opening with:*" not in section_text:
        errors.append("section block missing '*Try opening with:*'")
    if "*Know this:*" not in section_text:
        errors.append("section block missing '*Know this:*'")
    bullet_count = section_text.count("\n- ")
    expected_bullets = 2 if low_data else 3
    if bullet_count != expected_bullets:
        errors.append(f"expected {expected_bullets} bullets, got {bullet_count}")
    if low_data and "We're still learning about Priya" not in section_text:
        errors.append("low-data brief missing learning disclaimer")
    block_text = _all_block_text(blocks)
    if "Notion" not in block_text and "Slack" not in block_text:
        errors.append("section block missing source-link text")
    return errors


def _all_block_text(blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = block.get("text")
        if isinstance(text, dict):
            parts.append(str(text.get("text") or ""))
        elif isinstance(text, str):
            parts.append(text)
        elements = block.get("elements")
        if isinstance(elements, list):
            for element in elements:
                if isinstance(element, dict):
                    parts.append(str(element.get("text") or ""))
    return "\n".join(parts)


def slack_message_matches(
    messages: list[dict[str, Any]],
    *,
    meeting_id: str,
    after_ts: float,
) -> dict[str, Any] | None:
    for message in messages:
        ts = float(message.get("ts") or 0)
        if ts < after_ts:
            continue
        text = str(message.get("text") or "")
        blocks = message.get("blocks") if isinstance(message.get("blocks"), list) else []
        serialized_blocks = json.dumps(blocks)
        if meeting_id in text or meeting_id in serialized_blocks:
            return message
    return None


async def run_preflight(env: dict[str, str], *, run_dir: Path, run_id: str) -> dict[str, Any]:
    missing = missing_env(env)
    result = {
        "run_id": run_id,
        "status": "ready" if not missing else "blocked",
        "mode": "preflight",
        "missing_env": missing,
        "required_flows": _required_flows(),
        "artifact_dir": str(run_dir),
    }
    _write_result(run_dir, result)
    return result


async def run_live(config: Phase3Config, *, run_dir: Path) -> dict[str, Any]:
    started_at = time.time()
    flow_results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30) as client:
        flow_results.append(await _flow_pre_meeting_brief(client, config, started_at=started_at))
        flow_results.append(await _flow_meeting_action_loop(client, config))
        flow_results.append(
            await _flow_pre_meeting_edge_cases(client, config, started_at=started_at)
        )
    status = "passed" if all(flow["status"] == "passed" for flow in flow_results) else "failed"
    result = {
        "run_id": config.run_id,
        "status": status,
        "mode": "live",
        "flows": flow_results,
        "artifact_dir": str(run_dir),
        "frontend_meeting_url": f"{config.frontend_url}/meetings/{config.meeting_id}",
    }
    _write_result(run_dir, result)
    return result


async def _flow_pre_meeting_brief(
    client: httpx.AsyncClient,
    config: Phase3Config,
    *,
    started_at: float,
) -> dict[str, Any]:
    start_at = datetime.now(UTC) + timedelta(minutes=6)
    subject = f"Neura Phase 3 E2E {config.run_id}"
    graph_payload = graph_event_payload(
        subject=subject,
        start_at=start_at,
        attendee_email=config.attendee_email,
    )
    graph_response = await client.post(
        f"https://graph.microsoft.com/v1.0/users/{config.outlook_user_id}/calendar/events",
        headers={"Authorization": f"Bearer {config.graph_token}"},
        json=graph_payload,
    )
    if graph_response.status_code >= 300:
        return _failed("3.1", "graph_event_create_failed", graph_response)
    seed_response = await client.post(
        f"{config.backend_url}/api/proxy/admin/seed-test-data",
        params={"tenant_id": config.tenant_id},
        headers=auth_headers(config),
        json={
            "scenario": "phase-3-calendar-event",
            "args": {
                "meeting_id": config.meeting_id,
                "calendar_event_id": graph_response.json().get("id"),
                "starts_at": start_at.isoformat(),
                "attendees": [
                    {
                        "id": config.user_id,
                        "user_id": config.user_id,
                        "name": "Priya Phase3 E2E",
                        "email": config.attendee_email,
                        "role": "guest",
                        "slack_channel": config.slack_channel,
                    },
                    {
                        "id": f"{config.user_id}-low-data",
                        "user_id": f"{config.user_id}-low-data",
                        "name": "Priya Low Data E2E",
                        "email": config.attendee_email,
                        "role": "guest",
                        "slack_channel": config.slack_channel,
                    },
                    {
                        "id": f"{config.user_id}-opted-out",
                        "user_id": f"{config.user_id}-opted-out",
                        "name": "Priya Opt Out E2E",
                        "email": config.attendee_email,
                        "role": "guest",
                        "slack_channel": config.slack_channel,
                    },
                ],
            },
        },
    )
    if seed_response.status_code >= 300:
        return _failed("3.1", "calendar_meeting_seed_failed", seed_response)
    materialized = await _wait_for_neura_meeting(client, config=config)
    if materialized is None:
        return {"flow": "3.1", "status": "failed", "reason": "calendar_meeting_not_materialized"}

    cron_response = await client.post(
        f"{config.backend_url}/api/admin/cron/pre-meeting-brief/run-now",
        params={"tenant_id": config.tenant_id},
        headers=auth_headers(config),
        json={
            "args": {
                "meeting_id": config.meeting_id,
                "calendar_event_id": graph_response.json().get("id"),
                "user_id": config.user_id,
                "slack_channel": config.slack_channel,
                "now": datetime.now(UTC).isoformat(),
            }
        },
    )
    if cron_response.status_code >= 300:
        return _failed("3.1", "pre_meeting_cron_failed", cron_response)

    message = await _wait_for_slack_message(
        client,
        config=config,
        meeting_id=config.meeting_id,
        after_ts=started_at,
    )
    if message is None:
        return {"flow": "3.1", "status": "failed", "reason": "slack_dm_not_found"}
    block_errors = validate_pre_meeting_blocks(message.get("blocks") or [], low_data=False)
    if block_errors:
        return {
            "flow": "3.1",
            "status": "failed",
            "reason": "invalid_slack_blocks",
            "errors": block_errors,
        }
    preview = await _verify_mobile_preview(
        client,
        config=config,
        blocks=message.get("blocks") or [],
    )
    if preview["status"] != "passed":
        return {"flow": "3.1", **preview}
    return {
        "flow": "3.1",
        "status": "passed",
        "slack_ts": message.get("ts"),
        "mobile_preview": preview,
    }


async def _flow_meeting_action_loop(
    client: httpx.AsyncClient,
    config: Phase3Config,
) -> dict[str, Any]:
    action_text = "Sapna to ship identity resolver by Friday"
    notion_response = await client.post(
        "https://api.notion.com/v1/pages",
        headers={
            "Authorization": f"Bearer {config.notion_token}",
            "Notion-Version": "2022-06-28",
            "Content-Type": "application/json",
        },
        json=notion_page_payload(
            parent_page_id=config.notion_parent_page_id,
            title=f"Neura Phase 3 E2E {config.run_id}",
            action_text=action_text,
        ),
    )
    if notion_response.status_code >= 300:
        return _failed("3.2", "notion_page_create_failed", notion_response)

    ingest_response = await client.post(
        f"{config.backend_url}/api/admin/cron/meeting-ingest/run-now",
        params={"tenant_id": config.tenant_id},
        headers=auth_headers(config),
        json={
            "args": {
                "meeting_id": config.meeting_id,
                "notion_page_id": notion_response.json().get("id"),
                "minutes": f"TODO: {action_text}",
                "action_text": action_text,
            }
        },
    )
    if ingest_response.status_code >= 300:
        return _failed("3.2", "meeting_ingest_failed", ingest_response)

    meeting_response = await client.get(
        f"{config.backend_url}/api/proxy/meetings/{config.meeting_id}",
        params={"tenant_id": config.tenant_id},
        headers=auth_headers(config),
    )
    if meeting_response.status_code >= 300:
        return _failed("3.2", "meeting_read_failed", meeting_response)
    meeting = meeting_response.json()
    action = _find_action(meeting, action_text)
    if not action:
        return {"flow": "3.2", "status": "failed", "reason": "action_draft_missing"}

    label_id, label_failure = await _linear_label_id(
        client,
        config=config,
        label_name=FROM_NEURA_LINEAR_LABEL_NAME,
    )
    if label_failure is not None:
        return label_failure

    approve_response = await client.post(
        f"{config.backend_url}/api/proxy/meetings/{config.meeting_id}/action-items/{action['id']}/approve",
        params={"tenant_id": config.tenant_id},
        headers=auth_headers(config),
        json={
            "linear_team_id": config.linear_team_id,
            "linear_label_ids": [label_id],
        },
    )
    if approve_response.status_code >= 300:
        return _failed("3.2", "action_approve_failed", approve_response)
    approved = approve_response.json().get("action_item") or {}
    issue = approved.get("linear_issue") if isinstance(approved, dict) else {}
    labels = issue.get("labels") if isinstance(issue, dict) else []
    if "from-neura" not in labels:
        return {"flow": "3.2", "status": "failed", "reason": "linear_from_neura_label_missing"}
    return {
        "flow": "3.2",
        "status": "passed",
        "meeting_url": f"{config.frontend_url}/meetings/{config.meeting_id}",
        "linear_issue": {"identifier": issue.get("identifier"), "url": issue.get("url")},
    }


async def _flow_pre_meeting_edge_cases(
    client: httpx.AsyncClient,
    config: Phase3Config,
    *,
    started_at: float,
) -> dict[str, Any]:
    low_data_response = await client.post(
        f"{config.backend_url}/api/admin/cron/pre-meeting-brief/run-now",
        params={"tenant_id": config.tenant_id},
        headers=auth_headers(config),
        json={
            "args": {
                "meeting_id": config.meeting_id,
                "user_id": f"{config.user_id}-low-data",
                "slack_channel": config.slack_channel,
                "low_data": True,
            }
        },
    )
    if low_data_response.status_code >= 300:
        return _failed("3.3", "low_data_cron_failed", low_data_response)
    low_data_blocks = (low_data_response.json().get("result") or {}).get("blocks") or []
    low_data_errors = validate_pre_meeting_blocks(low_data_blocks, low_data=True)
    if low_data_errors:
        return {
            "flow": "3.3",
            "status": "failed",
            "reason": "invalid_low_data_blocks",
            "errors": low_data_errors,
        }

    opt_out_started_at = time.time()
    opt_out_response = await client.post(
        f"{config.backend_url}/api/admin/cron/pre-meeting-brief/run-now",
        params={"tenant_id": config.tenant_id},
        headers=auth_headers(config),
        json={
            "args": {
                "meeting_id": config.meeting_id,
                "user_id": f"{config.user_id}-opted-out",
                "slack_channel": config.slack_channel,
                "opt_out_user_ids": [f"{config.user_id}-opted-out"],
            }
        },
    )
    if opt_out_response.status_code >= 300:
        return _failed("3.3", "opt_out_cron_failed", opt_out_response)
    result = opt_out_response.json().get("result") or {}
    if int(result.get("delivered") or 0) != 0 or int(result.get("suppressed") or 0) < 1:
        return {"flow": "3.3", "status": "failed", "reason": "opt_out_delivery_not_suppressed"}
    unexpected = await _wait_for_slack_message(
        client,
        config=config,
        meeting_id=config.meeting_id,
        after_ts=opt_out_started_at,
        attempts=2,
    )
    if unexpected is not None:
        return {"flow": "3.3", "status": "failed", "reason": "opt_out_slack_message_found"}
    return {"flow": "3.3", "status": "passed"}


async def _wait_for_slack_message(
    client: httpx.AsyncClient,
    *,
    config: Phase3Config,
    meeting_id: str,
    after_ts: float,
    attempts: int = 6,
) -> dict[str, Any] | None:
    for _ in range(attempts):
        response = await client.get(
            "https://slack.com/api/conversations.history",
            headers={"Authorization": f"Bearer {config.slack_bot_token}"},
            params={"channel": config.slack_channel, "limit": "20"},
        )
        response.raise_for_status()
        payload = response.json()
        messages = payload.get("messages") if isinstance(payload, dict) else []
        message = slack_message_matches(messages or [], meeting_id=meeting_id, after_ts=after_ts)
        if message is not None:
            return message
        await asyncio.sleep(5)
    return None


async def _wait_for_neura_meeting(
    client: httpx.AsyncClient,
    *,
    config: Phase3Config,
    attempts: int = 6,
) -> dict[str, Any] | None:
    for _ in range(attempts):
        response = await client.get(
            f"{config.backend_url}/api/proxy/meetings/{config.meeting_id}",
            params={"tenant_id": config.tenant_id},
            headers=auth_headers(config),
        )
        if response.status_code < 300:
            return response.json()
        await asyncio.sleep(2)
    return None


async def _linear_label_id(
    client: httpx.AsyncClient,
    *,
    config: Phase3Config,
    label_name: str,
) -> tuple[str | None, dict[str, Any] | None]:
    response = await client.post(
        "https://api.linear.app/graphql",
        headers={
            "Authorization": config.linear_api_key,
            "Content-Type": "application/json",
        },
        json={
            "query": """
query Labels($teamId: ID!) {
  issueLabels(filter: { team: { id: { eq: $teamId } } }) {
    nodes {
      id
      name
    }
  }
}
""",
            "variables": {"teamId": config.linear_team_id},
        },
    )
    if response.status_code >= 300:
        return None, _failed("3.2", "linear_label_lookup_failed", response)

    payload = response.json()
    if payload.get("errors"):
        return (
            None,
            {
                "flow": "3.2",
                "status": "failed",
                "reason": "linear_label_lookup_failed",
                "errors": payload.get("errors"),
            },
        )

    labels = ((payload.get("data") or {}).get("issueLabels") or {}).get("nodes") or []
    for label in labels:
        if not isinstance(label, dict):
            continue
        if str(label.get("name") or "").lower() == label_name.lower() and label.get("id"):
            return str(label["id"]), None

    create_response = await client.post(
        "https://api.linear.app/graphql",
        headers={
            "Authorization": config.linear_api_key,
            "Content-Type": "application/json",
        },
        json={
            "query": """
mutation CreateLabel($input: IssueLabelCreateInput!) {
  issueLabelCreate(input: $input) {
    success
    issueLabel {
      id
      name
    }
  }
}
""",
            "variables": {
                "input": {
                    "name": label_name,
                    "teamId": config.linear_team_id,
                }
            },
        },
    )
    if create_response.status_code >= 300:
        return None, _failed("3.2", "linear_label_create_failed", create_response)

    create_payload = create_response.json()
    if create_payload.get("errors"):
        return (
            None,
            {
                "flow": "3.2",
                "status": "failed",
                "reason": "linear_label_create_failed",
                "errors": create_payload.get("errors"),
            },
        )

    create_result = (create_payload.get("data") or {}).get("issueLabelCreate") or {}
    if create_result.get("success") is False:
        return (
            None,
            {
                "flow": "3.2",
                "status": "failed",
                "reason": "linear_label_create_failed",
                "payload": create_result,
            },
        )

    created = create_result.get("issueLabel") or {}
    if isinstance(created, dict) and created.get("id"):
        return str(created["id"]), None

    return (
        None,
        {
            "flow": "3.2",
            "status": "failed",
            "reason": "linear_label_create_missing_id",
        },
    )


async def _verify_mobile_preview(
    client: httpx.AsyncClient,
    *,
    config: Phase3Config,
    blocks: list[dict[str, Any]],
) -> dict[str, Any]:
    if config.slack_preview_url == LOCAL_SLACK_PREVIEW_URL:
        return _verify_local_slack_mobile_contract(blocks)

    response = await client.post(
        config.slack_preview_url,
        json={
            "device": "iphone-14-pro",
            "width_px": 393,
            "blocks": blocks,
        },
    )
    if response.status_code >= 300:
        return _failed("3.1", "slack_mobile_preview_failed", response)
    payload = response.json()
    height_px = int(payload.get("height_px") or payload.get("height") or 0)
    max_height_px = int(payload.get("max_height_px") or 852)
    if height_px <= 0:
        return {"status": "failed", "reason": "slack_mobile_preview_missing_height"}
    if height_px > max_height_px:
        return {
            "status": "failed",
            "reason": "slack_mobile_preview_too_tall",
            "height_px": height_px,
            "max_height_px": max_height_px,
        }
    return {"status": "passed", "height_px": height_px, "max_height_px": max_height_px}


def _verify_local_slack_mobile_contract(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    texts = _slack_block_texts(blocks)
    line_count = _mobile_line_count(texts)
    height_px = line_count * SLACK_MOBILE_LINE_HEIGHT_PX
    if line_count > SLACK_MOBILE_MAX_LINES or height_px > SLACK_MOBILE_MAX_HEIGHT_PX:
        return {
            "status": "failed",
            "reason": "slack_mobile_preview_too_tall",
            "height_px": height_px,
            "max_height_px": SLACK_MOBILE_MAX_HEIGHT_PX,
            "line_count": line_count,
            "max_lines": SLACK_MOBILE_MAX_LINES,
            "source": "local_mobile_contract",
        }
    return {
        "status": "passed",
        "height_px": height_px,
        "max_height_px": SLACK_MOBILE_MAX_HEIGHT_PX,
        "line_count": line_count,
        "max_lines": SLACK_MOBILE_MAX_LINES,
        "source": "local_mobile_contract",
    }


def _slack_block_texts(blocks: list[dict[str, Any]]) -> list[str]:
    texts: list[str] = []
    for block in blocks:
        block_type = block.get("type")
        if block_type in {"header", "section"} and isinstance(block.get("text"), dict):
            text = str(block["text"].get("text") or "").strip()
            if text:
                texts.append(text)
        if block_type == "context":
            for element in block.get("elements") or []:
                if isinstance(element, dict):
                    text = str(element.get("text") or "").strip()
                    if text:
                        texts.append(text)
    return texts


def _mobile_line_count(texts: list[str]) -> int:
    total = 0
    for text in texts:
        for raw_line in text.splitlines() or [""]:
            line = raw_line.strip()
            if not line:
                total += 1
                continue
            total += max(1, (len(line) + SLACK_MOBILE_LINE_CHARS - 1) // SLACK_MOBILE_LINE_CHARS)
    return total


def _find_action(meeting: dict[str, Any], action_text: str) -> dict[str, Any] | None:
    for action in meeting.get("action_items") or []:
        if isinstance(action, dict) and action.get("title") == action_text:
            return action
    return None


def _first_section_text(blocks: list[dict[str, Any]]) -> str:
    for block in blocks:
        if block.get("type") != "section":
            continue
        text = block.get("text") if isinstance(block.get("text"), dict) else {}
        return str(text.get("text") or "")
    return ""


def _failed(flow: str, reason: str, response: httpx.Response) -> dict[str, Any]:
    return {
        "flow": flow,
        "status": "failed",
        "reason": reason,
        "status_code": response.status_code,
        "response_excerpt": response.text[:500],
    }


def _required_flows() -> list[str]:
    return [
        "3.1 Graph calendar event -> pre-meeting cron -> Slack conversations.history "
        + "-> 5-block mobile-readable brief",
        "3.2 Notion meeting notes -> meeting ingest cron -> /meetings/<id> action draft "
        + "-> approve -> Linear issue with from-neura label",
        "3.3 low-data attendee reduced brief and opted-out attendee suppression",
    ]


def _write_result(run_dir: Path, result: dict[str, Any]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / RESULT_FILENAME).write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    (run_dir / "pr-comment.md").write_text(_comment_body(result) + "\n")


def _comment_body(result: dict[str, Any]) -> str:
    status = result.get("status")
    lines = [
        "Phase 3 official E2E validation.",
        "",
        f"Run ID: `{result.get('run_id')}`",
        f"Status: `{status}`",
        f"Mode: `{result.get('mode')}`",
        f"Artifacts: `{result.get('artifact_dir')}`",
    ]
    if status == "blocked":
        lines.extend(["", "Missing environment groups:"])
        for group, names in (result.get("missing_env") or {}).items():
            lines.append(f"- `{group}`: {', '.join(f'`{name}`' for name in names)}")
    if result.get("frontend_meeting_url"):
        lines.extend(["", f"Meeting UI: {result['frontend_meeting_url']}"])
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Run credentialed live E2E calls")
    parser.add_argument(
        "--run-id",
        default=datetime.now(UTC).strftime("phase3-official-%Y%m%d%H%M%S"),
    )
    parser.add_argument("--run-dir", default=None)
    return parser.parse_args()


async def async_main() -> int:
    args = parse_args()
    run_dir = Path(args.run_dir or f"/tmp/neura-e2e/{args.run_id}")
    env = dict(os.environ)
    if not args.live:
        result = await run_preflight(env, run_dir=run_dir, run_id=args.run_id)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["status"] == "ready" else 2

    missing = missing_env(env)
    if missing:
        result = await run_preflight(env, run_dir=run_dir, run_id=args.run_id)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 2
    config = Phase3Config.from_env(env, run_id=args.run_id)
    result = await run_live(config, run_dir=run_dir)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "passed" else 1


def main() -> None:
    raise SystemExit(asyncio.run(async_main()))


if __name__ == "__main__":
    main()
