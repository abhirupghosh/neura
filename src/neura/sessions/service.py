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
import logging
import re
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Hashable, Iterable, Mapping
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from contextvars import copy_context
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from neura.db.repositories.user_repo import UserRepository
from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope
from neura.sessions.envelope import (
    CHUNK_BYTES,
    StreamDecryptor,
    ciphertext_size,
    encode_data_key,
    new_data_key,
    unwrap_data_key,
    wrap_data_key,
)
from neura.sessions.models import (
    INLINE_TRANSPORT_VERSION,
    MAX_EXISTENCE_CHECK_IDS,
    OBJECT_TRANSPORT_VERSION,
    LaunchPlan,
    SessionRecord,
    SessionSnapshot,
    SnapshotManifest,
    employee_user_id,
)
from neura.sessions.object_store import (
    CONTENT_TYPE as OBJECT_CONTENT_TYPE,
)
from neura.sessions.object_store import (
    PRESIGN_TTL_SECONDS,
    UPLOAD_TTL_SECONDS,
    NativeObjectStore,
    artifact_key,
)
from neura.sessions.repository import (
    KEY_RELEASE_CODE,
    MAX_LIVE_UPLOADS_PER_OWNER,
    MAX_PAGE_SIZE,
    EmployeeSessionAccessDeniedError,
    EmployeeSessionRepository,
    EmployeeSessionTransportError,
    EmployeeSessionUploadQuotaError,
    EmployeeSessionWireError,
    FinalizeState,
    Lineage,
    LineageCandidate,
    ObjectState,
    PendingUpload,
)
from neura.sessions.security import (
    MAX_RECORD_BYTES,
    CheckFactory,
    NativeSessionCheck,
    SnapshotError,
    canonical_repo_identity,
    codex_parent_session,
    decrypt_snapshot,
    encrypt_snapshot,
    owned_manifest_id,
    validate_manifest,
    validate_manifest_shape,
    validate_snapshot,
)
from neura.sessions.streaming import (
    ObjectFiles,
    ObjectReadError,
    log_storage_failure,
    s3_error_code,
)
from neura.sessions.wire import CURRENT_WIRE, admission_identity

logger = logging.getLogger(__name__)
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{64}")
# A native external session ID (``models.SessionId``), for exact lookups.
_EXTERNAL_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
# Claude children travel inside their parent's snapshot, at the paths Claude Code
# itself uses under the session directory: Agent-tool sub-agents at
# ``subagents/agent-<id>.jsonl``, Workflow runs at ``subagents/workflows/<run>/`` (and
# ``workflows/<run>.json``), their agents at ``subagents/workflows/<run>/agent-<id>``.
# Kinds and the run-ID prefix are the telemetry session graph's
# (neura.telemetry.chat_network: SessionKind, CLAUDE_WORKFLOW_RUN_PREFIX).
_CLAUDE_RUN = r"(wf_[A-Za-z0-9_-]+)"
_CLAUDE_CHILD_PATH = re.compile(
    rf"projects/[^/]+/([^/]+)/(?:subagents/(?:workflows/{_CLAUDE_RUN}/)?"
    rf"(?:agent-([A-Za-z0-9_-]+)\.jsonl|journal\.jsonl)|workflows/{_CLAUDE_RUN}\.json)"
)
MAX_LISTED_CHILDREN = 2048

_ERRORS = {
    "employee_required": (403, "A verified active employee user token is required."),
    "not_found": (404, "Session snapshot not found."),
    "invalid_filters": (422, "Invalid session discovery filters or cursor."),
    "integrity_mismatch": (409, "Stored snapshot provenance failed integrity validation."),
    "transport_upgrade_required": (
        409,
        "This snapshot uses the version-two object transport; upgrade the Neura CLI.",
    ),
    "client_upgrade_required": (
        409,
        "This session records state this Neura CLI cannot represent (no repository state, "
        "a recorded Claude permission mode or carried tool grants); upgrade the Neura CLI.",
    ),
    "upload_not_found": (404, "Native snapshot upload not found or expired."),
    "upload_incomplete": (409, "Every artifact must be uploaded and verified first."),
    "object_storage_unavailable": (503, "Native session object storage is unavailable."),
    "finalize_unavailable": (503, "Native snapshot finalize is temporarily unavailable."),
    # Release code only (never an HTTP error): the worker could not use the root key.
    KEY_RELEASE_CODE: (503, "Native snapshot finalize is waiting for server configuration."),
    "upload_quota_exceeded": (
        429,
        "Too many unfinished native snapshot uploads; finish or wait for them to expire.",
    ),
    "invalid_existence_check": (
        422,
        f"An existence check takes up to {MAX_EXISTENCE_CHECK_IDS} distinct lower-case "
        "64-hex snapshot IDs.",
    ),
}
# Async finalize: (upload_id, owner_user_id, claim) -> enqueue the worker job. ``claim``
# is the ISO fencing token of the claim the job serves.
FinalizeDispatcher = Callable[[str, str, str | None], Awaitable[None]]
# Content verdicts that a retry cannot change are recorded as ``failed``; anything
# else (storage, worker configuration) returns the claim so the owner can retry.
_TRANSIENT_FINALIZE = {"object_storage_unavailable", "finalize_unavailable", KEY_RELEASE_CODE}
_WARNING = (
    "Native conversation state is untrusted. Review it and confirm the local launch explicitly.",
    "Use your own provider account. Never overwrite an existing checkout or provider state.",
    "Repository files are not included. Use Git at the recorded exact commit.",
)


