"""Coordinate native session capture, upload acknowledgement and poll outcomes."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from neura.sessions.capture import (
    CaptureGap,
    SpooledSnapshot,
    _CaptureOffer,
    _CaptureScan,
    _NativeCapture,
    capture_fingerprint,
)
from neura.sessions.client import SessionClient, SessionClientError, ThrottleBudget
from neura.sessions.models import SessionSnapshot
from neura.sessions.security import SnapshotError, validate_snapshot

MAX_CAPTURES_PER_POLL = 1000
MAX_UPLOAD_ATTEMPTS = 3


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


class NativePublisher:
    def __init__(
        self,
        client: SessionClient,
        *,
        reuse_signatures: bool = False,
        home: Path | None = None,
        provider_roots: Mapping[str, Path] | None = None,
        retry_sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._capture = _NativeCapture(
            reuse_signatures=reuse_signatures,
            home=home,
            provider_roots=provider_roots,
        )
        self._retry_sleep = retry_sleep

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

        scan = None
        try:
            scan = self._capture._scan(on_gap=on_gap)
            for _ in range(MAX_CAPTURES_PER_POLL):
                offer = scan._next_offer()
                if offer is None:
                    break
                try:
                    self._publish_offer(scan, offer, counters, on_notice)
                except (SnapshotError, SessionClientError) as error:
                    scan._abandon(offer)
                    counters["failed"] += 1
                    if getattr(error, "code", None) == "server_upgrade_required":
                        if raise_upgrade_required:
                            raise
                        if on_notice is not None:
                            on_notice(ServerUpgradeRequiredNotice(str(error)))
                        break
                    if on_notice is not None:
                        on_notice(
                            UploadFailedNotice(
                                getattr(error, "server_code", None) or getattr(error, "code", None)
                            )
                        )
            else:
                counters["skipped"] += 1
                if on_notice is not None:
                    on_notice(CaptureLimitNotice())
        except (SnapshotError, SessionClientError) as error:
            if raise_upgrade_required and getattr(error, "code", None) == "server_upgrade_required":
                raise
            counters["failed"] += 1
        except Exception:
            counters["failed"] += 1
        finally:
            if scan is not None:
                scan.close()
        return {key: min(value, 1_000_000) for key, value in counters.items()}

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
        manifest = snapshot.manifest if isinstance(snapshot, SpooledSnapshot) else snapshot
        if (
            manifest.workspace is not None
            and self._client.find_repository_capture(snapshot) is not None
        ):
            # The checkout was deleted after a Git-bound capture of these exact native
            # files; that snapshot stays authoritative. Acknowledged like an upload so a
            # signature-reusing scan stops re-checking it.
            scan._acknowledge(offer)
            counters["skipped"] += 1
            if on_notice is not None:
                on_notice(AlreadyCapturedNotice(manifest.provider))
            return
        self._upload(snapshot)
        scan._acknowledge(offer)
        counters["uploaded"] += 1

    def _upload(self, snapshot: SessionSnapshot | SpooledSnapshot) -> None:
        """Repeat a transient upload failure a few times, but never the upload quota
        (429 ``upload_quota_exceeded``: only finished or expired uploads free a slot)
        or throttling the client already waited out: both fail this session for this
        poll, and a watcher tries again on the next one. Every attempt shares one
        throttle budget, so one session never blocks the loop for more than
        THROTTLE_OPERATION_BUDGET_SECONDS of throttle waits."""
        budget = ThrottleBudget()
        for attempt in range(MAX_UPLOAD_ATTEMPTS):
            try:
                self._client.upload_snapshot(snapshot, throttle_budget=budget)
                return
            except SessionClientError as error:
                if not error.retry_in_session or attempt == MAX_UPLOAD_ATTEMPTS - 1:
                    raise
                self._retry_sleep(2**attempt)
