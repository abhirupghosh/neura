"""Streaming server-side finalize for version-two native snapshots (no plaintext on disk).

Finalize used to decrypt every artifact into a private temporary directory (up to
512 MiB of plaintext) and then validate from disk. It now works in two passes over
object storage, entirely in memory:

1. **Streaming admission** (:meth:`ObjectFiles.admit_all`). Each ciphertext object is
   streamed from R2, decrypted chunk by chunk (authenticated AES-256-GCM, fails closed),
   hashed and length-checked, and fed to :class:`RecordStream`: a thin streaming
   adapter that splits JSONL on ``\\n`` with a per-record cap and hands each record to
   the existing per-record validator ``security._json`` (strict UTF-8, duplicate keys,
   non-finite numbers, nesting, object type, structural unsafe-state scan). Peak
   memory is one 1 MiB ciphertext piece, one decrypted chunk and one record.

2. **Canonical validation** (:class:`ObjectFiles` as the ``files`` mapping of the
   existing ``validate_manifest`` and provider ``validate_provider_files`` entry
   points). Those validators take whole files and keep cross-row state (Claude
   ``parentUuid`` chains, pending tool calls, Codex first-row ``session_meta``,
   Grok message counts against ``summary.json``), and they are owned and being changed
   elsewhere, so they are called unchanged. The mapping streams and decrypts one file
   into memory on access and re-verifies its hash every time; at most one large file
   is resident (plus a small pinned set of small files), never on disk.

Pass 1 accepts exactly what the canonical generic checks accept, except that a single
record (a JSONL line or a whole ``.json`` document) over ``MAX_RECORD_BYTES`` is
refused as ``payload_too_large`` before it is buffered. Pass 2 is the authority.
"""

from __future__ import annotations

import asyncio
import codecs
import concurrent.futures
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextlib import closing, suppress
from typing import Any
from uuid import UUID

from neura.sessions.envelope import CHUNK_BYTES, StreamDecryptor
from neura.sessions.models import ArtifactRef
from neura.sessions.object_store import artifact_key
from neura.sessions.security import SnapshotError, _json

# One JSONL line or one whole .json document. Generous on purpose: legitimate
# transcripts carry multi-MiB records (large tool results, compactions), and the
# canonical validators already admit any record of a <= 64 MiB file.
MAX_RECORD_BYTES = 16 * 1024 * 1024
# Small files are kept after pass 1 so pass 2 does not download them again.
PIN_BUDGET_BYTES = 16 * 1024 * 1024
READ_TIMEOUT_SECONDS = 120.0
_END = object()


class ObjectReadError(Exception):
    """Object storage failed, not the content.

    Deliberately not a ValueError/OSError/KeyError: the canonical validators turn
    those into content errors, and a storage outage must never look like bad content.
    """

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class RecordStream:
    """Feed decrypted plaintext of one artifact; mirrors ``security._json`` per record.

    Precedence matches the whole-file check within one file: invalid UTF-8 anywhere,
    then a missing final newline, then the first record error. Across records the
    first failing record's code is reported (the whole-file check may report another
    code for a file with several distinct defects; both reject).
    """

    def __init__(self, path: str) -> None:
        if path.endswith(".jsonl"):
            self.kind = "jsonl"
        elif path.endswith(".json"):
            self.kind = "json"
        else:
            self.kind = "text"
        self._decoder = codecs.getincrementaldecoder("utf-8")("strict")
        self._utf8_error = False
        self._buffer = bytearray()
        self._last_byte = b""
        self._records = 0
        self._error: SnapshotError | None = None

    def feed(self, chunk: bytes) -> None:
        for start in range(0, len(chunk), CHUNK_BYTES):
            self._feed(chunk[start : start + CHUNK_BYTES])

    def _feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        self._last_byte = chunk[-1:]
        if not self._utf8_error:
            try:
                self._decoder.decode(chunk)
            except UnicodeDecodeError:
                self._utf8_error = True
        if self.kind == "text":
            return
        if self.kind == "json":
            self._grow(chunk)
            return
        start = 0
        while True:
            newline = chunk.find(b"\n", start)
            if newline < 0:
                self._grow(chunk[start:])
                return
            self._grow(chunk[start:newline])
            self._record(bytes(self._buffer))
            self._buffer.clear()
            start = newline + 1

    def _grow(self, piece: bytes) -> None:
        if self._error is not None and self.kind == "jsonl":
            return  # a record already failed; keep only UTF-8/newline tracking
        if len(self._buffer) + len(piece) > MAX_RECORD_BYTES:
            raise SnapshotError("payload_too_large")
        self._buffer.extend(piece)

    def _record(self, raw: bytes) -> None:
        if self._error is not None:
            return
        try:
            if not raw.decode("utf-8").strip():
                return  # the whole-file check skips blank lines too
        except UnicodeDecodeError:
            return  # reported with file-level precedence by the incremental decoder
        try:
            # The existing per-record validator, fed one newline-terminated record.
            self._records += len(_json(raw + b"\n", True))
        except SnapshotError as error:
            self._error = error

    def finish(self) -> None:
        try:
            self._decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            self._utf8_error = True
        if self._utf8_error:
            raise SnapshotError("unsupported_schema")
        if self.kind == "json":
            _json(bytes(self._buffer), False)
            self._buffer.clear()
            return
        if self.kind != "jsonl":
            return
        if self._last_byte != b"\n":
            raise SnapshotError("incomplete_snapshot")
        if self._error is not None:
            raise self._error
        if self._records == 0:
            raise SnapshotError("unsupported_schema")


