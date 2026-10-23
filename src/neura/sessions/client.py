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
import random
import re
import shutil
import stat
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import httpx
from pydantic import ValidationError

from neura.sessions.envelope import (
    StreamDecryptor,
    ciphertext_size,
    decode_data_key,
    encrypt_stream,
)
from neura.sessions.models import (
    MAX_ARTIFACTS,
    MAX_EXISTENCE_CHECK_IDS,
    LaunchPlan,
    SessionRecord,
    SessionSnapshot,
    SnapshotManifest,
    employee_user_id,
)
from neura.sessions.security import (
    DiskFiles,
    SnapshotError,
    manifest_of,
    owned_manifest_id,
    validate_git_binding,
    validate_manifest_shape,
    validate_snapshot,
)
from neura.sessions.wire import (
    ADMISSION_HEADER,
    CHILD_SESSIONS_FEATURE,
    CURRENT_WIRE,
    FEATURES_HEADER,
    WIRE_HEADER,
    parse_admission,
)

DEFAULT_API_URL = "https://api.neura.abhirupghosh.com"
MAX_RESPONSE_BYTES = 6 * 1024 * 1024
MAX_OBJECT_ATTEMPTS = 3
# Metadata pages read to find an earlier Git-bound capture of one native session.
MAX_REPOSITORY_LOOKUP_PAGES = 20
SESSION_PATH = "/api/employee/sessions"
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")
# Finalize runs server-side as a job; the CLI polls with bounded backoff until an
# overall deadline sized to the snapshot (512 MiB -> about 13.5 minutes).
FINALIZE_BASE_DEADLINE_SECONDS = 300.0
FINALIZE_SECONDS_PER_MIB = 1.0
FINALIZE_MAX_POLL_SECONDS = 15.0
FINALIZE_MAX_REQUESTS = 3
# Throttling: a 429 whose code is not QUOTA_CODE came from the API's rate limiter,
# before any handler ran, so the same call is always safe to send again. Each wait
# honors Retry-After (at least THROTTLE_MIN_WAIT_SECONDS plus up to 1 s of jitter) or,
# without it, backs off exponentially with jitter; no single wait exceeds
# THROTTLE_MAX_WAIT_SECONDS. One call stops waiting before its waits would pass
# THROTTLE_CALL_BUDGET_SECONDS (so it rides out at least two minutes of throttling),
# and one upload or pull before all of its calls' waits would pass
# THROTTLE_OPERATION_BUDGET_SECONDS. That budget spans every attempt the publisher
# makes for one snapshot (it passes one ThrottleBudget to each), and finalize's
# throttled waits also count against its own deadline.
THROTTLE_MIN_WAIT_SECONDS = 1.0
THROTTLE_MAX_WAIT_SECONDS = 60.0
THROTTLE_CALL_BUDGET_SECONDS = 180.0
THROTTLE_OPERATION_BUDGET_SECONDS = 600.0
# The route's own 429: too many unfinished uploads. Waiting seconds does not free a
# slot (uploads finishing or expiring does), so it is never retried within a session.
QUOTA_CODE = "upload_quota_exceeded"
RATE_LIMITED_CODE = "rate_limited"
_ERRORS = {
    "invalid_api_url": "Use a credential-free HTTPS API origin without a path or query.",
    "missing_personal_token": (
        "No personal Neura API token found. Checked: the NEURA_API_TOKEN environment "
        "variable and ~/.config/neura/api-token (owner-only, mode 600). Set one of them "
        "(NEURA_BEARER in ~/.neura/neura.env is the MCP's copy and is not read here)."
    ),
    "insecure_token_file": (
        "~/.config/neura/api-token must be a regular file you own with no group/other "
        "access (chmod 600); refusing to read it."
    ),
    "invalid_token_file": (
        "~/.config/neura/api-token does not hold a valid token (printable ASCII, no "
        "whitespace, at most 4096 characters)."
    ),
    "invalid_session_id": (
        "Use a server session UUID, a provider session ID, or a native transcript path."
    ),
    "request_failed": "Neura request failed; no remote diagnostics were displayed.",
    "not_authorized": "A verified active employee's personal Neura token is required.",
    "forbidden": "Neura refused this request for your token (HTTP 403).",
    "not_found": (
        "No session has this server ID. A provider transcript ID or .jsonl path is "
        "resolved by `neura sessions resolve <id-or-path>`."
    ),
    "no_session_for_external_id": (
        "No listed session has this provider session ID (metadata.external_session_id)."
    ),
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
    "no_repository_state": (
        "This session has no repository state; omit --repo/--workspace "
        "(use --scratch-dir to choose the new empty directory)."
    ),
    "finalize_timeout": (
        "Neura is still verifying the upload; run the command again later to resume."
    ),
    "server_upgrade_required": (
        "The Neura server has not been upgraded for this CLI's native-session protocol "
        "(version-two routes are missing); retry after the server deploy."
    ),
}


