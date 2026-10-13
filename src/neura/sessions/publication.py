"""Coordinate native session capture, upload acknowledgement and poll outcomes."""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypedDict

from neura.sessions.capture import (
    CaptureGap,
    NativeSession,
    SpooledSnapshot,
    _CaptureEntry,
    _CaptureOffer,
    _CaptureScan,
    _NativeCapture,
    admit_capture,
    capture_fingerprint,
    capture_spooled,
)
from neura.sessions.client import (
    FinalizeRejectedError,
    SessionClient,
    SessionClientError,
    ThrottleBudget,
)
from neura.sessions.ledger import (
    PERMANENT_REJECTION_CODES,
    REJECTION_TTL_SECONDS,
    UploadLedger,
)
from neura.sessions.models import (
    MAX_EXISTENCE_CHECK_IDS,
    SessionRecord,
    SessionSnapshot,
    SnapshotManifest,
)
from neura.sessions.security import SnapshotError, owned_manifest_id, validate_snapshot

MAX_CAPTURES_PER_POLL = 1000
MAX_UPLOAD_ATTEMPTS = 3
# Batch existence check (``POST /v2/uploads/exists``) for captures the upload ledger
# does not know, until one poll got an answer (a backfill run, a watcher's start; a
# transient failure re-arms it for the next poll, an old server retires it). Captures
# are deferred (their spool deleted) and checked in batches; a capture the server lacks
# is captured again and uploaded. Batches start small and double while at least half
# of a batch already exists; under a quarter held overall stops the checking, so a
# machine whose sessions are genuinely new re-reads at most EXISTENCE_FIRST_BATCH of
# them before falling back to ``begin``.
EXISTENCE_FIRST_BATCH = 32
_logger = logging.getLogger(__name__)


class PollCounters(TypedDict):
    uploaded: int
    skipped: int
    failed: int


@dataclass(frozen=True)
class CaptureGapNotice:
    provider: str
    code: str


@dataclass(frozen=True)
class UploadFailedNotice:
    """``code``: the constant error code (the server's when it sent one), never text."""

    code: str | None = None


@dataclass(frozen=True)
class AlreadyCapturedNotice:
    """A no-repository capture whose exact native files a Git-bound record already holds."""

    provider: str


@dataclass(frozen=True)
class ServerUpgradeRequiredNotice:
    """The server does not speak the native-session wire; the poll stopped early."""

    message: str


@dataclass(frozen=True)
class CaptureLimitNotice:
    pass


PublicationNotice = (
    CaptureGapNotice
    | UploadFailedNotice
    | CaptureLimitNotice
    | AlreadyCapturedNotice
    | ServerUpgradeRequiredNotice
)


@dataclass(frozen=True)
class _Deferred:
    """A capture awaiting the batch existence check: identities only, no native bytes."""

    session: NativeSession
    fingerprint: str
    snapshot_id: str
    stable: _CaptureEntry | None = field(repr=False)


@dataclass
class _ExistenceProbe:
    """Batch existence checking until one poll got an answer.

    ``active``: still checking in the current poll (a transient failure pauses it
    until the next poll). ``retired``: never again (a server without the route, an
    unexpected owner, or under a quarter of the checked captures held: genuinely new
    sessions are cheaper to upload directly than to capture twice)."""

    batch_size: int = EXISTENCE_FIRST_BATCH
    active: bool = True
    answered: bool = False
    retired: bool = False
    checked: int = 0
    held: int = 0
    pending: list[_Deferred] = field(default_factory=list)

    def pause(self, error: BaseException) -> None:
        self.active = False
        if getattr(error, "code", None) == "server_upgrade_required":
            self.retired = True


# How long a learned server admission identity is trusted before a pass that holds
# remembered refusals asks again. The identity used is always the latest answer's; a
# deploy with no answer since delays a refused capture's upload by at most this long.
ADMISSION_REFRESH_SECONDS = 300.0


class _PollStoppedError(Exception):
    """server_upgrade_required in a watcher: stop this pass, keep running."""


