"""Tests for the Phase 3 official E2E harness."""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "phase3_official_e2e.py"
SPEC = importlib.util.spec_from_file_location("phase3_official_e2e", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
phase3 = importlib.util.module_from_spec(SPEC)
sys.modules["phase3_official_e2e"] = phase3
SPEC.loader.exec_module(phase3)


def _env() -> dict[str, str]:
    return {
        "NEURA_PHASE3_E2E_BACKEND_URL": "https://neura-api.test",
        "NEURA_PHASE3_E2E_FRONTEND_URL": "https://neura.test",
        "API_AUTH_TOKEN": "secret-token",
        "NEURA_PHASE3_E2E_USER_ID": "user-1",
        "NEURA_PHASE3_E2E_USER_EMAIL": "codex-e2e@abhirupghosh.com",
        "OUTLOOK_GRAPH_ACCESS_TOKEN": "graph-token",
        "OUTLOOK_E2E_USER_ID": "calendar-user",
        "NEURA_PHASE3_E2E_ATTENDEE_EMAIL": "priya@example.com",
        "SLACK_BOT_TOKEN": "xoxb-test",
        "NEURA_PHASE3_E2E_SLACK_CHANNEL": "C123",
        "NEURA_PHASE3_E2E_SLACK_PREVIEW_URL": "https://slack-preview.test/render",
        "NOTION_INSTALLATION_ACCESS_TOKEN": "ntn-test",
        "NOTION_E2E_PARENT_PAGE_ID": "notion-parent",
        "LINEAR_API_KEY": "lin-test",
        "LINEAR_TEAM_ID": "linear-team",
    }


def test_missing_env_groups_are_reported_without_secret_values() -> None:
    missing = phase3.missing_env({"API_AUTH_TOKEN": "secret-token"})

    assert "neura" in missing
    assert "API_AUTH_TOKEN" not in missing["neura"]
    assert "outlook_graph" in missing
    assert "secret-token" not in repr(missing)


def test_config_normalizes_urls_and_builds_meeting_id() -> None:
    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")

    assert config.backend_url == "https://neura-api.test"
    assert config.frontend_url == "https://neura.test"
    assert config.slack_preview_url == "https://slack-preview.test/render"
    assert config.meeting_id == "phase3-official-phase3-test"
    assert config.tenant_id == "platform"


def test_config_defaults_ephemeral_user_from_run_id() -> None:
    env = _env()
    env.pop("NEURA_PHASE3_E2E_USER_ID")
    env.pop("NEURA_PHASE3_E2E_USER_EMAIL")

    config = phase3.Phase3Config.from_env(env, run_id="Phase3 Official 20260511")

    assert config.user_id.startswith("codex-e2e-")
    assert len(config.user_id) <= 36
    assert config.user_email == "codex-e2e-phase3-official-20260511@abhirupghosh.com"


def test_config_defaults_to_local_slack_mobile_preview() -> None:
    env = _env()
    env.pop("NEURA_PHASE3_E2E_SLACK_PREVIEW_URL")

    config = phase3.Phase3Config.from_env(env, run_id="phase3-test")

    assert config.slack_preview_url == phase3.LOCAL_SLACK_PREVIEW_URL
    assert "slack" not in phase3.missing_env(env)


def test_auth_headers_sign_user_id_without_exposing_signature_inputs() -> None:
    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    headers = phase3.auth_headers(config)

    expected = hmac.new(b"secret-token", b"user-1", hashlib.sha256).hexdigest()
    assert headers["Authorization"] == "Bearer secret-token"
    assert headers["X-User-Id-Signature"] == expected
    # No X-User-Role: the backend reads ``users.role``, so sending the header
    # would only imply the harness can grant itself admin. Admin flows need a
    # pre-granted NEURA_PHASE3_E2E_USER_ID instead.
    assert "X-User-Role" not in headers


def test_auth_headers_prefer_the_dedicated_identity_signing_key() -> None:
    """A deploy that split the keys must be signed with the dedicated one.

    Signing with ``API_AUTH_TOKEN`` once ``PROXY_IDENTITY_SIGNING_KEY`` is set
    would make every live run fail identity verification.
    """
    env = _env()
    env["PROXY_IDENTITY_SIGNING_KEY"] = "identity-key"
    config = phase3.Phase3Config.from_env(env, run_id="phase3-test")

    headers = phase3.auth_headers(config)

    assert headers["Authorization"] == "Bearer secret-token"
    assert (
        headers["X-User-Id-Signature"]
        == hmac.new(b"identity-key", b"user-1", hashlib.sha256).hexdigest()
    )


def test_graph_event_payload_uses_utc_start_end_and_attendee() -> None:
    start = datetime(2026, 5, 11, 10, 30, tzinfo=UTC)
    payload = phase3.graph_event_payload(
        subject="Phase 3 E2E",
        start_at=start,
        attendee_email="priya@example.com",
    )

    assert payload["subject"] == "Phase 3 E2E"
    assert payload["start"]["dateTime"] == "2026-05-11T10:30:00+00:00"
    assert payload["end"]["dateTime"] == "2026-05-11T11:00:00+00:00"
    assert payload["attendees"][0]["emailAddress"]["address"] == "priya@example.com"


def test_notion_page_payload_seeds_todo_text() -> None:
    payload = phase3.notion_page_payload(
        parent_page_id="page-1",
        title="Phase 3 meeting",
        action_text="Sapna to ship identity resolver by Friday",
    )

    assert payload["parent"] == {"page_id": "page-1"}
    assert payload["properties"]["title"]["title"][0]["text"]["content"] == "Phase 3 meeting"
    paragraph = payload["children"][0]["paragraph"]["rich_text"][0]["text"]["content"]
    assert paragraph == "TODO: Sapna to ship identity resolver by Friday"


def test_validate_pre_meeting_blocks_enforces_five_block_contract() -> None:
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": "Meeting soon"}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": ":calendar: 30 min"}]},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*Try opening with:*\n"
                    "Quick follow-up?\n\n"
                    "*Know this:*\n"
                    "- Point one\n"
                    "- Point two\n"
                    "- Point three"
                ),
            },
        },
        {"type": "context", "elements": [{"type": "mrkdwn", "text": "Sources: Notion and Slack"}]},
        {"type": "actions", "elements": []},
    ]

    assert phase3.validate_pre_meeting_blocks(blocks, low_data=False) == []


