"""Streaming envelope encryption for version-two native-session artifacts.

Encryption at rest, version one: the whole snapshot JSON is Fernet-encrypted with the
dedicated Infisical ``SESSION_STATE_ENCRYPTION_KEY`` and stored in Postgres.

Version two keeps that key as the root and adds a per-snapshot data key (DEK):

* The server mints 32 random bytes per upload and stores ONLY the DEK wrapped with
  Fernet under ``SESSION_STATE_ENCRYPTION_KEY`` (same root key, same fail-closed rules).
* The DEK is returned over TLS only to the verified employee who owns the upload, or
  to a verified employee on an audited pull (the same people who may read plaintext).
* Each artifact is encrypted client-side before it leaves the machine, so object
  storage only ever holds ciphertext. Compromise of the bucket alone yields nothing;
  decryption needs the database row AND the Infisical root key.
* Per-artifact subkey: HKDF-SHA256(DEK, info = upload id + manifest index + path).
  Ciphertext = 4-byte magic + 7-byte random nonce prefix + 1 MiB AES-256-GCM chunks.
  Each chunk nonce is prefix + 32-bit counter + final flag (STREAM construction), so
  chunks cannot be reordered, truncated, extended, or swapped between artifacts.

AES-256-GCM per chunk is authenticated encryption at least as strong as Fernet
(AES-128-CBC + HMAC-SHA256), and neither side ever buffers more than one chunk.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
from collections.abc import Iterable, Iterator
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.fernet import InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from neura.sessions.security import SnapshotError, _cipher

MAGIC = b"NSE1"
PREFIX_BYTES = 7
HEADER_BYTES = len(MAGIC) + PREFIX_BYTES
CHUNK_BYTES = 1024 * 1024
TAG_BYTES = 16
DATA_KEY_BYTES = 32


def new_data_key() -> bytes:
    return secrets.token_bytes(DATA_KEY_BYTES)


def wrap_data_key(data_key: bytes, *, key: str | None = None) -> bytes:
    if len(data_key) != DATA_KEY_BYTES:
        raise SnapshotError("encryption_unavailable")
    return _cipher(key).encrypt(data_key)


def unwrap_data_key(wrapped: bytes, *, key: str | None = None) -> bytes:
    # A missing/invalid root key is a configuration error (encryption_unavailable),
    # never a verdict on the stored ciphertext.
    cipher = _cipher(key)
    try:
        data_key = cipher.decrypt(bytes(wrapped))
    except (InvalidToken, TypeError, ValueError):
        raise SnapshotError("invalid_ciphertext") from None
    if len(data_key) != DATA_KEY_BYTES:
        raise SnapshotError("invalid_ciphertext")
    return data_key


def encode_data_key(data_key: bytes) -> str:
    return base64.urlsafe_b64encode(data_key).decode("ascii")


def decode_data_key(value: object) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}=", value):
        raise SnapshotError("invalid_ciphertext")
    data_key = base64.urlsafe_b64decode(value)
    if len(data_key) != DATA_KEY_BYTES:
        raise SnapshotError("invalid_ciphertext")
    return data_key


def ciphertext_size(plaintext_size: int) -> int:
    """Exact object size, so presigned PUTs can sign Content-Length."""
    if type(plaintext_size) is not int or plaintext_size < 0:
        raise SnapshotError("invalid_snapshot")
    chunks = max(1, -(-plaintext_size // CHUNK_BYTES))
    return HEADER_BYTES + plaintext_size + chunks * TAG_BYTES


def _artifact_key(data_key: bytes, upload_id: str, index: int, path: str) -> AESGCM:
    info = f"neura-native-artifact-v2|{upload_id}|{index}|{path}".encode()
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(data_key)
    return AESGCM(derived)


def _nonce(prefix: bytes, counter: int, final: bool) -> bytes:
    if counter >= 2**32:
        raise SnapshotError("payload_too_large")
    return prefix + counter.to_bytes(4, "big") + (b"\x01" if final else b"\x00")


def encrypt_stream(
    source: BinaryIO,
    plaintext_size: int,
    *,
    data_key: bytes,
    upload_id: str,
    index: int,
    path: str,
) -> Iterator[bytes]:
    """Yield ciphertext for exactly ``plaintext_size`` bytes read from ``source``."""
    aead = _artifact_key(data_key, upload_id, index, path)
    prefix = os.urandom(PREFIX_BYTES)
    yield MAGIC + prefix
    remaining = plaintext_size
    counter = 0
    while True:
        chunk = source.read(min(CHUNK_BYTES, remaining))
        if len(chunk) != min(CHUNK_BYTES, remaining):
            raise SnapshotError("unstable_capture")
        remaining -= len(chunk)
        final = remaining == 0
        yield aead.encrypt(_nonce(prefix, counter, final), chunk, None)
        counter += 1
        if final:
            break
    if source.read(1):
        raise SnapshotError("unstable_capture")


class StreamDecryptor:
    """Incremental decryptor that also hashes plaintext; feed arbitrary-sized pieces."""

    def __init__(
        self, *, data_key: bytes, upload_id: str, index: int, path: str, plaintext_size: int
    ) -> None:
        self._aead = _artifact_key(data_key, upload_id, index, path)
        self._expected = ciphertext_size(plaintext_size)
        self._plaintext_size = plaintext_size
        self._remaining_plain = plaintext_size
        self._buffer = bytearray()
        self._prefix: bytes | None = None
        self._counter = 0
        self._received = 0
        self._done = False
        self.sha256 = hashlib.sha256()

    def feed(self, data: bytes) -> Iterator[bytes]:
        self._received += len(data)
        if self._received > self._expected:
            raise SnapshotError("integrity_mismatch")
        self._buffer.extend(data)
        if self._prefix is None:
            if len(self._buffer) < HEADER_BYTES:
                return
            if bytes(self._buffer[: len(MAGIC)]) != MAGIC:
                raise SnapshotError("invalid_ciphertext")
            self._prefix = bytes(self._buffer[len(MAGIC) : HEADER_BYTES])
            del self._buffer[:HEADER_BYTES]
        while not self._done:
            plain = min(CHUNK_BYTES, self._remaining_plain)
            need = plain + TAG_BYTES
            if len(self._buffer) < need:
                return
            sealed = bytes(self._buffer[:need])
            del self._buffer[:need]
            final = self._remaining_plain - plain == 0
            try:
                chunk = self._aead.decrypt(_nonce(self._prefix, self._counter, final), sealed, None)
            except InvalidTag:
                raise SnapshotError("integrity_mismatch") from None
            self._counter += 1
            self._remaining_plain -= len(chunk)
            self._done = final
            self.sha256.update(chunk)
            yield chunk

    def finish(self, expected_sha256: str) -> None:
        if (
            not self._done
            or self._buffer
            or self._received != self._expected
            or self.sha256.hexdigest() != expected_sha256
        ):
            raise SnapshotError("integrity_mismatch")


def decrypt_chunks(
    pieces: Iterable[bytes],
    *,
    data_key: bytes,
    upload_id: str,
    index: int,
    path: str,
    plaintext_size: int,
    sha256: str,
) -> Iterator[bytes]:
    """Decrypt a ciphertext stream, verifying length and plaintext SHA-256 at the end."""
    decryptor = StreamDecryptor(
        data_key=data_key,
        upload_id=upload_id,
        index=index,
        path=path,
        plaintext_size=plaintext_size,
    )
    for piece in pieces:
        yield from decryptor.feed(piece)
    decryptor.finish(sha256)