def _storage_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    if code in {"NoSuchKey", "404", "NotFound"}:
        return "upload_incomplete"
    return "object_storage_unavailable"


class ObjectFiles(Mapping[str, bytes]):
    """Read-on-demand ``path -> plaintext`` view over one upload's ciphertext objects.

    Used from a worker thread: each read bridges to the event loop that owns the
    async object-store client. Membership, iteration and length never touch storage.
    Every returned value was decrypted and hash/length-verified on this read.
    """

    def __init__(
        self,
        store: Any,
        loop: asyncio.AbstractEventLoop,
        *,
        owner_user_id: str,
        upload_id: UUID,
        data_key: bytes,
        artifacts: Sequence[ArtifactRef],
        read_timeout: float = READ_TIMEOUT_SECONDS,
        pin_budget: int = PIN_BUDGET_BYTES,
    ) -> None:
        self._store = store
        self._loop = loop
        self._owner = owner_user_id
        self._upload_id = UUID(str(upload_id))
        self._data_key = data_key
        self._artifacts = tuple(artifacts)
        self._index = {ref.path: index for index, ref in enumerate(self._artifacts)}
        self._read_timeout = read_timeout
        self._pin_budget = pin_budget
        self._pinned: dict[str, bytes] = {}
        self._pinned_bytes = 0
        self._last: tuple[str, bytes] | None = None
        self.downloads = 0

    # -- Mapping protocol (no I/O except __getitem__) -------------------------

    def __iter__(self) -> Iterator[str]:
        return iter(ref.path for ref in self._artifacts)

    def __len__(self) -> int:
        return len(self._artifacts)

    def __contains__(self, path: object) -> bool:
        # Mapping's default __contains__ calls __getitem__, i.e. a full download.
        return isinstance(path, str) and path in self._index

    def __getitem__(self, path: str) -> bytes:
        if not isinstance(path, str) or path not in self._index:
            raise KeyError(path)
        if path in self._pinned:
            return self._pinned[path]
        if self._last is not None and self._last[0] == path:
            return self._last[1]
        self._last = None  # release the previous large file before reading the next
        chunks: list[bytes] = []
        self._stream(self._index[path], chunks.append)
        data = b"".join(chunks)
        del chunks
        if not self._pin(path, data):
            self._last = (path, data)
        return data

    # -- Passes -----------------------------------------------------------------

    def admit_all(self) -> None:
        """Pass 1: stream, decrypt, verify and record-check every artifact once."""
        for index, ref in enumerate(self._artifacts):
            records = RecordStream(ref.path)
            keep = ref.size_bytes <= self._pin_budget - self._pinned_bytes
            kept: list[bytes] = []

            def sink(
                chunk: bytes,
                records: RecordStream = records,
                keep: bool = keep,
                kept: list[bytes] = kept,
            ) -> None:
                records.feed(chunk)
                if keep:
                    kept.append(chunk)

            self._stream(index, sink)
            records.finish()
            if keep:
                self._pin(ref.path, b"".join(kept))

    def close(self) -> None:
        self._pinned.clear()
        self._pinned_bytes = 0
        self._last = None

    # -- Internals --------------------------------------------------------------

    def _pin(self, path: str, data: bytes) -> bool:
        if path in self._pinned:
            return True
        if len(data) > self._pin_budget - self._pinned_bytes:
            return False
        self._pinned[path] = data
        self._pinned_bytes += len(data)
        return True

    def _stream(self, index: int, sink: Callable[[bytes], None]) -> None:
        ref = self._artifacts[index]
        decryptor = StreamDecryptor(
            data_key=self._data_key,
            upload_id=str(self._upload_id),
            index=index,
            path=ref.path,
            plaintext_size=ref.size_bytes,
        )
        self.downloads += 1
        with closing(self._pieces(artifact_key(self._owner, self._upload_id, index))) as pieces:
            for piece in pieces:
                for chunk in decryptor.feed(piece):
                    sink(chunk)
        decryptor.finish(ref.sha256)

    def _call(self, make: Callable[[], Any]) -> Any:
        try:
            future = asyncio.run_coroutine_threadsafe(make(), self._loop)
        except RuntimeError:
            raise ObjectReadError("object_storage_unavailable") from None
        try:
            return future.result(timeout=self._read_timeout)
        except (concurrent.futures.TimeoutError, concurrent.futures.CancelledError):
            future.cancel()
            raise ObjectReadError("object_storage_unavailable") from None
        except SnapshotError:
            raise
        except Exception as exc:
            raise ObjectReadError(_storage_code(exc)) from None

    def _pieces(self, key: str) -> Iterator[bytes]:
        iterator: AsyncIterator[bytes] = self._store.iter_object(key)

        async def step() -> object:
            try:
                return await iterator.__anext__()
            except StopAsyncIteration:
                return _END

        try:
            while (piece := self._call(step)) is not _END:
                yield piece  # type: ignore[misc]
        finally:
            closer = getattr(iterator, "aclose", None)
            if closer is not None:

                async def close() -> None:
                    await closer()

                with suppress(ObjectReadError):
                    self._call(close)