def test_validate_low_data_blocks_requires_disclaimer_and_two_bullets() -> None:
    blocks = [
        {"type": "header"},
        {"type": "context"},
        {
            "type": "section",
            "text": {
                "text": (
                    "*Try opening with:*\n"
                    "Confirm context live.\n\n"
                    "*Know this:*\n"
                    "- We're still learning about Priya\n"
                    "- Use the meeting notes to confirm context live"
                )
            },
        },
        {"type": "context", "elements": [{"type": "mrkdwn", "text": "Sources: Notion"}]},
        {"type": "actions"},
    ]

    assert phase3.validate_pre_meeting_blocks(blocks, low_data=True) == []


def test_slack_message_match_filters_by_time_and_meeting_id() -> None:
    messages = [
        {"ts": "100.0", "text": "old phase3-official-x"},
        {"ts": "200.0", "text": "", "blocks": [{"text": {"text": "phase3-official-x"}}]},
    ]

    match = phase3.slack_message_matches(
        messages,
        meeting_id="phase3-official-x",
        after_ts=150.0,
    )

    assert match == messages[1]


@pytest.mark.asyncio
async def test_pre_meeting_flow_materializes_graph_event_before_cron(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[tuple[str, str]] = []
    seed_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        if request.url.host == "graph.microsoft.com":
            return httpx.Response(201, json={"id": "graph-event-1"})
        if request.url.path == "/api/proxy/admin/seed-test-data":
            seed_payloads.append(json.loads(request.content.decode()))
            return httpx.Response(200, json={"seed_id": "phase3-official-test"})
        if (
            request.method == "GET"
            and request.url.path == "/api/proxy/meetings/phase3-official-phase3-test"
        ):
            return httpx.Response(200, json={"id": "phase3-official-phase3-test"})
        if request.url.path == "/api/admin/cron/pre-meeting-brief/run-now":
            return httpx.Response(202, json={"run_id": "cron-1"})
        return httpx.Response(404, json={"detail": "unexpected"})

    async def fake_wait_for_slack_message(*_: object, **__: object) -> dict[str, object]:
        return {
            "ts": "200.0",
            "blocks": [
                {"type": "header"},
                {"type": "context"},
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": (
                            "*Try opening with:*\n"
                            "Quick follow-up?\n\n"
                            "*Know this:*\n"
                            "- Point one\n"
                            "- Point two\n"
                            "- Point three\n\n"
                            "Sources: Notion"
                        ),
                    },
                },
                {"type": "context"},
                {"type": "actions"},
            ],
        }

    async def fake_mobile_preview(*_: object, **__: object) -> dict[str, object]:
        return {"status": "passed", "height_px": 700, "max_height_px": 852}

    monkeypatch.setattr(phase3, "_wait_for_slack_message", fake_wait_for_slack_message)
    monkeypatch.setattr(phase3, "_verify_mobile_preview", fake_mobile_preview)

    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._flow_pre_meeting_brief(
            client,
            config,
            started_at=100.0,
        )

    assert result["status"] == "passed"
    assert requests[:3] == [
        ("POST", "/v1.0/users/calendar-user/calendar/events"),
        ("POST", "/api/proxy/admin/seed-test-data"),
        ("GET", "/api/proxy/meetings/phase3-official-phase3-test"),
    ]
    assert requests[3] == ("POST", "/api/admin/cron/pre-meeting-brief/run-now")
    seed_attendees = seed_payloads[0]["args"]["attendees"]  # type: ignore[index]
    assert {attendee["user_id"] for attendee in seed_attendees} == {
        config.user_id,
        f"{config.user_id}-low-data",
        f"{config.user_id}-opted-out",
    }