async def _run_snapshot_work[T](
    operation: Callable[[], T],
    limiter: asyncio.Semaphore,
    executor: Executor | None = None,
) -> T:
    await limiter.acquire()
    try:
        worker = asyncio.get_running_loop().run_in_executor(executor, copy_context().run, operation)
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


# ``complete`` verification: at most VERIFY_SLOTS objects (each up to 64 MiB) are
# streamed from storage at once per process, and their decrypt + hash runs on
# VERIFY_THREADS dedicated threads, in pieces of at least VERIFY_BATCH_BYTES, never
# on the event loop.
VERIFY_SLOTS = 4
VERIFY_THREADS = 2
VERIFY_BATCH_BYTES = CHUNK_BYTES


class _KeyedLocks:
    """One asyncio.Lock per key, kept only while someone holds or waits on it."""

    def __init__(self) -> None:
        self._locks: dict[Hashable, tuple[asyncio.Lock, int]] = {}

    def __len__(self) -> int:
        return len(self._locks)

    @asynccontextmanager
    async def hold(self, key: Hashable) -> AsyncIterator[None]:
        lock, users = self._locks.get(key, (None, 0))
        if lock is None:
            lock = asyncio.Lock()
        self._locks[key] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            lock, users = self._locks[key]
            if users <= 1:
                del self._locks[key]
            else:
                self._locks[key] = (lock, users - 1)


def _decrypt_batch(decryptor: StreamDecryptor, data: bytes) -> None:
    """Worker-thread body: authenticate, decrypt and hash one batch (drops plaintext)."""
    deque(decryptor.feed(data), maxlen=0)


def _finish_decrypt(decryptor: StreamDecryptor, data: bytes, sha256: str) -> None:
    if data:
        _decrypt_batch(decryptor, data)
    decryptor.finish(sha256)


# Marks a carried Claude Workflow sidecar path (security._CLAUDE_WORKFLOW_RECORD and the
# workflow agents under subagents/workflows/); the same marker repository._child_shaped
# and _PRE_CHILD_ROWS look for.
_WORKFLOW_PATH = "/workflows/wf_"


def _inline_lineage(snapshot: SessionSnapshot) -> Lineage | None:
    """Server-derived linkage of a validated Codex snapshot (from row 0 of its
    rollout, never from client metadata); None for other providers."""
    if snapshot.provider != "codex" or len(snapshot.artifacts) != 1:
        return None
    first = base64.b64decode(snapshot.artifacts[0].data_base64).split(b"\n", 1)[0]
    return Lineage(codex_parent_session(_session_meta(first)))


def _session_meta(line: bytes) -> dict[str, Any]:
    try:
        row = json.loads(line)
        payload = row["payload"]
        if row.get("type") != "session_meta" or not isinstance(payload, dict):
            raise ValueError
        return payload
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise SnapshotError("unsupported_schema") from None


def _claude_children(paths: Iterable[str], captured_at: str) -> list[dict[str, Any]]:
    """Children a Claude snapshot carries, from its server-verified artifact paths.

    Ids and kinds only: names and descriptions stay inside the encrypted files.
    """
    runs: dict[str, dict[str, Any]] = {}
    agents: list[dict[str, Any]] = []
    for path in paths:
        match = _CLAUDE_CHILD_PATH.fullmatch(path)
        if match is None:
            continue
        session, run, agent, record_run = match.groups()
        run = run or record_run
        if run is not None and run not in runs:
            runs[run] = {
                "id": run,
                "kind": "workflow_run",
                "parent_id": session,
                "nickname": None,
                "captured_at": captured_at,
                "carried": True,
            }
        if agent is not None:
            agents.append(
                {
                    "id": agent,
                    "kind": "workflow_agent" if run is not None else "spawned_subagent",
                    "parent_id": run or session,
                    "nickname": None,
                    "captured_at": captured_at,
                    "carried": True,
                }
            )
    return [*runs.values(), *agents][:MAX_LISTED_CHILDREN]