def finalize_deadline_seconds(total_bytes: int) -> float:
    return FINALIZE_BASE_DEADLINE_SECONDS + FINALIZE_SECONDS_PER_MIB * max(0, total_bytes) / (
        1024 * 1024
    )


# A failed request's server error code (``{"detail": {"code": ...}}``), kept so an
# operator can tell e.g. object_storage_unavailable from upload_quota_exceeded. Read
# from a bounded body and kept only in the constant-code shape: never text or URLs.
MAX_ERROR_BODY_BYTES = 4096
_SERVER_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")


class SessionClientError(ValueError):
    """Public constant messages only, never native/provider exception text.

    ``server_code`` is the constant error code the server answered with, if any.
    ``rate_limited``: the API's rate limiter refused the request (``retry_after`` is
    its bounded Retry-After); ``throttle_exhausted``: the client already waited out
    its throttle budget for this call, so callers must not repeat it now.
    """

    def __init__(
        self,
        code: str,
        *,
        server_code: str | None = None,
        retry_after: float | None = None,
        rate_limited: bool = False,
    ) -> None:
        self.code = code if code in _ERRORS else "invalid_response"
        self.server_code = (
            server_code
            if isinstance(server_code, str) and _SERVER_CODE.fullmatch(server_code)
            else None
        )
        self.retry_after = retry_after
        self.rate_limited = rate_limited
        self.throttle_exhausted = False
        super().__init__(_ERRORS[self.code])

    @property
    def retry_in_session(self) -> bool:
        """A transient failure worth repeating now: never the upload quota (it frees
        only as uploads finish or expire) and never throttling whose wait is spent."""
        return (
            self.code == "retryable_request"
            and self.server_code != QUOTA_CODE
            and not self.throttle_exhausted
        )


class FinalizeRejectedError(SnapshotError):
    """The server's finalize refused the uploaded snapshot with this constant code
    (a content verdict it recorded on the upload, not a local validation error).

    ``admission``: the admission identity of the worker build that reached the
    verdict, from the failed finalize payload (never a response header: the API that
    reports it may run another build), or None when the server named none.
    """

    def __init__(self, code: str, admission: str | None = None) -> None:
        super().__init__(code)
        self.admission = admission


@dataclass
class ThrottleBudget:
    """Seconds one upload or pull has spent waiting on throttling, across all of its
    calls (and, when the caller passes the same budget, all of its attempts)."""

    waited: float = 0.0


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """A delta-seconds ``Retry-After`` capped at THROTTLE_MAX_WAIT_SECONDS, else None
    (an HTTP-date or anything malformed falls back to the client's own backoff)."""
    value = response.headers.get("retry-after", "").strip()
    if not value or len(value) > 6 or not value.isascii() or not value.isdigit():
        return None
    return min(float(value), THROTTLE_MAX_WAIT_SECONDS)


def _throttle_delay(retry_after: float | None, attempt: int) -> float:
    """Seconds to wait before throttled attempt ``attempt + 1`` (``attempt`` >= 1)."""
    if retry_after is not None:
        wait = max(retry_after, THROTTLE_MIN_WAIT_SECONDS) + random.uniform(0.0, 1.0)
        return min(wait, THROTTLE_MAX_WAIT_SECONDS)
    # Equal jitter: half the doubling ceiling plus a random share of the other half.
    ceiling = min(THROTTLE_MAX_WAIT_SECONDS, 2.0 ** min(attempt, 16))
    return ceiling / 2 + random.uniform(0.0, ceiling / 2)


def _server_error_code(response: httpx.Response) -> str | None:
    """The constant ``detail.code`` of an error response, else None (never raises)."""
    try:
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=MAX_ERROR_BODY_BYTES):
            data.extend(chunk)
            if len(data) > MAX_ERROR_BODY_BYTES:
                return None
        detail = json.loads(data).get("detail")
        code = detail.get("code") if isinstance(detail, dict) else None
    except Exception:
        return None
    return code if isinstance(code, str) and _SERVER_CODE.fullmatch(code) else None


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


TOKEN_FILE = Path("~/.config/neura/api-token")


def _token_file_value() -> str:
    """The token in ~/.config/neura/api-token, or "" when absent; refuses any file a
    different user owns or that grants group/other access."""
    path = TOKEN_FILE.expanduser()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return ""
    except OSError:
        raise SessionClientError("insecure_token_file") from None
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 8192
        ):
            raise SessionClientError("insecure_token_file")
        return os.read(fd, 8192).decode("ascii", "replace").strip()
    finally:
        os.close(fd)