@pytest.mark.asyncio
async def test_opt_out_edge_case_searches_real_meeting_after_opt_out_cron(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    searched: list[tuple[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/admin/cron/pre-meeting-brief/run-now":
            body = request.read().decode()
            if "low-data" in body:
                return httpx.Response(
                    202,
                    json={
                        "result": {
                            "blocks": [
                                {"type": "header"},
                                {"type": "context"},
                                {
                                    "type": "section",
                                    "text": {
                                        "text": (
                                            "*Try opening with:*\n"
                                            "Confirm context live.\n\n"
                                            "*Know this:*\n"
                                            "- We're still learning about Priya\n"
                                            "- Use the meeting notes to confirm context live\n\n"
                                            "Sources: Notion"
                                        )
                                    },
                                },
                                {"type": "context"},
                                {"type": "actions"},
                            ]
                        }
                    },
                )
            return httpx.Response(202, json={"result": {"delivered": 0, "suppressed": 1}})
        return httpx.Response(404, json={"detail": "unexpected"})

    async def fake_wait_for_slack_message(*_: object, **kwargs: object) -> dict[str, object]:
        searched.append((str(kwargs["meeting_id"]), float(kwargs["after_ts"])))
        return {"ts": "250.0", "text": "phase3-official-phase3-test"}

    monkeypatch.setattr(phase3, "_wait_for_slack_message", fake_wait_for_slack_message)

    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._flow_pre_meeting_edge_cases(
            client,
            config,
            started_at=100.0,
        )

    assert result == {"flow": "3.3", "status": "failed", "reason": "opt_out_slack_message_found"}
    assert len(searched) == 1
    assert searched[0][0] == "phase3-official-phase3-test"
    assert searched[0][1] >= 100.0


@pytest.mark.asyncio
async def test_neura_meeting_waiter_returns_materialized_meeting() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(404, json={"detail": "not ready"})
        return httpx.Response(200, json={"id": "phase3-official-phase3-test"})

    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        meeting = await phase3._wait_for_neura_meeting(client, config=config, attempts=2)

    assert meeting == {"id": "phase3-official-phase3-test"}
    assert calls == 2


@pytest.mark.asyncio
async def test_meeting_action_flow_resolves_and_sends_from_neura_label() -> None:
    approve_body: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal approve_body
        if request.url.host == "api.notion.com":
            return httpx.Response(200, json={"id": "notion-page-1"})
        if request.url.path == "/api/admin/cron/meeting-ingest/run-now":
            return httpx.Response(202, json={"run_id": "ingest-1"})
        if (
            request.method == "GET"
            and request.url.path == "/api/proxy/meetings/phase3-official-phase3-test"
        ):
            return httpx.Response(
                200,
                json={
                    "id": "phase3-official-phase3-test",
                    "action_items": [
                        {
                            "id": "action-identity-resolver",
                            "title": "Sapna to ship identity resolver by Friday",
                        }
                    ],
                },
            )
        if request.url.host == "api.linear.app":
            assert request.headers["authorization"] == "lin-test"
            return httpx.Response(
                200,
                json={
                    "data": {
                        "issueLabels": {
                            "nodes": [
                                {"id": "label-from-neura", "name": "from-neura"},
                            ]
                        }
                    }
                },
            )
        if request.url.path.endswith("/action-items/action-identity-resolver/approve"):
            approve_body = json.loads(request.read().decode())
            return httpx.Response(
                200,
                json={
                    "action_item": {
                        "status": "approved",
                        "linear_issue": {
                            "identifier": "NEURA-123",
                            "url": "https://linear.app/platform/issue/NEURA-123/e2e",
                            "labels": ["from-neura"],
                        },
                    }
                },
            )
        return httpx.Response(404, json={"detail": "unexpected"})

    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._flow_meeting_action_loop(client, config)

    assert result["status"] == "passed"
    assert approve_body == {
        "linear_team_id": "linear-team",
        "linear_label_ids": ["label-from-neura"],
    }


@pytest.mark.asyncio
async def test_meeting_action_flow_creates_from_neura_label_when_missing() -> None:
    linear_calls = 0
    approve_body: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal linear_calls, approve_body
        if request.url.host == "api.notion.com":
            return httpx.Response(200, json={"id": "notion-page-1"})
        if request.url.path == "/api/admin/cron/meeting-ingest/run-now":
            return httpx.Response(202, json={"run_id": "ingest-1"})
        if (
            request.method == "GET"
            and request.url.path == "/api/proxy/meetings/phase3-official-phase3-test"
        ):
            return httpx.Response(
                200,
                json={
                    "id": "phase3-official-phase3-test",
                    "action_items": [
                        {
                            "id": "action-identity-resolver",
                            "title": "Sapna to ship identity resolver by Friday",
                        }
                    ],
                },
            )
        if request.url.host == "api.linear.app":
            linear_calls += 1
            assert request.headers["authorization"] == "lin-test"
            if linear_calls == 1:
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "issueLabels": {
                                "nodes": [
                                    {"id": "label-1", "name": "triage"},
                                ]
                            }
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": {
                        "issueLabelCreate": {
                            "success": True,
                            "issueLabel": {"id": "label-from-neura", "name": "from-neura"},
                        }
                    }
                },
            )
        if request.url.path.endswith("/action-items/action-identity-resolver/approve"):
            approve_body = json.loads(request.read().decode())
            return httpx.Response(
                200,
                json={
                    "action_item": {
                        "status": "approved",
                        "linear_issue": {
                            "identifier": "NEURA-123",
                            "url": "https://linear.app/platform/issue/NEURA-123/e2e",
                            "labels": ["from-neura"],
                        },
                    }
                },
            )
        return httpx.Response(404, json={"detail": "unexpected"})

    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._flow_meeting_action_loop(client, config)

    assert result["status"] == "passed"
    assert linear_calls == 2
    assert approve_body == {
        "linear_team_id": "linear-team",
        "linear_label_ids": ["label-from-neura"],
    }


