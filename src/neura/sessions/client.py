"""Bounded native-state transport using only the recipient's personal Neura token.

Set NEURA_API_TOKEN and optionally NEURA_API_URL in the local environment. Tokens
are never accepted in argv, forwarded on redirects, or included in diagnostics.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import httpx

from neura.sessions.models import LaunchPlan, SessionRecord, SessionSnapshot, employee_user_id
from neura.sessions.security import (
    SnapshotError,
    validate_git_binding,
    validate_snapshot,
)
from neura.telemetry.redaction import redact

DEFAULT_API_URL = "https://api.neura.abhirupghosh.com"
MAX_RESPONSE_BYTES = 6 * 1024 * 1024
SESSION_PATH = "/api/employee/sessions"
_ERRORS = {
    "invalid_api_url": "Use a credential-free HTTPS API origin without a path or query.",
    "missing_personal_token": "Set NEURA_API_TOKEN to your own personal Neura API token.",
    "invalid_session_id": "A server-assigned session UUID is required.",
    "request_failed": "Neura request failed; no remote diagnostics were displayed.",
    "not_authorized": "A verified active employee's personal Neura token is required.",
    "not_found": "Session is unavailable to this employee.",
    "invalid_response": "Neura returned an unsupported response.",
    "response_too_large": "Neura response exceeds the bounded transfer limit.",
    "retryable_request": "Neura is temporarily unavailable; retry is bounded.",
    "capability_unavailable": "Required native-session capability is not installed.",
    "confirmation_required": "Local launch confirmation is required; use --yes or a terminal.",
    "launch_failed": "Local provider launch failed.",
    "invalid_arguments": "Command arguments are invalid.",
    "workbench_failed": "Workbench request failed; no remote diagnostics were displayed.",
    "unknown_tool": "The named tool was not advertised by the existing workbench.",
    "invalid_reference": "Use a native snapshot UUID or a credential-free Neura transcript URL.",
    "no_native_snapshot": (
        "No native snapshot matches this transcript; ask its owner to safely backfill native state."
    ),
    "ambiguous_reference": (
        "Multiple native snapshots match; select a snapshot UUID before continuing."
    ),
    "resolution_incomplete": "Native snapshot discovery exceeded its bounded page limit.",
}


class SessionClientError(ValueError):
    """Public constant messages only, never native/provider exception text."""

    def __init__(self, code: str) -> None:
        self.code = code if code in _ERRORS else "invalid_response"
        super().__init__(_ERRORS[self.code])


def validate_api_url(value: str, *, allow_loopback_http: bool = False) -> str:
    """Select one API origin; HTTP is allowed only explicitly for loopback tests."""
    try:
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError
        if any(ord(char) <= 32 or ord(char) >= 127 for char in value) or "\\" in value:
            raise ValueError
        parts = urlsplit(value)
        if (
            not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
            or "%" in parts.netloc
        ):
            raise ValueError
        host = parts.hostname
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host.lower() == "localhost"
            if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
                raise ValueError from None
        if parts.scheme != "https" and not (
            parts.scheme == "http" and allow_loopback_http and loopback
        ):
            raise ValueError
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError
        return value.rstrip("/")
    except (ValueError, TypeError):
        raise SessionClientError("invalid_api_url") from None


def personal_token() -> str:
    token = os.environ.get("NEURA_API_TOKEN", "")
    if not token or len(token) > 4096 or any(ord(char) <= 32 or ord(char) >= 127 for char in token):
        raise SessionClientError("missing_personal_token")
    return token


def session_uuid(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise SessionClientError("invalid_session_id") from None


def _json_object_pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _invalid_constant(_: str) -> None:
    raise ValueError


@contextmanager
def quiet_transport_logs() -> Iterator[None]:
    """Disable transport debug logs that can contain credentials or native bytes."""
    prefixes = ("mcp", "httpx", "httpx2", "httpcore", "httpcore2")
    names = set(prefixes) | {
        name
        for name in logging.Logger.manager.loggerDict
        if any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)
    }
    loggers = [(logging.getLogger(name), logging.getLogger(name).disabled) for name in names]
    try:
        for logger, _ in loggers:
            logger.disabled = True
        yield
    finally:
        for logger, disabled in loggers:
            logger.disabled = disabled


def _record(payload: Any) -> SessionRecord:
    try:
        record = SessionRecord.model_validate(payload)
        if record.metadata.git is not None:
            validate_git_binding(record.metadata.git)
        for key, value in record.metadata.model_dump(mode="json").items():
            if (
                isinstance(value, str)
                and redact(
                    value,
                    structural=key
                    in {"external_session_id", "provider_version", "source_hostname"},
                ).hits
            ):
                raise SnapshotError("secret_detected")
        if any(redact(gap).hits for gap in record.metadata.gaps):
            raise SnapshotError("secret_detected")
        return record
    except (ValueError, TypeError):
        raise SessionClientError("invalid_response") from None


def validate_native_snapshot(payload: Any) -> SessionSnapshot:
    """Lazy integration with provider-owned schema/completeness validation."""
    snapshot = validate_snapshot(payload)
    try:
        from neura.sessions.providers import validate_provider_snapshot
    except ImportError:
        raise SessionClientError("capability_unavailable") from None
    validated = validate_provider_snapshot(snapshot)
    if validated != snapshot:
        raise SnapshotError("invalid_snapshot")
    return snapshot


def owned_snapshot_id(owner: str | UUID, snapshot: SessionSnapshot) -> str:
    """Match the server's owner-bound canonical wire identity, not the foundation hash."""
    payload = snapshot.model_dump(mode="json")
    payload["artifacts"] = sorted(payload["artifacts"], key=lambda artifact: artifact["path"])
    for artifact in payload["artifacts"]:
        artifact["data_base64"] = base64.b64encode(
            base64.b64decode(artifact["data_base64"], validate=True)
        ).decode("ascii")
    canonical = json.dumps(
        {"owner_user_id": str(owner), "snapshot": payload},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SessionClient:
    """One fixed authenticated origin with TLS, no proxies, no redirect following."""

    def __init__(
        self,
        api_url: str = DEFAULT_API_URL,
        *,
        allow_loopback_http: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_url = validate_api_url(api_url, allow_loopback_http=allow_loopback_http)
        self._http = httpx.Client(
            headers={"Authorization": f"Bearer {personal_token()}", "Accept-Encoding": "identity"},
            timeout=30.0,
            verify=True,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def __enter__(self) -> SessionClient:
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def _request(
        self, method: str, path: str, *, body: Any = None, params: dict[str, Any] | None = None
    ) -> Any:
        native_path = re.fullmatch(r"/api/employee/sessions(?:/[A-Za-z0-9_-]+)*", path)
        transcript_path = method == "GET" and re.fullmatch(
            r"/api/telemetry/sessions/[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}",
            path,
        )
        if not native_path and not transcript_path:
            raise SessionClientError("invalid_arguments")
        url = self.api_url + path
        if params:
            url += "?" + urlencode(
                {key: value for key, value in params.items() if value is not None}
            )
        try:
            with (
                quiet_transport_logs(),
                self._http.stream(method, url, json=body) as response,
            ):
                if response.status_code in {401, 403}:
                    raise SessionClientError("not_authorized")
                if response.status_code == 404:
                    raise SessionClientError("not_found")
                if response.status_code == 429 or response.status_code >= 500:
                    raise SessionClientError("retryable_request")
                if not 200 <= response.status_code < 300:
                    raise SessionClientError("request_failed")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise SessionClientError("invalid_response")
                length = response.headers.get("content-length")
                if length is not None and (
                    not length.isdecimal() or int(length) > MAX_RESPONSE_BYTES
                ):
                    raise SessionClientError("response_too_large")
                data = bytearray()
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise SessionClientError("response_too_large")
                    data.extend(chunk)
                return json.loads(
                    data,
                    object_pairs_hook=_json_object_pairs,
                    parse_constant=_invalid_constant,
                )
        except SessionClientError:
            raise
        except (httpx.HTTPError, OSError):
            raise SessionClientError("retryable_request") from None
        except (ValueError, UnicodeError, RecursionError):
            raise SessionClientError("invalid_response") from None

    def resolve_reference(self, reference: str) -> list[SessionRecord]:
        """Resolve metadata only, without fetching the supplied URL or any native bytes."""
        if isinstance(reference, str) and "://" not in reference:
            return [self.show_session(reference)]
        try:
            if not isinstance(reference, str) or len(reference) > 2048:
                raise ValueError
            parts = urlsplit(reference)
            if (
                parts.scheme != "https"
                or parts.netloc != "neura.abhirupghosh.com"
                or parts.query
                or parts.fragment
                or any(ord(c) <= 32 or ord(c) >= 127 for c in reference)
            ):
                raise ValueError
            match = re.fullmatch(r"/transcripts/([a-fA-F0-9-]{36})/?", parts.path)
            if match is None:
                raise ValueError
            transcript_id = session_uuid(match[1])
        except (ValueError, TypeError):
            raise SessionClientError("invalid_reference") from None
        source = self._request("GET", f"/api/telemetry/sessions/{transcript_id}")
        if not isinstance(source, dict) or source.get("id") != transcript_id:
            raise SessionClientError("invalid_response")
        try:
            owner = employee_user_id(source.get("user_id"))
        except ValueError:
            raise SessionClientError("invalid_response") from None
        provider, external_id = source.get("tool"), source.get("external_session_id")
        if (
            not isinstance(provider, str)
            or provider not in {"claude", "codex", "grok", "devin"}
            or not isinstance(external_id, str)
            or not 1 <= len(external_id) <= 255
        ):
            raise SessionClientError("invalid_response")
        records: list[SessionRecord] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(100):
            page = self.list_sessions(
                provider=provider, owner_user_id=owner, text=external_id, limit=100, cursor=cursor
            )
            records.extend(
                record
                for record in page["sessions"]
                if str(record.owner_user_id) == owner
                and record.metadata.provider == provider
                and record.metadata.external_session_id == external_id
            )
            cursor = page["next_cursor"]
            if not cursor:
                if not records:
                    raise SessionClientError("no_native_snapshot")
                return records
            if cursor in seen:
                raise SessionClientError("invalid_response")
            seen.add(cursor)
        raise SessionClientError("resolution_incomplete")

    def list_sessions(
        self,
        *,
        repository: str | None = None,
        provider: str | None = None,
        owner_user_id: str | None = None,
        text: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if (
            type(limit) is not int
            or not 1 <= limit <= 100
            or (text is not None and not 1 <= len(text) <= 256)
            or (provider is not None and provider not in {"claude", "codex", "grok", "devin"})
            or (cursor is not None and (not isinstance(cursor, str) or len(cursor) > 256))
        ):
            raise SessionClientError("invalid_arguments")
        try:
            owner = employee_user_id(owner_user_id) if owner_user_id is not None else None
        except ValueError:
            raise SessionClientError("invalid_arguments") from None
        payload = self._request(
            "GET",
            SESSION_PATH,
            params={
                "repository": repository,
                "provider": provider,
                "owner_user_id": owner,
                "text": text,
                "limit": limit,
                "cursor": cursor,
            },
        )
        try:
            records = payload["sessions"]
            next_cursor = payload["next_cursor"]
            if (
                not isinstance(records, list)
                or len(records) > limit
                or (next_cursor is not None and not isinstance(next_cursor, str))
                or (isinstance(next_cursor, str) and len(next_cursor) > 256)
            ):
                raise ValueError
            return {"sessions": [_record(record) for record in records], "next_cursor": next_cursor}
        except (ValueError, TypeError, KeyError):
            raise SessionClientError("invalid_response") from None

    def show_session(self, session_id: str) -> SessionRecord:
        payload = self._request("GET", f"{SESSION_PATH}/{session_uuid(session_id)}")
        record = _record(payload)
        if str(record.id) != session_uuid(session_id):
            raise SnapshotError("integrity_mismatch")
        return record

    def pull_snapshot(self, record: SessionRecord) -> SessionSnapshot:
        payload = self._request("POST", f"{SESSION_PATH}/{record.id}/pull")
        self._bound_record(payload, record)
        try:
            snapshot = validate_native_snapshot(payload["snapshot"])
        except (TypeError, KeyError):
            raise SessionClientError("invalid_response") from None
        if (
            snapshot.metadata() != record.metadata
            or owned_snapshot_id(record.owner_user_id, snapshot) != record.snapshot_id
        ):
            raise SnapshotError("integrity_mismatch")
        return snapshot

    def upload_snapshot(self, snapshot: SessionSnapshot) -> SessionRecord:
        snapshot = validate_native_snapshot(snapshot)
        payload = self._request(
            "POST", SESSION_PATH + "/snapshots", body=snapshot.model_dump(mode="json")
        )
        record = _record(payload)
        if (
            record.metadata != snapshot.metadata()
            or owned_snapshot_id(record.owner_user_id, snapshot) != record.snapshot_id
        ):
            raise SnapshotError("integrity_mismatch")
        return record

    @staticmethod
    def _bound_record(payload: Any, expected: SessionRecord) -> None:
        try:
            record = _record(payload["record"])
            provenance = payload["provenance"]
            if (
                record != expected
                or provenance["source_owner_user_id"] != str(record.owner_user_id)
                or provenance["source_record_id"] != str(record.id)
                or provenance["source_session_id"] != record.metadata.external_session_id
                or provenance["snapshot_id"] != record.snapshot_id
                or provenance["source_hostname"] != record.metadata.source_hostname
                or provenance["captured_at"] != record.metadata.captured_at.isoformat()
                or provenance["stored_at"] != record.created_at.isoformat()
            ):
                raise SnapshotError("integrity_mismatch")
        except (KeyError, TypeError):
            raise SessionClientError("invalid_response") from None

    def prepare_continuation(self, record: SessionRecord) -> None:
        """Ask the server to authorize/audit preparation; local CLI owns actual launch."""
        payload = self._request("POST", f"{SESSION_PATH}/{record.id}/prepare")
        self._bound_record(payload, record)
        try:
            mode = "same_hosted" if record.metadata.provider == "devin" else "fork"
            hosted = mode == "same_hosted"
            if (
                payload["mode"] != mode
                or payload["requires_local_confirmation"] is not (not hosted)
                or payload["requires_recipient_authorization"] is not hosted
            ):
                raise ValueError
            if mode == "same_hosted":
                plan = LaunchPlan.model_validate(payload["launch_plan"])
                if (
                    plan.mode != mode
                    or plan.source_session_id != record.metadata.external_session_id
                    or payload["requires_recipient_authorization"] is not True
                ):
                    raise ValueError
            elif payload["launch_plan"] is not None:
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise SessionClientError("invalid_response") from None