def personal_token() -> str:
    """NEURA_API_TOKEN, else the owner-only ~/.config/neura/api-token."""
    token = os.environ.get("NEURA_API_TOKEN", "")
    missing = "missing_personal_token"
    if not token:
        token, missing = _token_file_value(), "invalid_token_file"
        if not token and not TOKEN_FILE.expanduser().exists():
            missing = "missing_personal_token"
    if not token or len(token) > 4096 or any(ord(char) <= 32 or ord(char) >= 127 for char in token):
        raise SessionClientError(missing)
    return token


def session_uuid(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise SessionClientError("invalid_session_id") from None


def external_session_reference(reference: str) -> str:
    """The session ID a CLI reference names: a native transcript path
    (``.../<id>.jsonl``, Codex ``rollout-<ts>-<uuid>.jsonl[.zst]``) yields its ID,
    anything else is taken as-is. Never reads the path."""
    if not isinstance(reference, str):
        raise SessionClientError("invalid_session_id")
    value = reference.strip()
    if value.endswith((".jsonl", ".jsonl.zst")) or "/" in value:
        suffix = ".jsonl.zst" if value.endswith(".jsonl.zst") else ".jsonl"
        value = Path(value).name.removesuffix(suffix)
        tail = re.search(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$", value)
        if value.startswith("rollout-") and tail:
            value = tail[0]
    if not 1 <= len(value) <= 255 or any(ord(c) <= 32 or ord(c) >= 127 for c in value):
        raise SessionClientError("invalid_session_id")
    return value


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


def _object_url(value: Any, *, allow_loopback_http: bool) -> str:
    """Accept a presigned object URL without echoing it in any error."""
    try:
        if not isinstance(value, str) or len(value) > 8192:
            raise ValueError
        if any(ord(char) <= 32 or ord(char) >= 127 for char in value):
            raise ValueError
        parts = urlsplit(value)
        if not parts.hostname or parts.username is not None or parts.password is not None:
            raise ValueError
        if parts.scheme == "https":
            return value
        if parts.scheme == "http" and allow_loopback_http:
            host = parts.hostname
            try:
                loopback = ipaddress.ip_address(host).is_loopback
            except ValueError:
                loopback = host.lower() == "localhost"
            if loopback:
                return value
        raise ValueError
    except (ValueError, TypeError):
        raise SessionClientError("invalid_response") from None


def _spooled_type() -> Any:
    try:
        from neura.sessions.capture import SpooledSnapshot
    except ImportError:
        raise SessionClientError("capability_unavailable") from None
    return SpooledSnapshot


def validate_native_files(manifest: Any, files: Any) -> SnapshotManifest:
    """Version-two counterpart of validate_native_snapshot over disk-backed files.

    One streaming pass: the provider check extends the security admission
    (security._check_files refuses a checker that is not a NativeSessionCheck), so a
    separate security-only pass first would only read every artifact twice.
    """
    try:
        from neura.sessions.providers import validate_provider_files
    except ImportError:
        raise SessionClientError("capability_unavailable") from None
    return validate_provider_files(manifest, files)


class _ObjectTransport:
    """Second HTTP client for presigned object URLs: never carries the Neura token."""

    def __init__(self, transport: httpx.BaseTransport | None, allow_loopback_http: bool) -> None:
        self.allow_loopback_http = allow_loopback_http
        self._http = httpx.Client(
            headers={"Accept-Encoding": "identity"},
            timeout=httpx.Timeout(60.0, connect=15.0),
            verify=True,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def put(self, url: str, body: Iterator[bytes], *, length: int, content_type: str) -> None:
        url = _object_url(url, allow_loopback_http=self.allow_loopback_http)
        try:
            with quiet_transport_logs():
                response = self._http.put(
                    url,
                    content=body,
                    headers={"Content-Type": content_type, "Content-Length": str(length)},
                )
        except (httpx.HTTPError, OSError):
            raise SessionClientError("retryable_request") from None
        if response.status_code == 429 or response.status_code >= 500:
            raise SessionClientError("retryable_request")
        if not 200 <= response.status_code < 300:
            raise SessionClientError("request_failed")

    def get(self, url: str, sink: Any, *, limit: int) -> None:
        url = _object_url(url, allow_loopback_http=self.allow_loopback_http)
        try:
            with quiet_transport_logs(), self._http.stream("GET", url) as response:
                if response.status_code == 429 or response.status_code >= 500:
                    raise SessionClientError("retryable_request")
                if not 200 <= response.status_code < 300:
                    raise SessionClientError("request_failed")
                if response.headers.get("content-encoding", "identity") != "identity":
                    raise SessionClientError("invalid_response")
                received = 0
                for chunk in response.iter_bytes(chunk_size=256 * 1024):
                    received += len(chunk)
                    if received > limit:
                        raise SessionClientError("response_too_large")
                    sink(chunk)
        except SessionClientError:
            raise
        except (httpx.HTTPError, OSError):
            raise SessionClientError("retryable_request") from None


class SessionClient:
    """One fixed authenticated origin with TLS, no proxies, no redirect following."""

    def __init__(
        self,
        api_url: str = DEFAULT_API_URL,
        *,
        allow_loopback_http: bool = False,
        transport: httpx.BaseTransport | None = None,
        object_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_url = validate_api_url(api_url, allow_loopback_http=allow_loopback_http)
        self._objects = _ObjectTransport(object_transport or transport, allow_loopback_http)
        # Throttle waits of the current upload or pull; None outside one (single calls
        # then only have their own budget).
        self._operation_budget: ThrottleBudget | None = None
        # The admission identity (neura.sessions.wire.ADMISSION_HEADER) of the last
        # native-session response; None when that server did not send one.
        self.server_admission: str | None = None
        # Native-session responses received (any status): tells "the server answered
        # without an identity" apart from "no answer".
        self.answers = 0
        self._http = httpx.Client(
            headers={
                "Authorization": f"Bearer {personal_token()}",
                "Accept-Encoding": "identity",
                # Wire negotiation: without it the server withholds what a
                # pre-version-two CLI cannot parse (neura.sessions.wire).
                WIRE_HEADER: str(CURRENT_WIRE),
                # This CLI restores child sessions, interrupted Codex calls and carried
                # Claude workflows; without it the server never offers those rows.
                FEATURES_HEADER: CHILD_SESSIONS_FEATURE,
            },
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
        self._objects.close()

    def shared_throttle(self) -> Any:
        """One throttle budget for several operations (e.g. every sub-agent pull of one
        continue), so together they wait at most THROTTLE_OPERATION_BUDGET_SECONDS."""
        return self._throttle_operation(ThrottleBudget())

    @contextmanager
    def _throttle_operation(self, budget: ThrottleBudget | None = None) -> Iterator[None]:
        """Share one THROTTLE_OPERATION_BUDGET_SECONDS across an upload's or pull's calls
        (``budget``: a caller-held one, so repeated attempts share it too)."""
        outer = self._operation_budget
        if outer is None:
            self._operation_budget = budget if budget is not None else ThrottleBudget()
        try:
            yield
        finally:
            if outer is None:
                self._operation_budget = None

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        params: dict[str, Any] | None = None,
        require_wire: bool = False,
        finalize_deadline: float | None = None,
    ) -> Any:
        """One API call that rides out rate limiting (see THROTTLE_* above).

        Every other failure, including the upload quota's 429, is raised at once.
        ``finalize_deadline`` (a ``time.monotonic()`` value): a throttled wait that
        would pass it raises ``finalize_timeout`` instead of sleeping.
        """
        waited = 0.0
        attempt = 0
        while True:
            try:
                return self._request_once(
                    method, path, body=body, params=params, require_wire=require_wire
                )
            except SessionClientError as exc:
                if not exc.rate_limited:
                    raise
                attempt += 1
                delay = _throttle_delay(exc.retry_after, attempt)
                if finalize_deadline is not None and time.monotonic() + delay > finalize_deadline:
                    raise SessionClientError("finalize_timeout") from None
                operation = self._operation_budget
                if waited + delay > THROTTLE_CALL_BUDGET_SECONDS or (
                    operation is not None
                    and operation.waited + delay > THROTTLE_OPERATION_BUDGET_SECONDS
                ):
                    exc.throttle_exhausted = True
                    raise
                time.sleep(delay)
                waited += delay
                if operation is not None:
                    operation.waited += delay

    def _request_once(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        params: dict[str, Any] | None = None,
        require_wire: bool = False,
    ) -> Any:
        """``require_wire``: the caller only makes sense against a server that speaks
        the current wire (it answers on every route with the wire header); a success
        response without that header is ``server_upgrade_required``."""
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
                if native_path:
                    self.answers += 1
                    self.server_admission = parse_admission(response.headers.get(ADMISSION_HEADER))
                if (
                    response.status_code in {404, 405}
                    and path.startswith(SESSION_PATH + "/v2/")
                    and WIRE_HEADER not in response.headers
                ):
                    # Every route of a wire-2 server stamps the header, so an
                    # unstamped 404 on a /v2 path is a server without those routes.
                    raise SessionClientError("server_upgrade_required")
                if not 200 <= response.status_code < 300:
                    server_code = _server_error_code(response)
                    if response.status_code == 429 and server_code != QUOTA_CODE:
                        # The rate limiter (this server's says "rate_limited"; the
                        # shared one sends no code): safe to repeat after a wait.
                        raise SessionClientError(
                            "retryable_request",
                            server_code=server_code or RATE_LIMITED_CODE,
                            retry_after=_retry_after_seconds(response),
                            rate_limited=True,
                        )
                    if response.status_code == 401:
                        code = "not_authorized"
                    elif response.status_code == 403:
                        code = "forbidden"
                    elif response.status_code == 404:
                        code = "not_found"
                    elif response.status_code == 429 or response.status_code >= 500:
                        code = "retryable_request"
                    else:
                        code = "request_failed"
                    raise SessionClientError(code, server_code=server_code)
                if require_wire and WIRE_HEADER not in response.headers:
                    raise SessionClientError("server_upgrade_required")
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
            return self._resolve_local_reference(reference)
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
            # A child session (a sub-agent thread) is never listed on its own, but a
            # transcript reference names exactly one session.
            page = self.list_sessions(
                provider=provider,
                owner_user_id=owner,
                text=external_id,
                limit=100,
                cursor=cursor,
                include_children=True,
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

    def _resolve_local_reference(self, reference: str) -> list[SessionRecord]:
        """A server UUID, else a provider ``external_session_id`` (a native transcript
        path's file stem): every listed record whose metadata matches, newest first,
        so re-uploads of one native session are all offered for selection."""
        try:
            return [self.show_session(reference)]
        except SessionClientError as error:
            if error.code not in {"not_found", "invalid_session_id"}:
                raise
        return self.resolve_external_id(reference)

    def resolve_external_id(self, reference: str) -> list[SessionRecord]:
        """Records whose provider session ID matches ``reference`` (an ID or path)."""
        records = self.find_by_external_id(external_session_reference(reference))
        if not records:
            raise SessionClientError("no_session_for_external_id")
        return records

    def find_by_external_id(self, external_id: str) -> list[SessionRecord]:
        records: list[SessionRecord] = []
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(100):
            page = self.list_sessions(
                text=external_id, limit=100, cursor=cursor, include_children=True
            )
            records.extend(
                record
                for record in page["sessions"]
                if record.metadata.external_session_id == external_id
            )
            cursor = page["next_cursor"]
            if not cursor:
                return records
            if cursor in seen:
                raise SessionClientError("invalid_response")
            seen.add(cursor)
        raise SessionClientError("resolution_incomplete")

    def find_repository_capture(self, snapshot: Any) -> SessionRecord | None:
        """The Git-bound record that already holds exactly this no-repository capture.

        Deleting a checkout after a Git-bound capture makes the next backfill classify
        the same native files as ``workspace: none``; uploading them again would only
        add a second snapshot that has lost the binding. A record matches only when
        its owner-bound snapshot identity, recomputed locally from the record's own
        metadata plus THIS capture's artifacts, reproduces the record's
        ``snapshot_id``: it stored byte-identical native files (version two binds
        path/sha256/size, version one the bytes themselves). Native content that
        grew since is new history and never matches. Reads list metadata only:
        never pulls, never writes, never sends native bytes. Stops at the first
        no-repository record of the session (newest first) and after
        MAX_REPOSITORY_LOOKUP_PAGES pages, uploading rather than blocking.
        """
        if isinstance(snapshot, SessionSnapshot):
            manifest: Any = manifest_of(snapshot)
        else:
            manifest = getattr(snapshot, "manifest", None)
        if (
            not isinstance(manifest, SnapshotManifest)
            or manifest.workspace is None
            or manifest.provider == "devin"
        ):
            return None
        artifacts = manifest.model_dump()["artifacts"]
        # Version-one rows were inline bodies under the 6 MiB request cap; their
        # identity binds the bytes, read (once, lazily) only for that comparison.
        inline_artifacts: list[list[dict[str, Any]]] = []

        def inline_identity(record: SessionRecord) -> str | None:
            if sum(ref.size_bytes for ref in manifest.artifacts) > MAX_RESPONSE_BYTES:
                return None
            if not inline_artifacts:
                if isinstance(snapshot, SessionSnapshot):
                    inline_artifacts.append(snapshot.model_dump()["artifacts"])
                else:
                    inline_artifacts.append(
                        [
                            {
                                "path": ref.path,
                                "data_base64": base64.b64encode(snapshot.files[ref.path]).decode(
                                    "ascii"
                                ),
                                "sha256": ref.sha256,
                            }
                            for ref in manifest.artifacts
                        ]
                    )
            try:
                legacy = SessionSnapshot.model_validate(
                    {**record.metadata.model_dump(), "artifacts": inline_artifacts[0]}
                )
            except ValidationError:
                return None
            return owned_snapshot_id(record.owner_user_id, legacy)

        def holds(record: SessionRecord) -> bool:
            try:
                candidate = SnapshotManifest.model_validate(
                    {**record.metadata.model_dump(), "artifacts": artifacts}
                )
            except ValidationError:
                return False
            if owned_manifest_id(record.owner_user_id, candidate) == record.snapshot_id:
                return True
            return inline_identity(record) == record.snapshot_id

        cursor: str | None = None
        cursors: set[str] = set()
        for _ in range(MAX_REPOSITORY_LOOKUP_PAGES):
            # A new-CLI call: the no-repository upload it guards needs a wire-2 server,
            # so a server that does not answer with the wire header is reported as
            # server_upgrade_required here, before any upload is attempted.
            # Exact lookup, children included: a sub-agent thread is never listed
            # on its own, but its Git-bound record still holds these files.
            page = self.list_sessions(
                provider=manifest.provider,
                text=manifest.external_session_id,
                limit=100,
                cursor=cursor,
                require_wire=True,
                include_children=True,
            )
            for record in page["sessions"]:
                metadata = record.metadata
                if (
                    metadata.provider != manifest.provider
                    or metadata.external_session_id != manifest.external_session_id
                ):
                    continue
                if metadata.workspace is not None:
                    # Newest first: this session already uploaded without a repository
                    # after any Git-bound capture listed below it, and native history
                    # only grows, so no older record can hold these bytes. Stopping here
                    # keeps an active no-repository session's lookup to one page.
                    return None
                if metadata.git is not None and holds(record):
                    return record
            cursor = page["next_cursor"]
            if not cursor:
                return None
            if cursor in cursors:
                raise SessionClientError("invalid_response")
            cursors.add(cursor)
        # The newest Git-bound records come first, and only the latest can hold these
        # bytes; past the bound, a possible duplicate (labeled, never under a binding)
        # beats never uploading this session again.
        return None

    def list_sessions(
        self,
        *,
        repository: str | None = None,
        provider: str | None = None,
        owner_user_id: str | None = None,
        text: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        require_wire: bool = False,
        include_children: bool = False,
    ) -> dict[str, Any]:
        """``include_children``: an exact lookup of one session (``text`` is its
        whole external session ID); a server that predates child sessions refuses the
        filter, and the lookup is repeated without it (that server lists them all)."""
        if include_children:
            try:
                return self._list_sessions(
                    repository=repository,
                    provider=provider,
                    owner_user_id=owner_user_id,
                    text=text,
                    limit=limit,
                    cursor=cursor,
                    require_wire=require_wire,
                    _children="true",
                )
            except SessionClientError as error:
                if error.code != "request_failed":
                    raise
        return self._list_sessions(
            repository=repository,
            provider=provider,
            owner_user_id=owner_user_id,
            text=text,
            limit=limit,
            cursor=cursor,
            require_wire=require_wire,
        )

    def _list_sessions(
        self,
        *,
        repository: str | None = None,
        provider: str | None = None,
        owner_user_id: str | None = None,
        text: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
        require_wire: bool = False,
        _children: str | None = None,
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
                "include_children": _children,
            },
            require_wire=require_wire,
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

    def session_children(self, session_id: str) -> dict[str, Any] | None:
        """The sub-agent and workflow sessions shown inside this one, or None from a
        server that predates them."""
        try:
            payload = self._request(
                "GET", f"{SESSION_PATH}/v2/{session_uuid(session_id)}/children", require_wire=True
            )
        except SessionClientError as error:
            if error.code == "server_upgrade_required":
                return None
            raise
        children = payload.get("children") if isinstance(payload, dict) else None
        if not isinstance(children, list) or len(children) > 4096:
            raise SessionClientError("invalid_response")
        return {"parent": payload.get("parent"), "children": children}

    def show_session(self, session_id: str) -> SessionRecord:
        payload = self._request("GET", f"{SESSION_PATH}/{session_uuid(session_id)}")
        record = _record(payload)
        if str(record.id) != session_uuid(session_id):
            raise SnapshotError("integrity_mismatch")
        return record

    def upload_snapshot(
        self, snapshot: Any, *, throttle_budget: ThrottleBudget | None = None
    ) -> SessionRecord:
        """Version-one inline upload for SessionSnapshot; version-two objects for spools.

        ``throttle_budget``: pass the same one to every attempt of one snapshot so all
        of them share THROTTLE_OPERATION_BUDGET_SECONDS of throttle waits.
        """
        with self._throttle_operation(throttle_budget):
            if isinstance(snapshot, SessionSnapshot | Mapping):
                return self._upload_inline(snapshot)
            if not isinstance(snapshot, _spooled_type()):
                raise SessionClientError("invalid_arguments")
            return self._upload_objects(snapshot)

    def existing_snapshots(self, snapshot_ids: list[str]) -> tuple[str, frozenset[str]]:
        """``POST /v2/uploads/exists``: the caller's own user ID and which of up to
        MAX_EXISTENCE_CHECK_IDS owner-bound snapshot IDs it already holds as records.

        An empty list only learns the owner ID (needed to compute owner-bound IDs).
        A server without the route answers an unstamped 404, raised as
        ``server_upgrade_required``; callers fall back to one ``begin`` per capture.
        """
        if (
            not isinstance(snapshot_ids, list)
            or len(snapshot_ids) > MAX_EXISTENCE_CHECK_IDS
            or len(set(snapshot_ids)) != len(snapshot_ids)
            or not all(
                isinstance(value, str) and _SNAPSHOT_ID.fullmatch(value) for value in snapshot_ids
            )
        ):
            raise SessionClientError("invalid_arguments")
        payload = self._request(
            "POST",
            SESSION_PATH + "/v2/uploads/exists",
            body={"snapshot_ids": snapshot_ids},
            require_wire=True,
        )
        try:
            if not isinstance(payload, dict) or set(payload) != {"owner_user_id", "existing"}:
                raise ValueError
            owner = employee_user_id(payload["owner_user_id"])
            existing = payload["existing"]
            asked = set(snapshot_ids)
            if (
                not isinstance(existing, list)
                or len(set(existing)) != len(existing)
                or any(not isinstance(value, str) or value not in asked for value in existing)
            ):
                raise ValueError
        except (ValueError, TypeError):
            raise SessionClientError("invalid_response") from None
        return owner, frozenset(existing)

    def _check_object_record(self, record: SessionRecord, manifest: SnapshotManifest) -> None:
        if (
            record.metadata != manifest.metadata()
            or owned_manifest_id(record.owner_user_id, manifest) != record.snapshot_id
        ):
            raise SnapshotError("integrity_mismatch")

    def _retrying(self, operation: Any) -> Any:
        """Repeat a transient failure (5xx, network, object-store 429) a few times.

        Rate limiting was already waited out inside ``_request``; a throttle-exhausted
        error and the upload quota are raised at once instead of multiplying waits.
        """
        for attempt in range(MAX_OBJECT_ATTEMPTS):
            try:
                return operation()
            except SessionClientError as exc:
                if not exc.retry_in_session or attempt == MAX_OBJECT_ATTEMPTS - 1:
                    raise
                time.sleep(2**attempt)
        raise SessionClientError("retryable_request")

    def _upload_objects(self, spooled: Any) -> SessionRecord:
        manifest = validate_native_files(spooled.manifest, spooled.files)
        if manifest.provider == "devin":
            raise SessionClientError("invalid_arguments")
        payload = self._request(
            "POST", SESSION_PATH + "/v2/uploads", body=manifest.model_dump(mode="json")
        )
        try:
            status = payload["status"]
            if status == "exists":
                record = _record(payload["record"])
                self._check_object_record(record, manifest)
                return record
            if status == "finalizing":
                resumed = session_uuid(payload["upload_id"])
            elif status != "pending":
                raise ValueError
            else:
                resumed = None
        except (KeyError, TypeError, ValueError, AttributeError):
            raise SessionClientError("invalid_response") from None
        total = sum(ref.size_bytes for ref in manifest.artifacts)
        if resumed is not None:
            record = self._finalize(resumed, total)
            self._check_object_record(record, manifest)
            return record
        try:
            upload_id = session_uuid(payload["upload_id"])
            data_key = decode_data_key(payload["data_key"])
            artifacts = payload["artifacts"]
            if not isinstance(artifacts, list) or len(artifacts) != len(manifest.artifacts):
                raise ValueError
            for index, (entry, ref) in enumerate(zip(artifacts, manifest.artifacts, strict=True)):
                if (
                    entry.get("index") != index
                    or entry.get("path") != ref.path
                    or entry.get("sha256") != ref.sha256
                    or entry.get("size_bytes") != ref.size_bytes
                    or entry.get("ciphertext_bytes") != ciphertext_size(ref.size_bytes)
                ):
                    raise ValueError
        except (KeyError, TypeError, ValueError, AttributeError):
            raise SessionClientError("invalid_response") from None
        base = f"{SESSION_PATH}/v2/uploads/{upload_id}/artifacts"
        for index, ref in enumerate(manifest.artifacts):

            def send(index: int = index, ref: Any = ref) -> None:
                presign = self._request("POST", f"{base}/{index}/presign")
                expected = ciphertext_size(ref.size_bytes)
                try:
                    url = presign["url"]
                    content_type = presign["headers"]["Content-Type"]
                    if presign["ciphertext_bytes"] != expected or content_type != (
                        "application/octet-stream"
                    ):
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    raise SessionClientError("invalid_response") from None
                source = spooled.files.path_of(ref.path)
                descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(descriptor, "rb") as stream:
                    body = encrypt_stream(
                        stream,
                        ref.size_bytes,
                        data_key=data_key,
                        upload_id=upload_id,
                        index=index,
                        path=ref.path,
                    )
                    self._objects.put(url, body, length=expected, content_type=content_type)
                result = self._request("POST", f"{base}/{index}/complete")
                if not isinstance(result, dict) or result.get("verified") is not True:
                    raise SessionClientError("invalid_response")

            self._retrying(send)
        record = self._finalize(upload_id, total)
        self._check_object_record(record, manifest)
        return record

    def _finalize(self, upload_id: str, total_bytes: int) -> SessionRecord:
        """Request finalize and poll its status; safe to repeat (server-side idempotent)."""
        path = f"{SESSION_PATH}/v2/uploads/{upload_id}/finalize"
        deadline = time.monotonic() + finalize_deadline_seconds(total_bytes)

        def call(method: str) -> Any:
            # Throttle waits count against the deadline: checked before every poll and
            # before every throttled wait inside one, so a throttled finalize never
            # holds the caller (a watcher's loop) past it.
            if time.monotonic() >= deadline:
                raise SessionClientError("finalize_timeout")
            return self._retrying(lambda: self._request(method, path, finalize_deadline=deadline))

        payload = call("POST")
        requests, delay = 1, 1.0
        while True:
            try:
                status = payload["status"]
                if payload["upload_id"] != upload_id:
                    raise ValueError
                if status == "finalized":
                    return _record(payload["record"])
                if status == "failed":
                    code = payload["code"]
                    if isinstance(code, str) and SnapshotError(code).code == code:
                        raise FinalizeRejectedError(code, parse_admission(payload.get("admission")))
                    raise SessionClientError("request_failed")
                if status not in {"pending", "finalizing"}:
                    raise ValueError
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                if isinstance(exc, SnapshotError | SessionClientError):
                    raise
                raise SessionClientError("invalid_response") from None
            if time.monotonic() + delay > deadline:
                raise SessionClientError("finalize_timeout")
            time.sleep(delay)
            delay = min(delay * 2, FINALIZE_MAX_POLL_SECONDS)
            if status == "pending":
                # A transient server-side failure released the claim: ask again (bounded).
                requests += 1
                if requests > FINALIZE_MAX_REQUESTS:
                    raise SessionClientError("retryable_request")
                payload = call("POST")
            else:
                payload = call("GET")

    def pull_snapshot(self, record: SessionRecord, *, spool_parent: Path | None = None) -> Any:
        """Return a validated SessionSnapshot (inline rows) or SpooledSnapshot (objects)."""
        with self._throttle_operation():
            return self._pull_snapshot(record, spool_parent=spool_parent)

    def _pull_snapshot(self, record: SessionRecord, *, spool_parent: Path | None) -> Any:
        payload = self._request("POST", f"{SESSION_PATH}/v2/{record.id}/pull")
        self._bound_record(payload, record)
        try:
            transport = payload["transport"]
        except (KeyError, TypeError):
            raise SessionClientError("invalid_response") from None
        if transport == 1:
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
        if transport != 2:
            raise SessionClientError("invalid_response")
        try:
            artifacts = payload["artifacts"]
            if not isinstance(artifacts, list) or len(artifacts) > MAX_ARTIFACTS:
                raise ValueError
            for index, entry in enumerate(artifacts):
                if entry["index"] != index or entry["ciphertext_bytes"] != ciphertext_size(
                    entry["size_bytes"]
                ):
                    raise ValueError
            manifest = validate_manifest_shape(
                {
                    **record.metadata.model_dump(mode="json"),
                    "artifacts": [
                        {key: entry[key] for key in ("path", "sha256", "size_bytes")}
                        for entry in artifacts
                    ],
                }
            )
            data_key = decode_data_key(payload["data_key"])
            upload_id = session_uuid(payload["upload_id"])
        except (KeyError, TypeError, ValueError):
            raise SessionClientError("invalid_response") from None
        if owned_manifest_id(record.owner_user_id, manifest) != record.snapshot_id:
            raise SnapshotError("integrity_mismatch")
        spooled_type = _spooled_type()
        root = Path(tempfile.mkdtemp(prefix="neura-native-pull-", dir=spool_parent))
        try:
            for index, ref in enumerate(manifest.artifacts):
                target = root / ref.path

                def fetch(index: int = index, ref: Any = ref, target: Path = target) -> None:
                    presign = self._request(
                        "POST", f"{SESSION_PATH}/v2/{record.id}/artifacts/{index}/download"
                    )
                    try:
                        url = presign["url"]
                    except (KeyError, TypeError):
                        raise SessionClientError("invalid_response") from None
                    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    with suppress(FileNotFoundError):
                        target.unlink()
                    descriptor = os.open(
                        target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
                    )
                    decryptor = StreamDecryptor(
                        data_key=data_key,
                        upload_id=upload_id,
                        index=index,
                        path=ref.path,
                        plaintext_size=ref.size_bytes,
                    )
                    with os.fdopen(descriptor, "wb") as stream:

                        def sink(piece: bytes) -> None:
                            for chunk in decryptor.feed(piece):
                                stream.write(chunk)

                        self._objects.get(url, sink, limit=ciphertext_size(ref.size_bytes))
                    decryptor.finish(ref.sha256)

                self._retrying(fetch)
            files = DiskFiles(root, tuple(ref.path for ref in manifest.artifacts))
            validate_native_files(manifest, files)
            return spooled_type(manifest, root)
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise

    def _upload_inline(self, snapshot: Any) -> SessionRecord:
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