@pytest.mark.asyncio
async def test_meeting_action_flow_fails_closed_when_label_create_fails() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.notion.com":
            return httpx.Response(200, json={"id": "notion-page-1"})
        if request.url.path == "/api/admin/cron/meeting-ingest/run-now":
            return httpx.Response(202, json={"run_id": "ingest-1"})
        if (
            request.method == "GET"
            and request.url.path == "/api/proxy/meetings/phase3-official-phase3-test"
        ):
            return httpx.Response(
                200,
                json={
                    "id": "phase3-official-phase3-test",
                    "action_items": [
                        {
                            "id": "action-identity-resolver",
                            "title": "Sapna to ship identity resolver by Friday",
                        }
                    ],
                },
            )
        if request.url.host == "api.linear.app":
            body = json.loads(request.read().decode())
            if "issueLabelCreate" in body.get("query", ""):
                return httpx.Response(
                    200,
                    json={"errors": [{"message": "label create rejected"}]},
                )
            return httpx.Response(200, json={"data": {"issueLabels": {"nodes": []}}})
        return httpx.Response(404, json={"detail": "unexpected"})

    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._flow_meeting_action_loop(client, config)

    assert result["flow"] == "3.2"
    assert result["status"] == "failed"
    assert result["reason"] == "linear_label_create_failed"