def permanent_rejection(error: BaseException) -> str | None:
    """The constant code when the SERVER refused a snapshot with a content verdict that
    a retry of the same bytes cannot change, else None.

    Only two shapes qualify: a 4xx answer to ``begin`` carrying one of
    PERMANENT_REJECTION_CODES (``request_failed``; never 401/403/404/429, which map to
    other client codes), and a finalize the server recorded as failed with one of them.
    Local errors (a spool that changed, an unreadable file), transient and throttling
    failures, the upload quota and integrity mismatches never qualify.
    """
    if isinstance(error, FinalizeRejectedError):
        code = error.code
    elif isinstance(error, SessionClientError) and error.code == "request_failed":
        code = error.server_code
    else:
        return None
    return code if code in PERMANENT_REJECTION_CODES else None


class NativePublisher:
    def __init__(
        self,
        client: SessionClient,
        *,
        reuse_signatures: bool = False,
        home: Path | None = None,
        provider_roots: Mapping[str, Path] | None = None,
        retry_sleep: Callable[[float], None] = time.sleep,
        ledger: UploadLedger | None = None,
        check_existing: bool = False,
        preflight: bool = True,
    ) -> None:
        """``ledger``: persistent confirmed uploads; seeds the acknowledged set so
        unchanged sessions are skipped with no network call, and records every new
        confirmation, and every permanent server refusal (an unchanged refused session
        is then a capture gap, not another upload). ``check_existing``: during the
        first poll, ask the server in batches which unknown captures it already holds
        before any ``begin``. ``preflight``: run the server's provider check
        (capture.preflight_capture) on every capture the server is not known to hold,
        before anything about it is sent, so what finalize would refuse is a capture
        gap with no network call."""
        self._client = client
        self._preflight = preflight
        self._capture = _NativeCapture(
            reuse_signatures=reuse_signatures,
            home=home,
            provider_roots=provider_roots,
            preflight=preflight,
        )
        self._retry_sleep = retry_sleep
        self._ledger = ledger
        self._owner: str | None = None
        # When the client last learned the server's admission identity (monotonic).
        self._admission_at = -math.inf
        if ledger is not None:
            self._capture._acknowledged.update(ledger.fingerprints())
            self._capture._rejected.update(ledger.rejections())
            self._owner = ledger.owner_user_id
        self._probe = _ExistenceProbe() if check_existing else None

    def poll(
        self,
        *,
        on_notice: Callable[[PublicationNotice], None] | None = None,
        raise_upgrade_required: bool = False,
    ) -> PollCounters:
        """One bounded scan-and-publish pass.

        ``server_upgrade_required`` stops the pass: every remaining upload would fail the
        same way. It is raised when ``raise_upgrade_required`` (a one-shot run reports it
        as its error); otherwise it is one counted failure plus a notice, and a watcher
        retries on its next poll.
        """
        counters: PollCounters = {"uploaded": 0, "skipped": 0, "failed": 0}

        def on_gap(gap: CaptureGap) -> None:
            if (gap.provider, gap.code) != ("devin", "hosted_unavailable"):
                counters["skipped"] += 1
            if on_notice is not None:
                on_notice(CaptureGapNotice(gap.provider, gap.code))

        def failed(error: SnapshotError | SessionClientError) -> None:
            """Count one failed publication; raise _PollStoppedError (or the error itself for a
            one-shot run) on server_upgrade_required."""
            counters["failed"] += 1
            if getattr(error, "code", None) == "server_upgrade_required":
                if raise_upgrade_required:
                    raise error
                if on_notice is not None:
                    on_notice(ServerUpgradeRequiredNotice(str(error)))
                raise _PollStoppedError
            if on_notice is not None:
                on_notice(
                    UploadFailedNotice(
                        getattr(error, "server_code", None) or getattr(error, "code", None)
                    )
                )

        # Until one poll got an answer (a backfill run, a watcher's start): later polls
        # of a watcher only see sessions that changed since, which the server lacks.
        probe = self._probe
        if probe is not None:
            probe.active, probe.answered, probe.pending = True, False, []
        scan = None
        try:
            self._learn_admission()
            scan = self._capture._scan(on_gap=on_gap)
            for _ in range(MAX_CAPTURES_PER_POLL):
                offer = scan._next_offer()
                if offer is None:
                    break
                if probe is not None and probe.active and self._defer(scan, offer, probe):
                    if len(probe.pending) >= probe.batch_size:
                        self._check_deferred(probe, counters, on_notice, failed)
                    continue
                try:
                    self._publish_offer(scan, offer, counters, on_notice)
                except (SnapshotError, SessionClientError) as error:
                    scan._abandon(offer)
                    if permanent_rejection(error) is not None:
                        self._refused(offer.fingerprint, offer.session, error)
                    failed(error)
            else:
                counters["skipped"] += 1
                if on_notice is not None:
                    on_notice(CaptureLimitNotice())
            if probe is not None:
                self._check_deferred(probe, counters, on_notice, failed)
        except _PollStoppedError:
            pass
        except (SnapshotError, SessionClientError) as error:
            if raise_upgrade_required and getattr(error, "code", None) == "server_upgrade_required":
                raise
            counters["failed"] += 1
        except Exception:
            counters["failed"] += 1
        finally:
            if scan is not None:
                scan.close()
            if self._ledger is not None:
                self._ledger.flush()
            if probe is not None and (probe.answered or probe.retired):
                self._probe = None
        return {key: min(value, 1_000_000) for key, value in counters.items()}

    def _confirmed(
        self,
        fingerprint: str,
        session: NativeSession | SnapshotManifest | SessionSnapshot,
        record: SessionRecord | None = None,
        snapshot_id: str | None = None,
    ) -> None:
        """Persist one server-confirmed capture (and the owner ID a record carries);
        ``session`` names its provider and external session ID."""
        self._capture._rejected.pop(fingerprint, None)
        if record is not None and self._owner != str(record.owner_user_id):
            self._owner = str(record.owner_user_id)
            if self._ledger is not None:
                self._ledger.set_owner(self._owner)
        if self._ledger is not None:
            self._ledger.record(
                fingerprint,
                provider=session.provider,
                external_session_id=session.external_session_id,
                snapshot_id=snapshot_id or (record.snapshot_id if record is not None else None),
            )

    def _refused(
        self,
        fingerprint: str,
        session: NativeSession | SnapshotManifest | SessionSnapshot,
        error: BaseException,
    ) -> None:
        """Remember a permanent server refusal of exactly this fingerprint (in memory
        and in the ledger), so the next poll or run reports it as a capture gap instead
        of uploading the same bytes again. Anything else is not remembered."""
        code = permanent_rejection(error)
        # The identity of the build that reached the verdict: a finalize verdict is the
        # worker's, named in the failed finalize payload (the API reporting it may run
        # another build during a deploy); a begin verdict is the answering API's.
        # A verdict whose build is not named is never remembered.
        if isinstance(error, FinalizeRejectedError):
            server = error.admission
        else:
            server = self._client.server_admission
        if self._client.server_admission is not None:
            # The server's current identity, learned from this very answer.
            self._capture._admission = self._client.server_admission
            self._admission_at = time.monotonic()
        if code is None or server is None:
            return
        self._capture._rejected[fingerprint] = (
            code,
            time.time() + REJECTION_TTL_SECONDS,
            server,
        )
        if self._ledger is not None:
            self._ledger.reject(
                fingerprint,
                provider=session.provider,
                external_session_id=session.external_session_id,
                code=code,
                server=server,
            )

    def _learn_admission(self) -> None:
        """Before a pass that holds remembered refusals, learn which admission identity
        the server answers with now. At most one empty existence check (which also
        learns the owner ID) per ADMISSION_REFRESH_SECONDS, whatever its outcome; in
        between, the latest answer's identity. Refusals of another identity are not
        honored this pass. A server that answers without an identity (one built
        before them) can never honor a refusal, so they are dropped from memory
        rather than asked about again."""
        self._capture._admission = None
        if not self._capture._rejected:
            return
        if time.monotonic() - self._admission_at < ADMISSION_REFRESH_SECONDS:
            self._capture._admission = self._client.server_admission
            return
        self._admission_at = time.monotonic()
        answers = getattr(self._client, "answers", 0)
        try:
            owner, _ = self._client.existing_snapshots([])
        except Exception:
            pass
        else:
            if self._owner is None:
                self._owner = owner
                if self._ledger is not None:
                    self._ledger.set_owner(owner)
        answered = getattr(self._client, "answers", 0) > answers
        self._capture._admission = self._client.server_admission
        if answered and self._capture._admission is None:
            self._capture._rejected.clear()

    def _defer(self, scan: _CaptureScan, offer: _CaptureOffer, probe: _ExistenceProbe) -> bool:
        """Hold an unknown capture for the batch existence check (its spool is deleted;
        a capture the server lacks is captured again). False: publish it now."""
        if not isinstance(offer.snapshot, SpooledSnapshot):
            return False
        if offer.fingerprint in self._capture._acknowledged:
            return False
        if self._owner is None:
            # Owner-bound IDs need the caller's user ID: one empty check learns it.
            try:
                self._owner, _ = self._client.existing_snapshots([])
            except Exception as error:
                probe.pause(error)
                return False
            if self._ledger is not None:
                self._ledger.set_owner(self._owner)
        probe.pending.append(
            _Deferred(
                offer.session,
                offer.fingerprint,
                owned_manifest_id(self._owner, offer.snapshot.manifest),
                offer.stable,
            )
        )
        scan._abandon(offer)
        return True

    def _check_deferred(
        self,
        probe: _ExistenceProbe,
        counters: PollCounters,
        on_notice: Callable[[PublicationNotice], None] | None,
        failed: Callable[[SnapshotError | SessionClientError], None],
    ) -> None:
        """Ask the server about the deferred captures; acknowledge the ones it holds,
        capture and upload the rest. Any failure of the check itself (an old server
        without the route answers server_upgrade_required, throttling, a bad answer)
        stops the probing and uploads everything deferred through ``begin``."""
        batch, probe.pending = probe.pending, []
        existing: frozenset[str] = frozenset()
        if batch and probe.active:
            try:
                owner, existing = self._client.existing_snapshots(
                    [item.snapshot_id for item in batch[:MAX_EXISTENCE_CHECK_IDS]]
                )
                if owner != self._owner:
                    probe.retired = True
                    raise ValueError
                probe.answered = True
            except Exception as error:
                _logger.info(
                    "native_session.existence_check_unavailable: %s",
                    getattr(error, "code", type(error).__name__),
                )
                probe.pause(error)
                existing = frozenset()
        hits = 0
        for item in batch:
            if item.snapshot_id in existing:
                hits += 1
                self._capture._acknowledge_outside_scan(item.fingerprint, item.session, item.stable)
                self._confirmed(item.fingerprint, item.session, snapshot_id=item.snapshot_id)
                counters["skipped"] += 1
        if probe.active:
            probe.checked += len(batch)
            probe.held += hits
            if probe.held * 4 < probe.checked:
                probe.active, probe.retired = False, True
            elif hits * 2 >= len(batch):
                probe.batch_size = min(probe.batch_size * 2, MAX_EXISTENCE_CHECK_IDS)
        for item in batch:
            if item.snapshot_id not in existing:
                self._publish_again(item, counters, on_notice, failed)

    def _publish_again(
        self,
        item: _Deferred,
        counters: PollCounters,
        on_notice: Callable[[PublicationNotice], None] | None,
        failed: Callable[[SnapshotError | SessionClientError], None],
    ) -> None:
        """Capture a deferred session again and publish it like a scan offer."""
        stable: list[_CaptureEntry] = []
        try:
            snapshot = capture_spooled(
                item.session,
                _on_stable=stable.append if self._capture._cache is not None else None,
            )
        except SnapshotError as error:
            # Its first capture succeeded moments ago and its spool is gone: a failure
            # now is a failed publication (a one-shot run must not report success with
            # nothing uploaded); a watcher retries it on its next poll.
            failed(error)
            return
        original = snapshot
        try:
            fingerprint = capture_fingerprint(snapshot)
            if (
                self._preflight
                and fingerprint not in self._capture._acknowledged
                and self._capture._known_rejection(fingerprint) is None
            ):
                try:
                    snapshot, fingerprint = admit_capture(
                        item.session,
                        snapshot,
                        stable,
                        on_stable=stable.append if self._capture._cache is not None else None,
                    )
                except SnapshotError as error:
                    # Changed since its first capture into something the server would
                    # refuse: a capture gap, like any other preflight refusal.
                    counters["skipped"] += 1
                    if on_notice is not None:
                        on_notice(CaptureGapNotice(item.session.provider, error.code))
                    return
            if fingerprint in self._capture._acknowledged:
                counters["skipped"] += 1
                return
            refused = self._capture._known_rejection(fingerprint)
            if refused is not None:
                counters["skipped"] += 1
                if on_notice is not None:
                    on_notice(CaptureGapNotice(item.session.provider, refused))
                return
            try:
                acknowledged, record = self._publish_snapshot(snapshot, counters, on_notice)
            except (SnapshotError, SessionClientError) as error:
                self._refused(fingerprint, item.session, error)
                failed(error)
                return
            if acknowledged:
                self._capture._acknowledge_outside_scan(
                    fingerprint, item.session, stable[0] if stable else None
                )
                self._confirmed(fingerprint, snapshot.manifest, record)
        finally:
            snapshot.close()
            original.close()

    def _publish_offer(
        self,
        scan: _CaptureScan,
        offer: _CaptureOffer,
        counters: PollCounters,
        on_notice: Callable[[PublicationNotice], None] | None = None,
    ) -> None:
        snapshot: SessionSnapshot | SpooledSnapshot = offer.snapshot
        if isinstance(snapshot, SessionSnapshot):
            snapshot = validate_snapshot(snapshot)
        fingerprint = capture_fingerprint(snapshot)
        if (
            not isinstance(fingerprint, str)
            or len(fingerprint) != 64
            or any(char not in "0123456789abcdef" for char in fingerprint)
        ):
            raise SessionClientError("invalid_response")
        if fingerprint in self._capture._acknowledged:
            scan._abandon(offer)
            counters["skipped"] += 1
            return
        acknowledged, record = self._publish_snapshot(snapshot, counters, on_notice)
        if not acknowledged:
            scan._abandon(offer)
            return
        scan._acknowledge(offer)
        self._confirmed(
            fingerprint,
            snapshot.manifest if isinstance(snapshot, SpooledSnapshot) else snapshot,
            record,
        )

    def _publish_snapshot(
        self,
        snapshot: SessionSnapshot | SpooledSnapshot,
        counters: PollCounters,
        on_notice: Callable[[PublicationNotice], None] | None = None,
    ) -> tuple[bool, SessionRecord | None]:
        """Upload one capture (or find it already held). Returns whether it is now
        confirmed on the server, and the upload's record (None when an earlier
        Git-bound record holds these exact native files)."""
        manifest = snapshot.manifest if isinstance(snapshot, SpooledSnapshot) else snapshot
        if (
            manifest.workspace is not None
            and self._client.find_repository_capture(snapshot) is not None
        ):
            # The checkout was deleted after a Git-bound capture of these exact native
            # files; that snapshot stays authoritative. Acknowledged like an upload so a
            # signature-reusing scan stops re-checking it.
            counters["skipped"] += 1
            if on_notice is not None:
                on_notice(AlreadyCapturedNotice(manifest.provider))
            return True, None
        record = self._upload(snapshot)
        counters["uploaded"] += 1
        return True, record if isinstance(record, SessionRecord) else None

    def _upload(self, snapshot: SessionSnapshot | SpooledSnapshot) -> object:
        """Repeat a transient upload failure a few times, but never the upload quota
        (429 ``upload_quota_exceeded``: only finished or expired uploads free a slot)
        or throttling the client already waited out: both fail this session for this
        poll, and a watcher tries again on the next one. Every attempt shares one
        throttle budget, so one session never blocks the loop for more than
        THROTTLE_OPERATION_BUDGET_SECONDS of throttle waits."""
        budget = ThrottleBudget()
        for attempt in range(MAX_UPLOAD_ATTEMPTS):
            try:
                return self._client.upload_snapshot(snapshot, throttle_budget=budget)
            except SessionClientError as error:
                if not error.retry_in_session or attempt == MAX_UPLOAD_ATTEMPTS - 1:
                    raise
                self._retry_sleep(2**attempt)
        raise SessionClientError("retryable_request")