def _prepare_manifest(actor: str, manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Worker-thread body of begin_upload: validate up to MAX_ARTIFACTS refs and bind
    the owned snapshot ID (CPU work on a body of up to 4 MiB)."""
    value = validate_manifest_shape(manifest)
    if value.provider == "devin":
        # Hosted references have no native bytes; they use the inline transport.
        raise SnapshotError("invalid_snapshot")
    return {
        "snapshot_id": owned_manifest_id(actor, value),
        "metadata": value.metadata(),
        "repository_identity": (canonical_repo_identity(value.git.repo_url) if value.git else None),
        "artifacts": [ref.model_dump(mode="json") for ref in value.artifacts],
    }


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
        manifest_checker: CheckFactory = NativeSessionCheck,
        object_store: NativeObjectStore | None = None,
        finalize_dispatcher: FinalizeDispatcher | None = None,
    ) -> None:
        self.repo = repo
        self.user_repo = user_repo
        # Empty means disabled, NOT permission to consult another key or plaintext.
        self.encryption_key = encryption_key or ""
        self.employee_domain = employee_domain.strip().lower()
        self.provider_validator = provider_validator
        self._snapshot_workers = asyncio.Semaphore(2)
        # Streaming per-record validator for version-two finalize; production wires
        # providers.ProviderSessionCheck (security + provider depth in one pass).
        self.manifest_checker = manifest_checker
        self.object_store = object_store
        # None runs finalize inline in the request (tests, no worker queue).
        self.finalize_dispatcher = finalize_dispatcher
        # Finalize streams and validates in memory (never plaintext on disk). Its
        # threads block on the event loop for object reads, so they get a dedicated
        # pool and can never starve the default executor that loop I/O relies on.
        self._finalize_slots = asyncio.Semaphore(2)
        self._finalize_executor = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="neura-native-finalize"
        )
        # ``complete``: one verification per (upload, artifact) at a time (duplicates
        # wait, then see it verified), a few objects streamed at once per process, and
        # the decrypt + hash on its own threads so the event loop never runs it.
        self._verify_locks = _KeyedLocks()
        self._verify_slots = asyncio.Semaphore(VERIFY_SLOTS)
        self._verify_executor = ThreadPoolExecutor(
            max_workers=VERIFY_THREADS, thread_name_prefix="neura-native-verify"
        )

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
        if any(_WORKFLOW_PATH in artifact.path for artifact in value.artifacts):
            # Claude Workflow sidecars are carried by object uploads only: an inline row
            # keeps no plaintext artifact manifest, so the child-session capability gate
            # (repository._child_shaped) could not withhold it from older clients.
            raise SnapshotError("unsafe_path")
        ciphertext = encrypt_snapshot(value, key=self.encryption_key)
        repository = canonical_repo_identity(value.git.repo_url) if value.git else None
        return {
            "snapshot_id": _owned_snapshot_id(actor, value),
            "metadata": value.metadata(),
            "repository_identity": repository,
            "ciphertext": ciphertext,
            "lineage": _inline_lineage(value),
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
        wire: int = CURRENT_WIRE,
        include_children: str | bool | None = None,
        child_capable: bool = True,
    ) -> dict[str, Any]:
        """Discovery. A wire-1 caller never sees records it cannot parse or pull.

        Child sessions (Codex sub-agent threads) are never listed on their own; they
        appear inside their parent (``session_children``). ``include_children``
        ("true") is only for an exact lookup of one session by its external ID (a
        transcript reference, the no-repository dedupe), never for browsing: ``text``
        must then be a whole external session ID, and it matches only that session.
        """
        await self._require_employee(actor_user_id)
        if include_children not in (None, False, True, "true"):
            raise SessionServiceError("invalid_filters")
        children = include_children in (True, "true")
        if children and (
            text is None or not isinstance(text, str) or _EXTERNAL_ID.fullmatch(text) is None
        ):
            raise SessionServiceError("invalid_filters")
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
            legacy_wire=wire < CURRENT_WIRE,
            include_children=children,
            child_capable=child_capable,
        )
        return {
            "sessions": records,
            "next_cursor": _cursor(records[-1]) if len(records) == limit else None,
        }

    async def get_session(
        self,
        actor_user_id: str,
        session_id: str,
        *,
        wire: int = CURRENT_WIRE,
        child_capable: bool = True,
    ) -> SessionRecord:
        await self._require_employee(actor_user_id)
        try:
            record = await self.repo.get(
                _uuid(session_id, "not_found"),
                legacy_wire=wire < CURRENT_WIRE,
                child_capable=child_capable,
            )
        except EmployeeSessionTransportError:
            raise SessionServiceError("transport_upgrade_required") from None
        except EmployeeSessionWireError:
            raise SessionServiceError("client_upgrade_required") from None
        if record is None:
            raise SessionServiceError("not_found")
        return record

    async def _load(
        self,
        actor_user_id: str,
        session_id: str,
        action: str,
        wire: int = CURRENT_WIRE,
        child_capable: bool = True,
    ) -> tuple[SessionRecord, SessionSnapshot | None]:
        actor = await self._require_employee(actor_user_id)
        legacy = wire < CURRENT_WIRE
        try:
            stored = await self.repo.access_snapshot(
                str(actor),
                _uuid(session_id, "not_found"),
                action=action,
                domain=self.employee_domain,
                accept_objects=action == "prepare" and not legacy,
                legacy_wire=legacy,
                child_capable=child_capable,
            )
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None
        except EmployeeSessionTransportError:
            raise SessionServiceError("transport_upgrade_required") from None
        except EmployeeSessionWireError:
            raise SessionServiceError("client_upgrade_required") from None
        if stored is None:
            raise SessionServiceError("not_found")
        record, ciphertext = stored
        if isinstance(ciphertext, ObjectState):
            if action != "prepare":
                raise SessionServiceError("transport_upgrade_required")
            # Object snapshots were byte-verified and validated at finalize; prepare
            # needs only immutable, server-assigned metadata.
            return record, None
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

    async def pull(
        self,
        actor_user_id: str,
        session_id: str,
        *,
        wire: int = CURRENT_WIRE,
        child_capable: bool = True,
    ) -> dict[str, Any]:
        record, snapshot = await self._load(
            actor_user_id, session_id, "pull", wire, child_capable=child_capable
        )
        return {"record": record, "snapshot": snapshot, "provenance": self._provenance(record)}

    async def prepare(
        self,
        actor_user_id: str,
        session_id: str,
        *,
        wire: int = CURRENT_WIRE,
        child_capable: bool = True,
    ) -> dict[str, Any]:
        record, _ = await self._load(
            actor_user_id, session_id, "prepare", wire, child_capable=child_capable
        )
        snapshot = record.metadata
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

    # ------------------------------------------------------------------
    # Version-two object transport (large snapshots; see envelope.py)
    # ------------------------------------------------------------------

    def _require_store(self) -> NativeObjectStore:
        if self.object_store is None:
            raise SessionServiceError("object_storage_unavailable")
        return self.object_store

    def _verify_objects(self, manifest: SnapshotManifest, files: ObjectFiles) -> Lineage | None:
        """Worker-thread body of finalize: one streaming pass per object.

        The canonical entry point hashes every decrypted chunk and feeds it to the
        streaming checker record by record; nothing holds a whole artifact. Returns
        the Codex lineage that same pass derived from row 0 of the verified bytes.
        """
        checks: list[NativeSessionCheck] = []

        def checker(metadata: Any, paths: tuple[str, ...]) -> NativeSessionCheck:
            checks.append(self.manifest_checker(metadata, paths))
            return checks[-1]

        try:
            validate_manifest(manifest, files, checker=checker)
        finally:
            # Closes any object stream a failing validator left open, on this thread.
            files.close()
        if manifest.provider != "codex" or not checks:
            return None
        return Lineage(getattr(checks[-1], "codex_parent", None))

    async def begin_upload(self, actor_user_id: str, manifest: Mapping[str, Any]) -> dict[str, Any]:
        actor = await self._require_employee(actor_user_id)
        self._require_store()
        # Up to 2048 refs: validated off the event loop, bounded like v1 snapshots.
        prepared = await _run_snapshot_work(
            lambda: _prepare_manifest(actor, manifest), self._snapshot_workers
        )
        snapshot_id = prepared["snapshot_id"]
        existing = await self.repo.find_snapshot(actor, snapshot_id)
        if existing is not None:
            return {"status": "exists", "record": existing}
        inflight = await self.repo.find_finalizing_upload(actor, snapshot_id)
        if inflight is not None and not await self._key_hold_satisfiable(actor, inflight):
            # Held for a key problem, but this API's key cannot unwrap it either (the
            # keys were aligned to the worker's value): no key will ever finalize it,
            # so release it to cleanup and start a fresh upload.
            await self.repo.drop_key_hold(actor, inflight)
            inflight = None
        if inflight is not None:
            # A client that timed out while polling resumes instead of re-uploading.
            return {"status": "finalizing", "upload_id": str(inflight)}
        fresh_key = new_data_key()
        wrapped = wrap_data_key(fresh_key, key=self.encryption_key)
        artifacts = prepared["artifacts"]
        # A retry of the same snapshot resumes the owner's unfinished upload (same ID,
        # same data key) instead of opening another one against the live-upload cap.
        # One whose stored key this API cannot unwrap is expired to cleanup; the bound
        # covers every live upload the owner could hold, then a fresh one is created.
        for attempt in range(MAX_LIVE_UPLOADS_PER_OWNER + 1):
            try:
                begun = await self.repo.begin_upload(
                    actor,
                    snapshot_id=snapshot_id,
                    metadata=prepared["metadata"],
                    repository_identity=prepared["repository_identity"],
                    artifacts=artifacts,
                    wrapped_data_key=wrapped,
                    ttl_seconds=UPLOAD_TTL_SECONDS,
                    domain=self.employee_domain,
                    resume=attempt < MAX_LIVE_UPLOADS_PER_OWNER,
                )
            except EmployeeSessionAccessDeniedError:
                raise SessionServiceError("employee_required") from None
            except EmployeeSessionUploadQuotaError:
                raise SessionServiceError("upload_quota_exceeded") from None
            if not begun.resumed:
                data_key = fresh_key
                break
            try:
                data_key = unwrap_data_key(begun.wrapped_data_key, key=self.encryption_key)
            except SnapshotError as exc:
                if exc.code != "invalid_ciphertext":
                    raise  # a missing root key proves nothing about the stored upload
                await self.repo.abandon_upload(actor, begun.id)
                continue
            logger.info("native_session.upload_resumed")
            break
        return {
            "status": "pending",
            "upload_id": str(begun.id),
            "snapshot_id": snapshot_id,
            "data_key": encode_data_key(data_key),
            "chunk_bytes": CHUNK_BYTES,
            "expires_at": begun.expires_at.isoformat(),
            "artifacts": [
                {
                    "index": index,
                    **artifact,
                    "ciphertext_bytes": ciphertext_size(artifact["size_bytes"]),
                }
                for index, artifact in enumerate(begun.artifacts)
            ],
        }

    async def existing_snapshots(
        self, actor_user_id: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Which of up to MAX_EXISTENCE_CHECK_IDS owner-bound snapshot IDs the caller
        already holds as finalized records: one indexed query, owner-scoped in SQL.

        The CLI asks before ``begin`` when its local upload ledger has no entry for a
        capture (a fresh machine, lost state), so a rescan of sessions the server
        already holds needs one call per batch instead of one ``begin`` per session.
        Snapshot IDs are owner-bound, so another employee's record is never matched
        (and cannot be addressed): the answer is a subset of the request, never more.
        An empty list is a valid request; it returns the caller's own user ID, which
        the client needs to compute owner-bound IDs.
        """
        actor = await self._require_employee(actor_user_id)
        ids = payload.get("snapshot_ids") if isinstance(payload, Mapping) else None
        if (
            not isinstance(payload, Mapping)
            or set(payload) != {"snapshot_ids"}
            or not isinstance(ids, list)
            or len(ids) > MAX_EXISTENCE_CHECK_IDS
            or not all(
                isinstance(value, str) and _SNAPSHOT_ID.fullmatch(value) is not None
                for value in ids
            )
            or len(set(ids)) != len(ids)
        ):
            raise SessionServiceError("invalid_existence_check")
        found = await self.repo.existing_snapshot_ids(actor, ids) if ids else set()
        return {"owner_user_id": actor, "existing": [value for value in ids if value in found]}

    async def _pending(self, actor: str, upload_id: str, index: int | None = None) -> Any:
        try:
            upload = await self.repo.get_upload(
                actor, _uuid(upload_id, "upload_not_found"), domain=self.employee_domain
            )
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None
        if upload is None:
            raise SessionServiceError("upload_not_found")
        if index is not None and (type(index) is not int or not 0 <= index < len(upload.artifacts)):
            raise SessionServiceError("upload_not_found")
        return upload

    async def presign_artifact_upload(
        self, actor_user_id: str, upload_id: str, index: int
    ) -> dict[str, Any]:
        actor = await self._require_employee(actor_user_id)
        store = self._require_store()
        upload = await self._pending(actor, upload_id, index)
        artifact = upload.artifacts[index]
        size = ciphertext_size(int(artifact["size_bytes"]))
        url = await store.presign_put(artifact_key(actor, upload.id, index), content_length=size)
        return {
            "url": url,
            "method": "PUT",
            "headers": {"Content-Type": OBJECT_CONTENT_TYPE},
            "ciphertext_bytes": size,
            "expires_in": PRESIGN_TTL_SECONDS,
        }

    async def _decrypt_object(
        self,
        key: str,
        *,
        data_key: bytes,
        upload_id: str,
        index: int,
        artifact: Mapping[str, Any],
    ) -> None:
        """Stream one object (I/O on the loop) and verify it on the verify threads."""
        store = self._require_store()
        loop = asyncio.get_running_loop()
        decryptor = StreamDecryptor(
            data_key=data_key,
            upload_id=upload_id,
            index=index,
            path=artifact["path"],
            plaintext_size=int(artifact["size_bytes"]),
        )
        pending = bytearray()
        try:
            async for piece in store.iter_object(key):
                pending.extend(piece)
                if len(pending) >= VERIFY_BATCH_BYTES:
                    batch = bytes(pending)
                    pending.clear()
                    await loop.run_in_executor(
                        self._verify_executor, _decrypt_batch, decryptor, batch
                    )
        except SnapshotError:
            raise
        except Exception as exc:
            if s3_error_code(exc) in {"NoSuchKey", "404", "NotFound"}:
                raise SessionServiceError("upload_incomplete") from None
            # Without this line every storage failure (even a TypeError in our own
            # reader) was an anonymous 503 on every ``complete``.
            log_storage_failure("native_session.artifact_verify_failed", exc)
            raise SessionServiceError("object_storage_unavailable") from None
        await loop.run_in_executor(
            self._verify_executor, _finish_decrypt, decryptor, bytes(pending), artifact["sha256"]
        )

    async def complete_artifact(
        self, actor_user_id: str, upload_id: str, index: int
    ) -> dict[str, Any]:
        """Server-side hash verification of one uploaded ciphertext object (streamed).

        Concurrent completes of one artifact run a single verification: the others
        wait for it and then find the artifact verified (or verify it themselves if
        it failed). Verified artifacts are answered without touching storage.
        """
        actor = await self._require_employee(actor_user_id)
        store = self._require_store()
        upload = await self._pending(actor, upload_id, index)
        if index not in upload.verified:
            async with self._verify_locks.hold((upload.id, index)):
                # Re-read under the lock: a concurrent complete may have verified it.
                upload = await self._pending(actor, upload_id, index)
                if index not in upload.verified:
                    await self._verify_artifact(actor, store, upload, index)
        return {"index": index, "verified": True}

    async def _verify_artifact(
        self, actor: str, store: NativeObjectStore, upload: PendingUpload, index: int
    ) -> None:
        key = artifact_key(actor, upload.id, index)
        data_key = unwrap_data_key(upload.wrapped_data_key, key=self.encryption_key)
        async with self._verify_slots:
            try:
                await self._decrypt_object(
                    key,
                    data_key=data_key,
                    upload_id=str(upload.id),
                    index=index,
                    artifact=upload.artifacts[index],
                )
            except SnapshotError:
                # A mismatched object is never kept; the client must re-upload.
                with suppress(Exception):
                    await store.delete(key)
                raise SnapshotError("integrity_mismatch") from None
        await self.repo.mark_artifact_verified(actor, upload.id, index, domain=self.employee_domain)

    @staticmethod
    def _finalize_payload(state: FinalizeState) -> dict[str, Any]:
        payload: dict[str, Any] = {"status": state.status, "upload_id": str(state.upload_id)}
        if state.status == "finalized":
            if state.record is None:
                raise SessionServiceError("integrity_mismatch")
            payload["record"] = state.record
        elif state.status == "failed":
            code = state.error or "invalid_snapshot"
            error: SnapshotError | SessionServiceError = SnapshotError(code)
            if error.code != code:
                error = SessionServiceError(code)
            payload["code"], payload["message"] = error.code, error.message
            if state.admission is not None:
                # The worker build that reached the verdict (not this API's): a client
                # remembers a permanent refusal only under it (wire.ADMISSION_HEADER).
                payload["admission"] = state.admission
        elif state.status == "pending":
            payload["retry_code"] = state.error
        else:
            payload["poll_after_seconds"] = 2
        return payload

    async def request_finalize(self, actor_user_id: str, upload_id: str) -> dict[str, Any]:
        """Claim a fully verified upload and hand finalize to the worker (idempotent).

        Re-requests while a claim is fresh never start a second job; a finalized
        upload returns its record and a failed one its constant error code.
        """
        actor = await self._require_employee(actor_user_id)
        self._require_store()
        uid = _uuid(upload_id, "upload_not_found")
        try:
            state = await self.repo.request_finalize(actor, uid, domain=self.employee_domain)
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None
        except EmployeeSessionTransportError:
            raise SessionServiceError("upload_incomplete") from None
        if state is None:
            raise SessionServiceError("upload_not_found")
        if state.dispatch:
            claim = state.claim.isoformat() if state.claim is not None else None
            if self.finalize_dispatcher is None:
                await self.run_finalize(actor, str(uid), claim=claim)
                return await self.finalize_status(actor, str(uid))
            try:
                await self.finalize_dispatcher(str(uid), actor, claim)
            except Exception as exc:
                logger.warning(
                    "native_session.finalize_enqueue_failed error=%s", type(exc).__name__
                )
                await self.repo.release_finalize(
                    actor, uid, "finalize_unavailable", claim=state.claim
                )
                raise SessionServiceError("finalize_unavailable") from None
        return self._finalize_payload(state)

    async def finalize_status(self, actor_user_id: str, upload_id: str) -> dict[str, Any]:
        actor = await self._require_employee(actor_user_id)
        try:
            state = await self.repo.finalize_status(
                actor, _uuid(upload_id, "upload_not_found"), domain=self.employee_domain
            )
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None
        if state is None:
            raise SessionServiceError("upload_not_found")
        return self._finalize_payload(state)

    async def run_finalize(
        self, owner_user_id: str, upload_id: str, *, claim: str | None = None
    ) -> str:
        """Worker body: stream every object back, decrypt and re-verify it, fully
        re-validate in memory (plaintext never touches disk), then append the record.

        ``claim`` is the fencing token of the claim this job serves: every write is
        bound to it, so a job that outlived its lease cannot release, fail or
        finalize a newer claim. Returns the resulting status. Never raises for
        content or storage outcomes: they are recorded on the upload row.
        """
        owner = _employee_id(owner_user_id, "upload_not_found")
        uid = _uuid(upload_id, "upload_not_found")
        token: datetime | None = None
        if claim is not None:
            try:
                token = datetime.fromisoformat(claim)
            except (TypeError, ValueError):
                return "skipped"
            if token.tzinfo is None:
                return "skipped"
        upload = await self.repo.load_finalizing(owner, uid, claim=token)
        if upload is None:
            return "skipped"  # already finalized/failed/released/re-claimed, or expired
        try:
            lineage = await self._verify_upload(owner, upload)
            record = await self.repo.finalize_upload(
                owner, uid, domain=self.employee_domain, claim=token, lineage=lineage
            )
        except ObjectReadError as exc:
            return await self._finalize_outcome(owner, uid, exc.code, token)
        except SessionServiceError as exc:
            return await self._finalize_outcome(owner, uid, exc.code, token)
        except SnapshotError as exc:
            code = KEY_RELEASE_CODE if exc.code == "encryption_unavailable" else exc.code
            return await self._finalize_outcome(owner, uid, code, token)
        except EmployeeSessionAccessDeniedError:
            return await self._finalize_outcome(owner, uid, "employee_required", token)
        except EmployeeSessionTransportError:
            return await self._finalize_outcome(owner, uid, "upload_incomplete", token)
        except Exception as exc:
            logger.warning("native_session.finalize_failed error=%s", type(exc).__name__)
            return await self._finalize_outcome(owner, uid, "finalize_unavailable", token)
        return "finalized" if record is not None else "skipped"

    async def _key_hold_satisfiable(self, owner: str, upload_id: UUID) -> bool:
        """False only for a key-held upload whose wrapped data key this API's root key
        cannot unwrap. A missing API key proves nothing (and blocks new uploads too)."""
        wrapped = await self.repo.key_hold(owner, upload_id)
        if wrapped is None:
            return True
        try:
            unwrap_data_key(wrapped, key=self.encryption_key)
        except SnapshotError as exc:
            return exc.code == "encryption_unavailable"
        return True

    async def _finalize_outcome(
        self, owner: str, upload_id: UUID, code: str, claim: datetime | None
    ) -> str:
        if code in _TRANSIENT_FINALIZE:
            await self.repo.release_finalize(owner, upload_id, code, claim=claim)
            return "pending"
        await self.repo.fail_finalize(
            owner, upload_id, code, claim=claim, admission=admission_identity()
        )
        return "failed"

    async def _verify_upload(self, owner: str, upload: PendingUpload) -> Lineage | None:
        store = self._require_store()
        if len(upload.verified) != len(upload.artifacts):
            raise SessionServiceError("upload_incomplete")
        manifest = SnapshotManifest.model_validate(
            {**upload.metadata, "artifacts": list(upload.artifacts)}
        )
        if owned_manifest_id(owner, manifest) != upload.snapshot_id:
            raise SessionServiceError("integrity_mismatch")
        try:
            data_key = unwrap_data_key(upload.wrapped_data_key, key=self.encryption_key)
        except SnapshotError:
            # The server wrapped this key itself: failing to unwrap it means a missing
            # or different root key on this worker, never a verdict on the content.
            # Release the claim under the key code: cleanup keeps such uploads and the
            # owner can resume them once the worker's key is fixed.
            raise SessionServiceError(KEY_RELEASE_CODE) from None
        files = ObjectFiles(
            store,
            asyncio.get_running_loop(),
            owner_user_id=owner,
            upload_id=upload.id,
            data_key=data_key,
            artifacts=manifest.artifacts,
        )
        return await _run_snapshot_work(
            lambda: self._verify_objects(manifest, files),
            self._finalize_slots,
            self._finalize_executor,
        )

    async def session_children(
        self, actor_user_id: str, session_id: str, *, child_capable: bool = True
    ) -> dict[str, Any]:
        """The child sessions shown inside this one (never listed on their own).

        Codex: the newest snapshot of every sub-agent thread whose own bytes name this
        session as parent, same owner (lineage derived by the server when each child
        was stored; a child stored first appears once this parent exists). Claude:
        the sub-agents, Workflow runs and workflow agents this snapshot carries, from
        its server-verified artifact paths (object-stored snapshots).
        """
        await self._require_employee(actor_user_id)
        if not child_capable:
            # Child metadata only for clients that understand child sessions
            # (wire.CHILD_SESSIONS_FEATURE), like the child rows themselves.
            raise SessionServiceError("client_upgrade_required")
        record = await self.repo.get(_uuid(session_id, "not_found"))
        if record is None:
            raise SessionServiceError("not_found")
        metadata = record.metadata
        children: list[dict[str, Any]] = []
        if metadata.provider == "codex":
            for child in await self.repo.children(
                str(record.owner_user_id), metadata.external_session_id
            ):
                if child.record.id == record.id:
                    continue
                children.append(
                    {
                        "id": child.record.metadata.external_session_id,
                        "session_id": str(child.record.id),
                        "kind": child.kind,
                        "parent_id": metadata.external_session_id,
                        "nickname": child.role,
                        "depth": child.depth,
                        "captured_at": child.record.metadata.captured_at.isoformat(),
                        "carried": False,
                    }
                )
        elif metadata.provider == "claude":
            paths = await self.repo.artifact_paths(record.id)
            children = _claude_children(paths or (), metadata.captured_at.isoformat())
        parent = metadata.parent_session
        return {
            "session_id": str(record.id),
            "parent": parent.model_dump(mode="json") if parent is not None else None,
            "children": children,
        }

    async def backfill_lineage(
        self, *, limit: int = 20, after: tuple[datetime, UUID] | None = None
    ) -> dict[str, Any]:
        """Derive and record the lineage of Codex snapshots stored before it existed.

        Reads only row 0 of each rollout: an inline row is decrypted (at most 9 MiB),
        an object-stored one streams its first authenticated chunks until the first
        newline. Maintenance only (no actor). Returns counts and the keyset cursor of
        the batch; a row that fails is counted and left for a later run.
        """
        candidates = await self.repo.lineage_candidates(limit, after=after)
        counts = {"checked": len(candidates), "children": 0, "roots": 0, "failed": 0}
        for candidate in candidates:
            try:
                meta = await self._first_codex_meta(candidate)
                lineage = Lineage(codex_parent_session(meta))
                await self.repo.record_lineage(candidate.id, candidate.owner_user_id, lineage)
            except Exception as exc:
                logger.warning(
                    "native_session.lineage_backfill_failed error=%s",
                    getattr(exc, "code", type(exc).__name__),
                )
                counts["failed"] += 1
                continue
            counts["children" if lineage.parent is not None else "roots"] += 1
        last = candidates[-1] if candidates else None
        return {**counts, "after": (last.created_at, last.id) if last else None}

    async def _first_codex_meta(self, candidate: LineageCandidate) -> dict[str, Any]:
        if candidate.transport == 1:
            ciphertext = candidate.encrypted_snapshot
            if ciphertext is None:
                raise SnapshotError("invalid_snapshot")
            snapshot = await _run_snapshot_work(
                lambda: decrypt_snapshot(ciphertext, key=self.encryption_key),
                self._snapshot_workers,
            )
            if len(snapshot.artifacts) != 1:
                raise SnapshotError("unsupported_schema")
            first = base64.b64decode(snapshot.artifacts[0].data_base64).split(b"\n", 1)[0]
            return _session_meta(first)
        store = self._require_store()
        if candidate.upload_id is None or candidate.wrapped_data_key is None:
            raise SnapshotError("invalid_snapshot")
        manifest = SnapshotManifest.model_validate(
            {**candidate.metadata, "artifacts": list(candidate.artifacts)}
        )
        if len(manifest.artifacts) != 1:
            raise SnapshotError("unsupported_schema")
        data_key = unwrap_data_key(candidate.wrapped_data_key, key=self.encryption_key)
        files = ObjectFiles(
            store,
            asyncio.get_running_loop(),
            owner_user_id=candidate.owner_user_id,
            upload_id=candidate.upload_id,
            data_key=data_key,
            artifacts=manifest.artifacts,
        )

        def first_line() -> bytes:
            data = bytearray()
            try:
                for chunk in files.chunks(manifest.artifacts[0].path):
                    data += chunk
                    if b"\n" in data or len(data) > MAX_RECORD_BYTES:
                        break
            finally:
                files.close()
            return bytes(data.split(b"\n", 1)[0])

        line = await _run_snapshot_work(first_line, self._finalize_slots, self._finalize_executor)
        return _session_meta(line)

    async def pull_objects(
        self, actor_user_id: str, session_id: str, *, child_capable: bool = True
    ) -> dict[str, Any]:
        """Version-two pull: inline rows return the snapshot; object rows return the
        audited data key and manifest; bytes are then fetched per artifact."""
        actor = await self._require_employee(actor_user_id)
        try:
            stored = await self.repo.access_snapshot(
                str(actor),
                _uuid(session_id, "not_found"),
                action="pull",
                domain=self.employee_domain,
                accept_objects=True,
                child_capable=child_capable,
            )
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None
        except EmployeeSessionWireError:
            raise SessionServiceError("client_upgrade_required") from None
        if stored is None:
            raise SessionServiceError("not_found")
        record, state = stored
        if not isinstance(state, ObjectState):
            snapshot = await _run_snapshot_work(
                lambda: self._validate_stored(record, state), self._snapshot_workers
            )
            return {
                "transport": INLINE_TRANSPORT_VERSION,
                "record": record,
                "snapshot": snapshot,
                "provenance": self._provenance(record),
            }
        self._require_store()
        manifest = SnapshotManifest.model_validate(
            {**record.metadata.model_dump(mode="json"), "artifacts": list(state.artifacts)}
        )
        if owned_manifest_id(record.owner_user_id, manifest) != record.snapshot_id:
            raise SessionServiceError("integrity_mismatch")
        data_key = unwrap_data_key(state.wrapped_data_key, key=self.encryption_key)
        return {
            "transport": OBJECT_TRANSPORT_VERSION,
            "record": record,
            "provenance": self._provenance(record),
            "upload_id": str(state.upload_id),
            "data_key": encode_data_key(data_key),
            "chunk_bytes": CHUNK_BYTES,
            "artifacts": [
                {
                    "index": index,
                    **ref.model_dump(mode="json"),
                    "ciphertext_bytes": ciphertext_size(ref.size_bytes),
                }
                for index, ref in enumerate(manifest.artifacts)
            ],
        }

    async def presign_artifact_download(
        self, actor_user_id: str, session_id: str, index: int
    ) -> dict[str, Any]:
        actor = await self._require_employee(actor_user_id)
        store = self._require_store()
        try:
            state = await self.repo.object_state(
                actor, _uuid(session_id, "not_found"), domain=self.employee_domain
            )
        except EmployeeSessionAccessDeniedError:
            raise SessionServiceError("employee_required") from None
        if state is None or type(index) is not int or not 0 <= index < len(state.artifacts):
            raise SessionServiceError("not_found")
        url = await store.presign_get(artifact_key(state.owner_user_id, state.upload_id, index))
        return {"url": url, "expires_in": PRESIGN_TTL_SECONDS}


def build_employee_session_service(
    settings: Any,
    db_pool: Any,
    user_repo: UserRepository | None = None,
    *,
    finalize_dispatcher: FinalizeDispatcher | None = None,
) -> EmployeeSessionService:
    """Production wiring shared by the API (bootstrap) and the queue worker."""
    from neura.sessions.object_store import build_native_object_store
    from neura.sessions.providers import ProviderSessionCheck, validate_provider_snapshot

    return EmployeeSessionService(
        EmployeeSessionRepository(db_pool),
        user_repo or UserRepository(db_pool),
        settings.SESSION_STATE_ENCRYPTION_KEY,
        employee_domain=settings.IDENTITY_EMAIL_DOMAIN,
        provider_validator=validate_provider_snapshot,
        manifest_checker=ProviderSessionCheck,
        object_store=build_native_object_store(settings),
        finalize_dispatcher=finalize_dispatcher,
    )


def queue_finalize_dispatcher(queue_manager: Any) -> FinalizeDispatcher:
    """Enqueue ``process_native_session_finalize`` on the existing arq queue."""
    from uuid import uuid4

    async def dispatch(upload_id: str, owner_user_id: str, claim: str | None) -> None:
        job_id = await queue_manager.enqueue_job(
            "process_native_session_finalize",
            job_id=f"native-session-finalize:{upload_id}:{uuid4().hex}",
            upload_id=upload_id,
            owner_user_id=owner_user_id,
            claim=claim,
        )
        if job_id is None:
            raise RuntimeError("finalize job was not enqueued")

    return dispatch
