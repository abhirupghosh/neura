"""Streaming server-side finalize for version-two native snapshots (no plaintext on disk).

Finalize used to decrypt every artifact into a private temporary directory (up to
512 MiB of plaintext) and then validate from disk. It now streams each ciphertext
object from object storage exactly once, entirely in memory:

    R2 piece -> authenticated AES-256-GCM chunk decrypt (fails closed) -> SHA-256 and
    length -> ``NativeSessionCheck.feed`` (record by record)

:class:`ObjectFiles` is the ``files`` mapping handed to the canonical
``security.validate_manifest`` entry point together with a streaming checker
(``NativeSessionCheck`` or ``providers.ProviderSessionCheck``). Its :meth:`chunks`
is the only way to read plaintext; ``validate_manifest`` hashes every chunk and feeds
it to the checker, which validates JSONL record by record (at most
``security.MAX_RECORD_BYTES`` per record) and keeps only per-session state (Claude
lineage, pending tool calls, Codex first-row ``session_meta``, Grok counts). Peak
memory is one ciphertext piece, one decrypted chunk and one record, independent of
the artifact size. The decryptor also checks length and the plaintext SHA-256 at the
end of each object, so a replaced or truncated object fails closed.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import re
from collections.abc import AsyncIterator, Callable, Generator, Iterator, Mapping, Sequence
from contextlib import closing, suppress
from typing import Any
from uuid import UUID

from neura.sessions.envelope import StreamDecryptor
from neura.sessions.models import ArtifactRef
from neura.sessions.object_store import artifact_key
from neura.sessions.security import SnapshotError

READ_TIMEOUT_SECONDS = 120.0
_END = object()
_MISSING_OBJECT = {"NoSuchKey", "404", "NotFound"}
# An S3 error code is a short CamelCase constant; anything else is not logged as such.
_S3_CODE = re.compile(r"[A-Za-z0-9.]{1,64}")

logger = logging.getLogger(__name__)


class ObjectReadError(Exception):
    """Object storage failed, not the content.

    Deliberately not a ValueError/OSError/KeyError: the canonical validators turn
    those into content errors, and a storage outage must never look like bad content.
    """

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def s3_error_code(exc: BaseException) -> str | None:
    """The S3 ``Error.Code`` of a botocore ClientError (a constant), else None."""
    response = getattr(exc, "response", None)
    error = response.get("Error") if isinstance(response, dict) else None
    code = error.get("Code") if isinstance(error, dict) else None
    return code if isinstance(code, str) and _S3_CODE.fullmatch(code) else None


def log_storage_failure(event: str, exc: BaseException) -> None:
    """Make an object-storage failure visible without its text.

    Only the exception type and the S3 error code: exception messages can carry
    endpoints, presigned URLs, keys or content, so they are never logged.
    """
    logger.warning(
        "%s error=%s s3_code=%s", event, type(exc).__name__, s3_error_code(exc) or "none"
    )


def _storage_code(exc: BaseException) -> str:
    if s3_error_code(exc) in _MISSING_OBJECT:
        return "upload_incomplete"
    log_storage_failure("native_session.finalize_object_read_failed", exc)
    return "object_storage_unavailable"


class ObjectFiles(Mapping[str, bytes]):
    """Stream-only ``path -> plaintext`` view over one upload's ciphertext objects.

    Used from a worker thread: each object read bridges to the event loop that owns
    the async object-store client. Membership, iteration and length never touch
    storage. :meth:`chunks` streams, decrypts and verifies one object; whole-file
    access (``view[path]``) is refused so nothing can silently buffer an artifact.
    Call :meth:`close` from the same worker thread when done.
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
    ) -> None:
        self._store = store
        self._loop = loop
        self._owner = owner_user_id
        self._upload_id = UUID(str(upload_id))
        self._data_key = data_key
        self._artifacts = tuple(artifacts)
        self._index = {ref.path: index for index, ref in enumerate(self._artifacts)}
        self._read_timeout = read_timeout
        self._open: list[Generator[bytes, None, None]] = []
        self.downloads = 0

    # -- Mapping protocol (no I/O) ----------------------------------------------

    def __iter__(self) -> Iterator[str]:
        return iter(ref.path for ref in self._artifacts)

    def __len__(self) -> int:
        return len(self._artifacts)

    def __contains__(self, path: object) -> bool:
        # Mapping's default __contains__ calls __getitem__.
        return isinstance(path, str) and path in self._index

    def __getitem__(self, path: str) -> bytes:
        if not isinstance(path, str) or path not in self._index:
            raise KeyError(path)
        # A programming error, never a content verdict: finalize must stream.
        raise NotImplementedError("ObjectFiles is stream-only; use chunks(path)")

    # -- Streaming ------------------------------------------------------------------

    def chunks(self, path: str) -> Iterator[bytes]:
        """Stream one artifact's verified plaintext, chunk by chunk.

        Every chunk is AEAD-authenticated before it is yielded; length and the
        plaintext SHA-256 are checked after the last one (``integrity_mismatch``).
        Storage failures raise :class:`ObjectReadError`.
        """
        if not isinstance(path, str) or path not in self._index:
            raise KeyError(path)
        stream = self._stream(self._index[path])
        self._open.append(stream)
        return stream

    def close(self) -> None:
        """Close every stream a validator left suspended (on the caller's thread)."""
        while self._open:
            self._open.pop().close()

    # -- Internals --------------------------------------------------------------

    def _stream(self, index: int) -> Generator[bytes, None, None]:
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
                yield from decryptor.feed(piece)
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
                self._close_iterator(closer)

    def _close_iterator(self, closer: Callable[[], Any]) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            # Finalized on the loop thread (e.g. by garbage collection): blocking on
            # the loop from itself would deadlock, so schedule the close instead.
            self._loop.create_task(closer())
            return
        with suppress(ObjectReadError):
            self._call(closer)
