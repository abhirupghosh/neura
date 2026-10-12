"""Persistent local ledger of native captures this machine confirmed uploaded.

Without it, the "already uploaded" memory of a capture scan lived only in the process,
so every backfill run and every restart of ``sessions sync --watch`` sent one
``POST /v2/uploads`` per native session on disk (about 1000 per machine) just to hear
``exists``, paced by the per-employee ``begin`` sub-limit to about 2 a second.

The ledger seeds that memory at startup. An entry is keyed by the capture fingerprint
(``capture.capture_fingerprint``: SHA-256 over the metadata and the sorted
``(path, sha256)`` artifact list, without the capture timestamp or activity flag), the
same key the in-memory set uses, so ANY change to the native bytes or to the bound
metadata yields a new key and the session is checked again. An entry is written only
after the server confirmed the snapshot (finalized, ``exists``, or a batch existence
answer). It holds no native content and no secret: the fingerprint, the owner-bound
snapshot ID when known, the provider and external session ID, and a timestamp.

Entries are scoped by API origin and by a one-way digest of the personal token, so a
different server or account never inherits another's confirmations. The scope also
remembers the caller's owner user ID once learned (needed to compute owner-bound IDs
for the batch existence check without an extra call).

Location: ``~/.neura/native-uploads/ledger.json`` (the CLI's existing private state
root, next to ``native-imports`` and ``native-scratch``). The directory is created
0700 and must be owned by the user and private; neither it nor the file is ever
followed through a symlink. A file that is unreadable, malformed, oversized, not
owned by the user or group/world-accessible is ignored (start empty, check with the
server) and replaced on the next write: the ledger can only ever cause extra checks,
never skip a capture it has not seen confirmed. Writes are atomic (exclusive temp
file, fsync, rename, directory fsync) under an advisory lock, and merge with whatever
another process (a watcher and a manual backfill) wrote meanwhile.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import stat
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from neura.sessions.models import employee_user_id

LEDGER_FORMAT = "neura-native-upload-ledger"
LEDGER_VERSION = 1
LEDGER_DIRECTORY = (".neura", "native-uploads")
LEDGER_FILE = "ledger.json"
LOCK_FILE = "ledger.lock"
# Bounds: about 200 bytes an entry, so the whole file stays a few MiB.
MAX_LEDGER_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 20_000
# Native history grows: only a session's newest few captures can match again.
MAX_ENTRIES_PER_SESSION = 4
MAX_SCOPES = 8
# Debounced writes: at most one rewrite per this many new entries or seconds.
FLUSH_EVERY_ENTRIES = 64
FLUSH_EVERY_SECONDS = 15.0
MAX_RETRY_SECONDS = 300.0
_HEX64 = re.compile(r"[0-9a-f]{64}")
_IDENTITY = re.compile(r"[0-9a-f]{32}")
_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_PROVIDERS = frozenset({"claude", "codex", "grok", "devin"})
_IDENTITY_DOMAIN = b"neura-native-upload-ledger/v1\x00"
_logger = logging.getLogger(__name__)


class LedgerUnavailableError(Exception):
    """The ledger directory is unsafe or cannot be created; run without a ledger."""


def ledger_identity(token: str) -> str:
    """Scope key for one personal token: the first 128 bits of a domain-separated
    SHA-256. One-way (the token is high-entropy) and never usable as a credential."""
    return hashlib.sha256(_IDENTITY_DOMAIN + token.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class LedgerEntry:
    fingerprint: str
    snapshot_id: str | None
    provider: str
    external_session_id: str
    recorded_at: int

    def as_json(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "snapshot_id": self.snapshot_id,
            "provider": self.provider,
            "session": self.external_session_id,
            "at": self.recorded_at,
        }


def _entry(value: Any) -> LedgerEntry | None:
    """One stored entry, or None when any field is malformed (the entry is dropped)."""
    if not isinstance(value, dict) or set(value) != {
        "fingerprint",
        "snapshot_id",
        "provider",
        "session",
        "at",
    }:
        return None
    fingerprint, snapshot_id = value["fingerprint"], value["snapshot_id"]
    provider, session, at = value["provider"], value["session"], value["at"]
    if (
        not isinstance(fingerprint, str)
        or _HEX64.fullmatch(fingerprint) is None
        or not (
            snapshot_id is None
            or (isinstance(snapshot_id, str) and _HEX64.fullmatch(snapshot_id) is not None)
        )
        or provider not in _PROVIDERS
        or not isinstance(session, str)
        or _SESSION_ID.fullmatch(session) is None
        or type(at) is not int
        or not 0 <= at < 2**40
    ):
        return None
    return LedgerEntry(fingerprint, snapshot_id, provider, session, at)


@dataclass
class _Scope:
    api_url: str
    identity: str
    owner_user_id: str | None
    entries: dict[str, LedgerEntry]

    def newest(self) -> int:
        return max((entry.recorded_at for entry in self.entries.values()), default=0)

    def as_json(self) -> dict[str, Any]:
        return {
            "api": self.api_url,
            "identity": self.identity,
            "owner_user_id": self.owner_user_id,
            "entries": [
                entry.as_json()
                for entry in sorted(
                    self.entries.values(), key=lambda item: (item.recorded_at, item.fingerprint)
                )
            ],
        }


def _scopes(document: Any) -> list[_Scope]:
    """Every well-formed scope of a parsed file; malformed structure means empty."""
    if (
        not isinstance(document, dict)
        or document.get("format") != LEDGER_FORMAT
        or document.get("version") != LEDGER_VERSION
        or not isinstance(document.get("scopes"), list)
    ):
        return []
    scopes: list[_Scope] = []
    for raw in document["scopes"][: MAX_SCOPES * 4]:
        if not isinstance(raw, dict):
            continue
        api_url, identity, owner = raw.get("api"), raw.get("identity"), raw.get("owner_user_id")
        entries = raw.get("entries")
        if (
            not isinstance(api_url, str)
            or not 1 <= len(api_url) <= 2048
            or not isinstance(identity, str)
            or _IDENTITY.fullmatch(identity) is None
            or not isinstance(entries, list)
        ):
            continue
        try:
            owner = employee_user_id(owner) if owner is not None else None
        except ValueError:
            owner = None
        kept: dict[str, LedgerEntry] = {}
        for item in entries[:MAX_ENTRIES]:
            entry = _entry(item)
            if entry is not None:
                previous = kept.get(entry.fingerprint)
                if previous is None or previous.recorded_at <= entry.recorded_at:
                    kept[entry.fingerprint] = entry
        if any(scope.api_url == api_url and scope.identity == identity for scope in scopes):
            continue
        scopes.append(_Scope(api_url, identity, owner, kept))
    return scopes


def _bounded(scopes: list[_Scope]) -> list[_Scope]:
    """Apply the caps: newest MAX_ENTRIES_PER_SESSION per session, newest MAX_SCOPES
    scopes, newest MAX_ENTRIES entries overall. Dropping an entry only means one more
    check with the server later."""
    for scope in scopes:
        by_session: dict[tuple[str, str], list[LedgerEntry]] = {}
        for entry in scope.entries.values():
            by_session.setdefault((entry.provider, entry.external_session_id), []).append(entry)
        for group in by_session.values():
            group.sort(key=lambda item: (item.recorded_at, item.fingerprint), reverse=True)
            for stale in group[MAX_ENTRIES_PER_SESSION:]:
                del scope.entries[stale.fingerprint]
    scopes = sorted(scopes, key=lambda scope: scope.newest(), reverse=True)[:MAX_SCOPES]
    everything = sorted(
        ((entry.recorded_at, entry.fingerprint, index) for index, scope in enumerate(scopes)
         for entry in scope.entries.values()),
        reverse=True,
    )  # fmt: skip
    for _, fingerprint, index in everything[MAX_ENTRIES:]:
        del scopes[index].entries[fingerprint]
    return scopes


@contextlib.contextmanager
def _open_directory(home: Path, *, create: bool) -> Iterator[int]:
    """The ledger directory as a descriptor, created 0700 if missing, never through a
    symlink below the (resolved) home, owned by the user and private."""
    try:
        descriptor = os.open(os.path.realpath(home), os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise LedgerUnavailableError from error
    try:
        for index, part in enumerate(LEDGER_DIRECTORY):
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, mode=0o700, dir_fd=descriptor)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
            info = os.fstat(descriptor)
            leaf = index == len(LEDGER_DIRECTORY) - 1
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & (
                0o077 if leaf else 0o022
            ):
                raise LedgerUnavailableError
        yield descriptor
    except OSError as error:
        raise LedgerUnavailableError from error
    finally:
        os.close(descriptor)


def _read(directory: int) -> list[_Scope]:
    """Parsed scopes of the current file; [] for a missing, unsafe or malformed one."""
    try:
        descriptor = os.open(
            LEDGER_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    except OSError:
        # Missing, a symlink (ELOOP) or unreadable: start empty; a write replaces it.
        return []
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > MAX_LEDGER_BYTES
        ):
            return []
        data = bytearray()
        while len(data) <= MAX_LEDGER_BYTES:
            chunk = os.read(descriptor, 1024 * 1024)
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_LEDGER_BYTES:
            return []
        return _scopes(json.loads(data))
    except (OSError, ValueError, UnicodeError, RecursionError):
        return []
    finally:
        os.close(descriptor)


def _write(directory: int, scopes: list[_Scope]) -> None:
    payload = json.dumps(
        {
            "format": LEDGER_FORMAT,
            "version": LEDGER_VERSION,
            "scopes": [scope.as_json() for scope in scopes],
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    temporary = f".ledger-{uuid.uuid4().hex}.tmp"
    descriptor = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory
    )
    try:
        try:
            view = memoryview(payload)
            while view:
                view = view[os.write(descriptor, view) :]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        # rename replaces whatever is at the name (a symlink included) without following it.
        os.rename(temporary, LEDGER_FILE, src_dir_fd=directory, dst_dir_fd=directory)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary, dir_fd=directory)
        raise
    os.fsync(directory)


@contextlib.contextmanager
def _locked(directory: int) -> Iterator[None]:
    descriptor = os.open(
        LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory
    )
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise LedgerUnavailableError
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


class UploadLedger:
    """Confirmed uploads of one (API origin, token identity) scope.

    The entries read at startup only seed the caller (``fingerprints``); a flush
    writes back only what THIS process confirmed since its last write, merged into
    whatever the file holds then. So a file deleted (or a scope reset by another
    process's ``--rescan``) while a watcher runs is never restored from the watcher's
    memory, and pending entries never accumulate.

    ``seed=False`` (``--rescan``) clears this scope's stored entries at open (the owner
    ID is kept): every capture is checked with the server again, and only the ones it
    re-confirms are written back, so a rescan that stops part-way never leaves a claim
    it did not re-check. Every public method is failure-tolerant: a ledger problem
    never fails a poll.
    """

    def __init__(
        self,
        *,
        api_url: str,
        identity: str,
        home: Path | None = None,
        seed: bool = True,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not isinstance(api_url, str) or not 1 <= len(api_url) <= 2048:
            raise LedgerUnavailableError
        if not isinstance(identity, str) or _IDENTITY.fullmatch(identity) is None:
            raise LedgerUnavailableError
        self._home = Path(home) if home is not None else Path.home()
        self._clock = clock
        self._monotonic = monotonic
        # Unwritten confirmations of this process only (cleared by every write).
        self._scope = _Scope(api_url, identity, None, {})
        self._seeded: frozenset[str] = frozenset()
        self._pending = 0
        self._last_flush = monotonic()
        # Write failures back off (FLUSH_EVERY_SECONDS doubling to MAX_RETRY_SECONDS)
        # and are logged once per streak.
        self._failures = 0
        self._retry_at = 0.0
        key = (api_url, identity)
        with _open_directory(self._home, create=True) as directory:
            if seed:
                stored = next(
                    (scope for scope in _read(directory) if (scope.api_url, scope.identity) == key),
                    None,
                )
            else:
                with _locked(directory):
                    scopes = _read(directory)
                    stored = next(
                        (scope for scope in scopes if (scope.api_url, scope.identity) == key),
                        None,
                    )
                    if stored is not None and stored.entries:
                        stored.entries = {}
                        _write(directory, _bounded(scopes))
        if stored is not None:
            self._scope.owner_user_id = stored.owner_user_id
            self._seeded = frozenset(stored.entries)

    @property
    def owner_user_id(self) -> str | None:
        return self._scope.owner_user_id

    def fingerprints(self) -> frozenset[str]:
        """Seeded entries plus this process's unwritten confirmations."""
        return self._seeded | frozenset(self._scope.entries)

    def __len__(self) -> int:
        return len(self.fingerprints())

    def set_owner(self, owner_user_id: str) -> None:
        try:
            owner = employee_user_id(owner_user_id)
        except ValueError:
            return
        if owner != self._scope.owner_user_id:
            self._scope.owner_user_id = owner
            self._pending += 1

    def record(
        self,
        fingerprint: str,
        *,
        provider: str,
        external_session_id: str,
        snapshot_id: str | None = None,
    ) -> None:
        """Remember one confirmed capture; written out debounced (see flush)."""
        entry = _entry(
            {
                "fingerprint": fingerprint,
                "snapshot_id": snapshot_id,
                "provider": provider,
                "session": external_session_id,
                "at": int(self._clock()),
            }
        )
        if entry is None:
            return
        self._scope.entries[fingerprint] = entry
        self._pending += 1
        if (
            self._pending >= FLUSH_EVERY_ENTRIES
            or self._monotonic() - self._last_flush >= FLUSH_EVERY_SECONDS
        ):
            self.flush()

    def flush(self, *, force: bool = False) -> bool:
        """Merge this process's new confirmations into the file atomically; False when
        it could not (kept pending). After a failure, writes are retried only once the
        backoff has passed, unless ``force`` (``close``)."""
        if not self._pending:
            return True
        now = self._monotonic()
        if not force and now < self._retry_at:
            return False
        self._last_flush = now
        try:
            with _open_directory(self._home, create=True) as directory, _locked(directory):
                scopes = _read(directory)
                key = (self._scope.api_url, self._scope.identity)
                stored = next(
                    (scope for scope in scopes if (scope.api_url, scope.identity) == key), None
                )
                if stored is None:
                    stored = _Scope(*key, None, {})
                    scopes.append(stored)
                for fingerprint, entry in self._scope.entries.items():
                    previous = stored.entries.get(fingerprint)
                    if previous is None or previous.recorded_at <= entry.recorded_at:
                        stored.entries[fingerprint] = entry
                if self._scope.owner_user_id is not None:
                    stored.owner_user_id = self._scope.owner_user_id
                _write(directory, _bounded(scopes))
        except (OSError, LedgerUnavailableError, ValueError) as error:
            self._failures += 1
            delay = min(FLUSH_EVERY_SECONDS * 2 ** min(self._failures - 1, 16), MAX_RETRY_SECONDS)
            self._retry_at = now + delay
            if self._failures == 1:
                code = getattr(error, "errno", None)
                _logger.warning(
                    "native_session.ledger_write_failed: %s",
                    errno.errorcode.get(code, type(error).__name__)
                    if code
                    else type(error).__name__,
                )
            return False
        self._scope.entries.clear()
        self._pending = 0
        self._failures = 0
        self._retry_at = 0.0
        return True

    def close(self) -> None:
        self.flush(force=True)


def open_upload_ledger(
    *,
    api_url: str,
    token: str,
    home: Path | None = None,
    seed: bool = True,
) -> UploadLedger | None:
    """The ledger for this API origin and token, or None when it cannot be used safely
    (the caller then checks every capture with the server, as before the ledger)."""
    try:
        return UploadLedger(api_url=api_url, identity=ledger_identity(token), home=home, seed=seed)
    except (LedgerUnavailableError, OSError, ValueError):
        return None
