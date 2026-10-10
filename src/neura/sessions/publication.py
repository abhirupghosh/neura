"""Coordinate native session capture, upload acknowledgement and poll outcomes."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from neura.sessions.capture import (
    CaptureGap,
    _CaptureOffer,
    _CaptureScan,
    _NativeCapture,
    capture_fingerprint,
)
from neura.sessions.client import SessionClient, SessionClientError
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
    pass


@dataclass(frozen=True)
class CaptureLimitNotice:
    pass


PublicationNotice = CaptureGapNotice | UploadFailedNotice | CaptureLimitNotice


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
    ) -> PollCounters:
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
                    self._publish_offer(scan, offer, counters)
                except (SnapshotError, SessionClientError):
                    scan._abandon(offer)
                    counters["failed"] += 1
                    if on_notice is not None:
                        on_notice(UploadFailedNotice())
            else:
                counters["skipped"] += 1
                if on_notice is not None:
                    on_notice(CaptureLimitNotice())
        except (SnapshotError, SessionClientError):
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
    ) -> None:
        snapshot = validate_snapshot(offer.snapshot)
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
        self._upload(snapshot)
        scan._acknowledge(offer)
        counters["uploaded"] += 1

    def _upload(self, snapshot: SessionSnapshot) -> None:
        for attempt in range(MAX_UPLOAD_ATTEMPTS):
            try:
                self._client.upload_snapshot(snapshot)
                return
            except SessionClientError as error:
                if error.code != "retryable_request" or attempt == MAX_UPLOAD_ATTEMPTS - 1:
                    raise
                self._retry_sleep(2**attempt)
