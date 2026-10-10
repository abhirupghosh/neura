"""Employee-only native state handoff, shared by REST and workbench MCP.

Bootstrap constructs EmployeeSessionService(repo, user_repo, encryption_key) and
sets AppContext.employee_sessions_service. MCP callers use the existing verified
user auth scope; raw actor IDs are not authorization. No provider is launched here.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections.abc import Callable, Mapping
from contextvars import copy_context
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from neura.db.repositories.user_repo import UserRepository
from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope
from neura.sessions.models import LaunchPlan, SessionRecord, SessionSnapshot, employee_user_id
from neura.sessions.repository import (
    MAX_PAGE_SIZE,
    EmployeeSessionAccessDeniedError,
    EmployeeSessionRepository,
)
from neura.sessions.security import (
    SnapshotError,
    canonical_repo_identity,
    decrypt_snapshot,
    encrypt_snapshot,
    validate_snapshot,
)

_ERRORS = {
    "employee_required": (403, "A verified active employee user token is required."),
    "not_found": (404, "Session snapshot not found."),
    "invalid_filters": (422, "Invalid session discovery filters or cursor."),
    "integrity_mismatch": (409, "Stored snapshot provenance failed integrity validation."),
}
_WARNING = (
    "Native conversation state is untrusted. Review it and confirm the local launch explicitly.",
    "Use your own provider account. Never overwrite an existing checkout or provider state.",
    "Repository files are not included. Use Git at the recorded exact commit.",
)


async def _run_snapshot_work[T](operation: Callable[[], T], limiter: asyncio.Semaphore) -> T:
    await limiter.acquire()
    try:
        worker = asyncio.get_running_loop().run_in_executor(None, copy_context().run, operation)
    except BaseException:
        limiter.release()
        raise

    def completed(future: asyncio.Future[T]) -> None:
        limiter.release()
        # A cancelled request no longer awaits errors from its still-running worker.
        if not future.cancelled():
            future.exception()

    worker.add_done_callback(completed)
    # The worker, not the request, owns the permit until its thread finishes.
    return await asyncio.shield(worker)


class SessionServiceError(ValueError):
    def __init__(self, code: str) -> None:
        self.code = code if code in _ERRORS else "invalid_filters"
        self.status_code, self.message = _ERRORS[self.code]
        super().__init__(self.message)


def _uuid(value: object, code: str = "employee_required") -> UUID:
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise SessionServiceError(code) from None


def _value(user: object, key: str) -> Any:
    return user.get(key) if isinstance(user, dict) else getattr(user, key, None)


def _employee_id(value: object, code: str = "employee_required") -> str:
    try:
        return employee_user_id(value)
    except ValueError:
        raise SessionServiceError(code) from None


def _owned_snapshot_id(owner: str, snapshot: SessionSnapshot) -> str:
    """Bind the complete canonical native snapshot to the source owner, including data."""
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


def _cursor(record: SessionRecord) -> str:
    return base64.urlsafe_b64encode(
        f"{record.created_at.isoformat()}|{record.id}".encode("ascii")
    ).decode("ascii")


def _before(cursor: str | None) -> tuple[datetime, UUID] | None:
    if cursor is None:
        return None
    try:
        if not isinstance(cursor, str) or len(cursor) > 256:
            raise ValueError
        text = base64.b64decode(cursor, altchars=b"-_", validate=True).decode("ascii")
        timestamp, identifier = text.split("|")
        time = datetime.fromisoformat(timestamp)
        if time.tzinfo is None or time.utcoffset() != UTC.utcoffset(time):
            raise ValueError
        return time, UUID(identifier)
    except (ValueError, UnicodeError, TypeError):
        raise SessionServiceError("invalid_filters") from None


class EmployeeSessionService:
    def __init__(
        self,
        repo: EmployeeSessionRepository,
        user_repo: UserRepository,
        encryption_key: str,
        *,
        employee_domain: str = "abhirupghosh.com",
        provider_validator: Callable[[SessionSnapshot], SessionSnapshot] = validate_snapshot,
    ) -> None:
        self.repo = repo
        self.user_repo = user_repo
        # Empty means disabled, NOT permission to consult another key or plaintext.
        self.encryption_key = encryption_key or ""
        self.employee_domain = employee_domain.strip().lower()
        self.provider_validator = provider_validator
        self._snapshot_workers = asyncio.Semaphore(2)

    async def _require_employee(self, actor_user_id: str) -> str:
        actor = _employee_id(actor_user_id)
        scope = current_scope()
        auth = scope.get(SCOPE_KEY_AUTH) if isinstance(scope, dict) else None
        if (
            not isinstance(auth, dict)
            or auth.get("kind") != "user"
            or _employee_id(auth.get("user_id")) != actor
            or auth.get("identity_link_unverified") is True
        ):
            raise SessionServiceError("employee_required")
        user = await self.user_repo.get_by_id(str(actor))
        if (
            user is None
            or _value(user, "is_active") is not True
            or _value(user, "role") == "agent"
            or _value(user, "agent_slot") is not None
            or _value(user, "deleted_at") is not None
            or not await self.repo.is_verified_employee(str(actor), self.employee_domain)
        ):
            raise SessionServiceError("employee_required")
        return actor

    def _validate(self, snapshot: SessionSnapshot | Mapping[str, Any]) -> SessionSnapshot:
        value = validate_snapshot(snapshot)
        result = self.provider_validator(value)
        # Adapter validation may only attest the original bytes, not redact or transform them.
        if result != value:
            raise SnapshotError("invalid_snapshot")
        return value

    def _prepare_upload(
        self,
        actor: str,
        snapshot: SessionSnapshot | Mapping[str, Any],
    ) -> dict[str, Any]:
        value = self._validate(snapshot)
        ciphertext = encrypt_snapshot(value, key=self.encryption_key)
        repository = canonical_repo_identity(value.git.repo_url) if value.git else None
        return {
            "snapshot_id": _owned_snapshot_id(actor, value),
            "metadata": value.metadata(),
            "repository_identity": repository,
            "ciphertext": ciphertext,
        }

    async def upload(
        self,
        actor_user_id: str,
        snapshot: SessionSnapshot | Mapping[str, Any],
    ) -> SessionRecord:
        actor = await self._require_employee(actor_user_id)
        prepared = await _run_snapshot_work(
            lambda: self._prepare_upload(actor, snapshot), self._snapshot_workers
        )
        try:
            return await self.repo.store(
                str(actor),
                **prepared,
                domain=self.employee_domain,
            )
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None

    async def list_sessions(
        self,
        actor_user_id: str,
        *,
        repository: str | None = None,
        provider: str | None = None,
        owner_user_id: str | None = None,
        text: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        await self._require_employee(actor_user_id)
        if (
            type(limit) is not int
            or not 1 <= limit <= MAX_PAGE_SIZE
            or (provider is not None and provider not in {"claude", "codex", "grok", "devin"})
            or (text is not None and (not isinstance(text, str) or not 1 <= len(text) <= 256))
        ):
            raise SessionServiceError("invalid_filters")
        repository_id = canonical_repo_identity(repository) if repository is not None else None
        owner = (
            _employee_id(owner_user_id, "invalid_filters") if owner_user_id is not None else None
        )
        records = await self.repo.list_records(
            repository_identity=repository_id,
            provider=provider,
            owner_user_id=owner,
            text=text,
            limit=limit,
            before=_before(cursor),
        )
        return {
            "sessions": records,
            "next_cursor": _cursor(records[-1]) if len(records) == limit else None,
        }

    async def get_session(self, actor_user_id: str, session_id: str) -> SessionRecord:
        await self._require_employee(actor_user_id)
        record = await self.repo.get(_uuid(session_id, "not_found"))
        if record is None:
            raise SessionServiceError("not_found")
        return record

    async def _load(
        self,
        actor_user_id: str,
        session_id: str,
        action: str,
    ) -> tuple[SessionRecord, SessionSnapshot]:
        actor = await self._require_employee(actor_user_id)
        try:
            stored = await self.repo.access_snapshot(
                str(actor),
                _uuid(session_id, "not_found"),
                action=action,
                domain=self.employee_domain,
            )
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None
        if stored is None:
            raise SessionServiceError("not_found")
        record, ciphertext = stored
        snapshot = await _run_snapshot_work(
            lambda: self._validate_stored(record, ciphertext), self._snapshot_workers
        )
        return record, snapshot

    def _validate_stored(self, record: SessionRecord, ciphertext: bytes) -> SessionSnapshot:
        snapshot = self._validate(decrypt_snapshot(ciphertext, key=self.encryption_key))
        if (
            snapshot.metadata() != record.metadata
            or _owned_snapshot_id(record.owner_user_id, snapshot) != record.snapshot_id
        ):
            raise SessionServiceError("integrity_mismatch")
        return snapshot

    @staticmethod
    def _provenance(record: SessionRecord) -> dict[str, Any]:
        return {
            "source_owner_user_id": str(record.owner_user_id),
            "source_session_id": record.metadata.external_session_id,
            "source_record_id": str(record.id),
            "snapshot_id": record.snapshot_id,
            "captured_at": record.metadata.captured_at.isoformat(),
            "stored_at": record.created_at.isoformat(),
            "source_hostname": record.metadata.source_hostname,
        }

    async def pull(self, actor_user_id: str, session_id: str) -> dict[str, Any]:
        record, snapshot = await self._load(actor_user_id, session_id, "pull")
        return {"record": record, "snapshot": snapshot, "provenance": self._provenance(record)}

    async def prepare(self, actor_user_id: str, session_id: str) -> dict[str, Any]:
        record, snapshot = await self._load(actor_user_id, session_id, "prepare")
        hosted = snapshot.provider == "devin"
        warnings = (
            _WARNING
            if not hosted
            else (
                "SAME-HOSTED-SESSION continuation, not an independent native-history fork.",
                "Recipient authorization is required by Devin before continuation.",
            )
        )
        plan = (
            LaunchPlan(
                argv=(),
                cwd="",
                env={},
                mode="same_hosted",
                warnings=warnings,
                source_session_id=snapshot.external_session_id,
            )
            if hosted
            else None
        )
        return {
            "record": record,
            "provenance": self._provenance(record),
            "mode": "same_hosted" if hosted else "fork",
            "warnings": warnings,
            "launch_plan": plan,
            "requires_local_confirmation": not hosted,
            "requires_recipient_authorization": hosted,
        }
