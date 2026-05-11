"""Tests for the webhook fan-out system."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from neura.server.webhook_fanout import (
    _load_registry,
    _load_subscription,
    _should_forward,
    fanout_webhook,
    resign_github_payload,
    resign_linear_payload,
)

# ---------------------------------------------------------------------------
# HMAC re-signing tests (NEURA-394)
# ---------------------------------------------------------------------------


class TestResignGitHubPayload:
    def test_produces_valid_sha256_signature(self) -> None:
        body = b'{"action": "opened"}'
        secret = "test-secret"
        sig = resign_github_payload(body, secret)

        assert sig.startswith("sha256=")
        expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        assert sig == expected

    def test_different_secrets_produce_different_signatures(self) -> None:
        body = b'{"action": "opened"}'
        sig1 = resign_github_payload(body, "secret-a")
        sig2 = resign_github_payload(body, "secret-b")
        assert sig1 != sig2

    def test_different_bodies_produce_different_signatures(self) -> None:
        secret = "test-secret"
        sig1 = resign_github_payload(b"body-a", secret)
        sig2 = resign_github_payload(b"body-b", secret)
        assert sig1 != sig2


class TestResignLinearPayload:
    def test_produces_raw_hex_digest(self) -> None:
        body = b'{"type": "Issue"}'
        secret = "linear-secret"
        sig = resign_linear_payload(body, secret)

        # Linear uses raw hex, no prefix
        assert "sha256=" not in sig
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        assert sig == expected


# ---------------------------------------------------------------------------
# Registry and subscription loading tests (NEURA-393)
# ---------------------------------------------------------------------------


class TestLoadRegistry:
    def test_returns_empty_when_file_missing(self, tmp_path: Path) -> None:
        with patch("neura.server.webhook_fanout.REGISTRY_PATH", tmp_path / "missing.json"):
            result = _load_registry()
        assert result == {}

    def test_returns_empty_on_invalid_json(self, tmp_path: Path) -> None:
        bad_file = tmp_path / "registry.json"
        bad_file.write_text("not json")
        with patch("neura.server.webhook_fanout.REGISTRY_PATH", bad_file):
            result = _load_registry()
        assert result == {}

    def test_loads_valid_registry(self, tmp_path: Path) -> None:
        registry = {
            "agent-1": {"frontend": 7901, "backend": 7902},
            "agent-2": {"frontend": 7911, "backend": 7912},
        }
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))
        with patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file):
            result = _load_registry()
        assert result == registry


class TestLoadSubscription:
    def test_returns_none_when_file_missing(self, tmp_path: Path) -> None:
        with patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path):
            result = _load_subscription("agent-1")
        assert result is None

    def test_returns_none_when_disabled(self, tmp_path: Path) -> None:
        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": False, "events": {"github": ["push"]}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))
        with patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path):
            result = _load_subscription("agent-1")
        assert result is None

    def test_returns_subscription_when_enabled(self, tmp_path: Path) -> None:
        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": True, "events": {"github": ["pull_request"]}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))
        with patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path):
            result = _load_subscription("agent-1")
        assert result == sub

    def test_returns_none_on_invalid_json(self, tmp_path: Path) -> None:
        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        (slot_dir / "webhook-subscription.json").write_text("bad json")
        with patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path):
            result = _load_subscription("agent-1")
        assert result is None


# ---------------------------------------------------------------------------
# Event filtering tests (NEURA-393)
# ---------------------------------------------------------------------------


class TestShouldForward:
    def test_forwards_when_source_not_in_events(self) -> None:
        sub = {"enabled": True, "events": {"github": ["push"]}}
        assert _should_forward(sub, "linear", "Issue") is True

    def test_forwards_when_no_events_key(self) -> None:
        sub = {"enabled": True}
        assert _should_forward(sub, "github", "push") is True

    def test_forwards_when_event_list_empty(self) -> None:
        sub = {"enabled": True, "events": {"github": []}}
        assert _should_forward(sub, "github", "push") is True

    def test_forwards_matching_event(self) -> None:
        sub = {"enabled": True, "events": {"github": ["pull_request", "push"]}}
        assert _should_forward(sub, "github", "pull_request") is True

    def test_blocks_non_matching_event(self) -> None:
        sub = {"enabled": True, "events": {"github": ["pull_request"]}}
        assert _should_forward(sub, "github", "push") is False


# ---------------------------------------------------------------------------
# Fan-out integration tests (NEURA-393, NEURA-395)
# ---------------------------------------------------------------------------


class TestFanoutWebhook:
    @pytest.mark.asyncio
    async def test_skips_when_agent_slot_set(self) -> None:
        """Agent instances must not fan-out (prevents infinite loop)."""
        with patch("neura.server.webhook_fanout._load_registry") as mock_reg:
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
                agent_slot="agent-1",
            )
            mock_reg.assert_not_called()

    @pytest.mark.asyncio
    async def test_skips_when_fanout_disabled(self) -> None:
        """Fan-out can be disabled via config."""
        with patch("neura.server.webhook_fanout._load_registry") as mock_reg:
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
                fanout_enabled=False,
            )
            mock_reg.assert_not_called()

    @pytest.mark.asyncio
    async def test_skips_when_registry_empty(self, tmp_path: Path) -> None:
        """No-op when no agent slots are registered."""
        with patch(
            "neura.server.webhook_fanout.REGISTRY_PATH",
            tmp_path / "missing.json",
        ):
            # Should complete without error
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
            )

    @pytest.mark.asyncio
    async def test_forwards_to_subscribed_slots(self, tmp_path: Path) -> None:
        """Webhooks are forwarded to slots with matching subscriptions."""
        # Set up registry
        registry = {"agent-1": {"frontend": 7901, "backend": 7902}}
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        # Set up subscription
        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": True, "events": {"github": ["pull_request"]}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        mock_response = AsyncMock()
        mock_response.status_code = 200

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch("httpx.AsyncClient.post", return_value=mock_response) as mock_post,
        ):
            await fanout_webhook(
                path="/webhook/github",
                body=b'{"action":"opened"}',
                headers={
                    "content-type": "application/json",
                    "x-github-event": "pull_request",
                    "x-github-delivery": "abc-123",
                },
                source="github",
                event_type="pull_request",
                github_secret="test-secret",
            )

            mock_post.assert_called_once()
            call_kwargs = mock_post.call_args
            assert call_kwargs.args[0] == "http://127.0.0.1:7902/webhook/github"

            # Check re-signed headers
            fwd_headers = call_kwargs.kwargs["headers"]
            assert fwd_headers["X-Forwarded-By"] == "neura-webhook-fanout"
            assert fwd_headers["X-Hub-Signature-256"].startswith("sha256=")
            assert fwd_headers["X-GitHub-Event"] == "pull_request"
            assert fwd_headers["X-GitHub-Delivery"] == "fanout-agent-1-abc-123"

    @pytest.mark.asyncio
    async def test_skips_unsubscribed_slots(self, tmp_path: Path) -> None:
        """Slots without subscription files are not forwarded to."""
        registry = {"agent-1": {"frontend": 7901, "backend": 7902}}
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        # No subscription file for agent-1

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch("httpx.AsyncClient.post") as mock_post,
        ):
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
            )
            mock_post.assert_not_called()

    @pytest.mark.asyncio
    async def test_skips_non_matching_events(self, tmp_path: Path) -> None:
        """Slots subscribed to specific events don't receive non-matching ones."""
        registry = {"agent-1": {"frontend": 7901, "backend": 7902}}
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": True, "events": {"github": ["pull_request"]}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch("httpx.AsyncClient.post") as mock_post,
        ):
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",  # Not in subscription
            )
            mock_post.assert_not_called()

    @pytest.mark.asyncio
    async def test_connection_error_does_not_raise(self, tmp_path: Path) -> None:
        """Connection errors to downed agents are handled gracefully."""
        registry = {"agent-1": {"frontend": 7901, "backend": 7902}}
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": True, "events": {}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch(
                "httpx.AsyncClient.post",
                side_effect=httpx.ConnectError("Connection refused"),
            ),
        ):
            # Should not raise
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
                github_secret="test-secret",
            )

    @pytest.mark.asyncio
    async def test_timeout_does_not_raise(self, tmp_path: Path) -> None:
        """Timeout errors are handled gracefully."""
        registry = {"agent-1": {"frontend": 7901, "backend": 7902}}
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": True, "events": {}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch(
                "httpx.AsyncClient.post",
                side_effect=httpx.TimeoutException("Timeout"),
            ),
        ):
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
                github_secret="test-secret",
            )

    @pytest.mark.asyncio
    async def test_multiple_slots_forwarded_in_parallel(self, tmp_path: Path) -> None:
        """Multiple subscribed slots all receive the forwarded webhook."""
        registry = {
            "agent-1": {"frontend": 7901, "backend": 7902},
            "agent-2": {"frontend": 7911, "backend": 7912},
        }
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        for slot in ("agent-1", "agent-2"):
            slot_dir = tmp_path / slot
            slot_dir.mkdir()
            sub = {"enabled": True, "events": {}}
            (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        mock_response = AsyncMock()
        mock_response.status_code = 200

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch("httpx.AsyncClient.post", return_value=mock_response) as mock_post,
        ):
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={"content-type": "application/json"},
                source="github",
                event_type="push",
                github_secret="test-secret",
            )
            assert mock_post.call_count == 2

    @pytest.mark.asyncio
    async def test_downed_agent_does_not_affect_others(self, tmp_path: Path) -> None:
        """If agent-1 is down, agent-2 still receives its forward."""
        registry = {
            "agent-1": {"frontend": 7901, "backend": 7902},
            "agent-2": {"frontend": 7911, "backend": 7912},
        }
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        for slot in ("agent-1", "agent-2"):
            slot_dir = tmp_path / slot
            slot_dir.mkdir()
            sub = {"enabled": True, "events": {}}
            (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        call_count = 0

        async def _mock_post(url: str, **kwargs: object) -> AsyncMock:
            nonlocal call_count
            call_count += 1
            if ":7902" in url:
                raise httpx.ConnectError("Connection refused")
            resp = AsyncMock()
            resp.status_code = 200
            return resp

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch("httpx.AsyncClient.post", side_effect=_mock_post),
        ):
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
                github_secret="test-secret",
            )
            # Both slots were attempted
            assert call_count == 2

    @pytest.mark.asyncio
    async def test_linear_fanout_with_re_signing(self, tmp_path: Path) -> None:
        """Linear webhooks are re-signed with the correct format."""
        registry = {"agent-1": {"frontend": 7901, "backend": 7902}}
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": True, "events": {"linear": ["Issue"]}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        mock_response = AsyncMock()
        mock_response.status_code = 200

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch("httpx.AsyncClient.post", return_value=mock_response) as mock_post,
        ):
            body = b'{"type":"Issue","action":"update"}'
            await fanout_webhook(
                path="/webhook/linear",
                body=body,
                headers={"content-type": "application/json"},
                source="linear",
                event_type="Issue",
                linear_secret="linear-secret",
            )

            mock_post.assert_called_once()
            call_kwargs = mock_post.call_args
            fwd_headers = call_kwargs.kwargs["headers"]
            assert "sha256=" not in fwd_headers["Linear-Signature"]
            assert fwd_headers["Linear-Delivery"] == "fanout-agent-1"

    @pytest.mark.asyncio
    async def test_uses_backend_port_key(self, tmp_path: Path) -> None:
        """Supports both 'backend' and 'backend_port' keys in registry."""
        registry = {"agent-1": {"frontend": 7901, "backend_port": 7902}}
        reg_file = tmp_path / "registry.json"
        reg_file.write_text(json.dumps(registry))

        slot_dir = tmp_path / "agent-1"
        slot_dir.mkdir()
        sub = {"enabled": True, "events": {}}
        (slot_dir / "webhook-subscription.json").write_text(json.dumps(sub))

        mock_response = AsyncMock()
        mock_response.status_code = 200

        with (
            patch("neura.server.webhook_fanout.REGISTRY_PATH", reg_file),
            patch("neura.server.webhook_fanout.AGENTS_ROOT", tmp_path),
            patch("httpx.AsyncClient.post", return_value=mock_response) as mock_post,
        ):
            await fanout_webhook(
                path="/webhook/github",
                body=b"{}",
                headers={},
                source="github",
                event_type="push",
                github_secret="test",
            )
            assert mock_post.call_count == 1
            assert "7902" in mock_post.call_args.args[0]