@pytest.mark.asyncio
async def test_meeting_action_flow_fails_closed_when_label_create_success_false() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.notion.com":
            return httpx.Response(200, json={"id": "notion-page-1"})
        if request.url.path == "/api/admin/cron/meeting-ingest/run-now":
            return httpx.Response(202, json={"run_id": "ingest-1"})
        if (
            request.method == "GET"
            and request.url.path == "/api/proxy/meetings/phase3-official-phase3-test"
        ):
            return httpx.Response(
                200,
                json={
                    "id": "phase3-official-phase3-test",
                    "action_items": [
                        {
                            "id": "action-identity-resolver",
                            "title": "Sapna to ship identity resolver by Friday",
                        }
                    ],
                },
            )
        if request.url.host == "api.linear.app":
            body = json.loads(request.read().decode())
            if "issueLabelCreate" in body.get("query", ""):
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "issueLabelCreate": {
                                "success": False,
                                "issueLabel": {"id": "label-from-neura"},
                            }
                        }
                    },
                )
            return httpx.Response(200, json={"data": {"issueLabels": {"nodes": []}}})
        return httpx.Response(404, json={"detail": "unexpected"})

    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._flow_meeting_action_loop(client, config)

    assert result["flow"] == "3.2"
    assert result["status"] == "failed"
    assert result["reason"] == "linear_label_create_failed"


@pytest.mark.asyncio
async def test_mobile_preview_verifier_requires_height_under_limit() -> None:
    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")

    async def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://slack-preview.test/render"
        return httpx.Response(200, json={"height_px": 700, "max_height_px": 852})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._verify_mobile_preview(client, config=config, blocks=[])

    assert result == {"status": "passed", "height_px": 700, "max_height_px": 852}


@pytest.mark.asyncio
async def test_mobile_preview_verifier_fails_when_too_tall() -> None:
    config = phase3.Phase3Config.from_env(_env(), run_id="phase3-test")

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"height_px": 900, "max_height_px": 852})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await phase3._verify_mobile_preview(client, config=config, blocks=[])

    assert result["status"] == "failed"
    assert result["reason"] == "slack_mobile_preview_too_tall"


@pytest.mark.asyncio
async def test_local_mobile_preview_contract_passes_valid_brief() -> None:
    env = _env()
    env.pop("NEURA_PHASE3_E2E_SLACK_PREVIEW_URL")
    config = phase3.Phase3Config.from_env(env, run_id="phase3-test")
    blocks = [
        {"type": "header", "text": {"type": "plain_text", "text": "Meeting soon"}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": ":calendar: 30 min"}]},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*Try opening with:*\n"
                    "Quick follow-up?\n\n"
                    "*Know this:*\n"
                    "- Point one\n"
                    "- Point two\n"
                    "- Point three\n\n"
                    "Sources: Notion"
                ),
            },
        },
        {"type": "context", "elements": [{"type": "mrkdwn", "text": "Sources"}]},
        {"type": "actions", "elements": []},
    ]

    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    async with httpx.AsyncClient(transport=transport) as client:
        result = await phase3._verify_mobile_preview(client, config=config, blocks=blocks)

    assert result["status"] == "passed"
    assert result["source"] == "local_mobile_contract"
    assert result["line_count"] <= phase3.SLACK_MOBILE_MAX_LINES


@pytest.mark.asyncio
async def test_local_mobile_preview_contract_fails_when_too_tall() -> None:
    env = _env()
    env.pop("NEURA_PHASE3_E2E_SLACK_PREVIEW_URL")
    config = phase3.Phase3Config.from_env(env, run_id="phase3-test")
    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "\n".join(
                    f"- This is an intentionally long mobile line number {idx}" for idx in range(16)
                ),
            },
        }
    ]

    transport = httpx.MockTransport(lambda _: httpx.Response(500))
    async with httpx.AsyncClient(transport=transport) as client:
        result = await phase3._verify_mobile_preview(client, config=config, blocks=blocks)

    assert result["status"] == "failed"
    assert result["reason"] == "slack_mobile_preview_too_tall"
    assert result["source"] == "local_mobile_contract"