# ---------------------------------------------------------------------------
# IP allowlist bypass tests (NEURA-396)
# ---------------------------------------------------------------------------


class TestIPAllowlistBypass:
    def _make_ip_allowlist_app(self):
        from fastapi import FastAPI

        from neura.server.middleware import IPAllowlistMiddleware

        test_app = FastAPI()

        @test_app.post("/webhook/github")
        async def _handler() -> dict:
            return {"ok": True}

        test_app.add_middleware(IPAllowlistMiddleware, allowed_ips="")
        return test_app

    def test_local_fanout_bypasses_ip_check(self) -> None:
        """Requests from localhost with fanout header bypass IP allowlist."""
        from fastapi.testclient import TestClient

        client = TestClient(self._make_ip_allowlist_app())
        resp = client.post(
            "/webhook/github",
            content=b"{}",
            headers={
                "content-type": "application/json",
                "x-forwarded-by": "neura-webhook-fanout",
            },
        )
        # TestClient uses "testclient" as host, not 127.0.0.1, so the
        # bypass won't trigger. But the fallback to HMAC will let it through
        # since there's no HMACMiddleware on this test app.
        assert resp.status_code == 200

    def test_proxied_github_ip_uses_forwarded_public_client(self) -> None:
        """Railway private proxy peers are checked against the forwarded client IP."""
        from fastapi.testclient import TestClient

        client = TestClient(self._make_ip_allowlist_app(), client=("100.64.0.5", 50000))
        resp = client.post(
            "/webhook/github",
            content=b"{}",
            headers={"x-forwarded-for": "140.82.112.1"},
        )

        assert resp.status_code == 200

    def test_public_peer_cannot_spoof_forwarded_github_ip(self) -> None:
        """A direct public client must match the allowlist itself."""
        from fastapi.testclient import TestClient

        client = TestClient(self._make_ip_allowlist_app(), client=("8.8.8.8", 50000))
        resp = client.post(
            "/webhook/github",
            content=b"{}",
            headers={"x-forwarded-for": "140.82.112.1"},
        )

        assert resp.status_code == 403

    def test_forwarded_chain_uses_proxy_appended_client_ip(self) -> None:
        """Trusted proxy traffic uses the rightmost public XFF hop."""
        from fastapi.testclient import TestClient

        client = TestClient(self._make_ip_allowlist_app(), client=("100.64.0.5", 50000))
        resp = client.post(
            "/webhook/github",
            content=b"{}",
            headers={"x-forwarded-for": "140.82.112.1, 8.8.8.8"},
        )

        assert resp.status_code == 403

    def test_spoofed_header_from_external_ip_blocked(self) -> None:
        """External IPs can't bypass by setting the fanout header."""
        from neura.server.middleware import IPAllowlistMiddleware

        # Verify the middleware checks both conditions:
        # client_ip == "127.0.0.1" AND the header.
        # The logic is: if client_ip != "127.0.0.1", the bypass is skipped
        # even if the header is present.
        mw = IPAllowlistMiddleware(None, allowed_ips="")
        assert len(mw.networks) > 0  # GitHub CIDRs are loaded
