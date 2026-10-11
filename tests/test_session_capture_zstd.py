"""Compressed Codex rollouts (`.jsonl.zst`): disposable synthetic stores only."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest
import zstandard

from neura.sessions import capture
from neura.sessions.capture import (
    CaptureGap,
    capture_fingerprint,
    capture_one,
    capture_spooled,
)
from neura.sessions.providers import validate_provider_files
from neura.sessions.security import SnapshotError, snapshot_id
from tests._session_capture_helpers import SID, Store, claude, codex
from tests._session_capture_helpers import store as capture_store

store = capture_store


def compress(plain: Path, data: bytes | None = None, **options) -> Path:
    """Mimic Codex's cold-rollout compression: sibling `.zst`, same mtime, plain removed."""
    original = plain.read_bytes() if data is None else data
    mtime = plain.stat().st_mtime_ns
    target = plain.with_name(plain.name + ".zst")
    target.write_bytes(zstandard.ZstdCompressor(level=3, **options).compress(original))
    os.utime(target, ns=(mtime, mtime))
    plain.unlink()
    return target


def gaps_of(store: Store) -> tuple[list, list[tuple[str, str]]]:
    gaps: list[CaptureGap] = []
    snapshots = store.snapshots(on_gap=gaps.append)
    return snapshots, [(gap.provider, gap.code) for gap in gaps if gap.provider != "devin"]


@pytest.mark.parametrize("archived", [False, True])
def test_compressed_rollout_is_discovered_under_its_canonical_plain_path(
    store: Store, archived: bool
) -> None:
    plain = codex(store, archived=archived)
    compress(plain)
    (session,) = [s for s in store.sessions() if s.provider == "codex"]
    assert session.compressed is True
    assert session.path == str(plain.relative_to(store.roots["codex"]))
    assert session.path.endswith(".jsonl") and session.external_session_id == SID


ASSISTANT = {
    "type": "response_item",
    "timestamp": "2026-10-07T12:00:02Z",
    "payload": {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": "synthetic native reply"}],
    },
}


def test_compressed_capture_uploads_the_exact_decompressed_rollout(store: Store) -> None:
    plain = codex(store)
    with plain.open("ab") as stream:
        stream.write((json.dumps(ASSISTANT) + "\n").encode())
    original = plain.read_bytes()
    compress(plain)
    snapshot = capture_one(store.sessions()[0])
    (artifact,) = snapshot.artifacts
    assert artifact.path.endswith(f"-{SID}.jsonl")
    assert base64.b64decode(artifact.data_base64) == original
    assert artifact.sha256 == hashlib.sha256(original).hexdigest()
    with capture_spooled(store.sessions()[0]) as spooled:
        validate_provider_files(spooled.manifest, spooled.files)
        assert spooled.manifest.artifacts[0].size_bytes == len(original)


def test_same_rollout_plain_then_compressed_is_one_identity(store: Store) -> None:
    """Codex preserves the mtime on compression, so nothing in the identity changes."""
    plain = codex(store)
    first = capture_one(store.sessions()[0])
    state = capture._NativeCapture(home=store.home, provider_roots=store.roots)
    assert len(store.snapshots(capture_state=state)) == 1
    assert state._acknowledged == {capture_fingerprint(first)}
    compress(plain)
    second = capture_one(store.sessions()[0])
    assert snapshot_id(second) == snapshot_id(first)
    assert capture_fingerprint(second) == capture_fingerprint(first)
    assert store.snapshots(capture_state=state) == []


def test_plain_and_compressed_siblings_are_never_both_captured(store: Store) -> None:
    plain = codex(store)
    data = plain.read_bytes()
    compress(plain)
    plain.write_bytes(data)  # Codex mid-materialization: both representations exist.
    sessions = [s for s in store.sessions() if s.provider == "codex"]
    assert [(s.compressed, s.path.endswith(".jsonl")) for s in sessions] == [(False, True)]
    snapshots, gaps = gaps_of(store)
    assert len(snapshots) == 1 and gaps == []


def test_plain_sibling_appearing_during_capture_is_unstable(store: Store) -> None:
    plain = codex(store)
    data = plain.read_bytes()
    compress(plain)
    session = store.sessions()[0]
    plain.write_bytes(data)
    with pytest.raises(SnapshotError) as error:
        capture_one(session)
    assert error.value.code == "unstable_capture"


def test_concatenated_frames_are_one_rollout(store: Store) -> None:
    plain = codex(store)
    original = plain.read_bytes()
    head, tail = original.split(b"\n", 1)
    target = compress(plain)
    encoder = zstandard.ZstdCompressor(level=3)
    target.write_bytes(encoder.compress(head + b"\n") + encoder.compress(tail))
    snapshot = capture_one(store.sessions()[0])
    assert base64.b64decode(snapshot.artifacts[0].data_base64) == original


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda blob: blob[:-3],  # truncated final frame
        lambda blob: blob + b"not a zstd frame",  # trailing garbage
        lambda blob: b"",  # empty file
        lambda blob: b'{"type":"session_meta"}\n',  # plain JSONL under a .zst name
    ],
)
def test_corrupt_compressed_rollouts_fail_closed(store: Store, corrupt) -> None:
    target = compress(codex(store))
    target.write_bytes(corrupt(target.read_bytes()))
    snapshots, gaps = gaps_of(store)
    assert snapshots == [] and gaps == [("codex", "unsupported_schema")]


def test_truncation_at_a_record_boundary_is_still_detected() -> None:
    """A frame cut short can decode to whole JSONL lines; only the frame end proves it."""
    # 64-byte lines: every 128 KiB zstd block ends exactly on a newline.
    data = b"".join(b'{"n":%057d}\n' % index for index in range(3 * 2048))
    blob = zstandard.ZstdCompressor(level=1).compress(data)
    for cut in range(len(blob) - 1, 0, -1):
        partial = zstandard.ZstdDecompressor().decompressobj().decompress(blob[:cut])
        if partial and partial.endswith(b"\n") and len(partial) < len(data):
            break
    else:
        raise AssertionError("fixture has no record-aligned truncation point")
    with pytest.raises(SnapshotError) as error:
        b"".join(capture._zstd_chunks(iter([blob[:cut]])))
    assert error.value.code == "unsupported_schema"
    assert b"".join(capture._zstd_chunks(iter([blob]))) == data


def test_zip_bomb_ratio_is_refused_before_full_output(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = codex(store)
    lines = plain.read_bytes().split(b"\n")
    filler = json.dumps(
        {
            "type": "response_item",
            "timestamp": "2026-10-07T12:00:02Z",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "a" * (8 * 1024 * 1024)}],
            },
        }
    ).encode()
    compress(plain, lines[0] + b"\n" + filler + b"\n")
    produced: list[int] = []
    actual = capture._zstd_chunks

    def observed(chunks):
        for piece in actual(chunks):
            produced.append(len(piece))
            yield piece

    monkeypatch.setattr(capture, "_zstd_chunks", observed)
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code == "payload_too_large"
    # Refused near the 1 MiB ratio floor, far below the 8 MiB the frame declares.
    assert sum(produced) < 4 * 1024 * 1024


def test_decompressed_size_is_capped_at_the_artifact_limit(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = codex(store)
    original = plain.read_bytes()
    compress(plain)
    monkeypatch.setattr(capture, "MAX_ARTIFACT_BYTES", len(original) - 1)
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code == "payload_too_large"


def test_oversized_window_fails_closed(store: Store) -> None:
    plain = codex(store)
    params = zstandard.ZstdCompressionParameters.from_level(3, window_log=26)
    # Streaming with an unknown size keeps the 64 MiB window in the frame header.
    encoder = zstandard.ZstdCompressor(compression_params=params).compressobj()
    blob = encoder.compress(plain.read_bytes()) + encoder.flush()
    assert zstandard.get_frame_parameters(blob).window_size == 1 << 26
    target = plain.with_name(plain.name + ".zst")
    target.write_bytes(blob)
    plain.unlink()
    with pytest.raises(SnapshotError) as error:
        capture_one(store.sessions()[0])
    assert error.value.code == "unsupported_schema"


def test_decoder_output_chunks_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    # Larger slices make one decoder call return several MiB; it is still re-chunked.
    monkeypatch.setattr(capture, "_ZSTD_SLICE", 1 << 20)
    data = b"".join(b"%08d synthetic rollout line\n" % index for index in range(200_000))
    blob = zstandard.ZstdCompressor(level=3).compress(data)
    sizes = [len(chunk) for chunk in capture._zstd_chunks(iter([blob]))]
    assert b"".join(capture._zstd_chunks(iter([blob]))) == data
    assert max(sizes) <= capture.CHUNK_BYTES and len(sizes) > 1
    tiny = [
        len(c)
        for c in capture._zstd_chunks(iter([blob[i : i + 7] for i in range(0, len(blob), 7)]))
    ]
    assert sum(tiny) == len(data)


def test_ratio_bomb_with_no_record_structure_is_refused() -> None:
    blob = zstandard.ZstdCompressor(level=19).compress(b"\n" * (6 * 1024 * 1024))
    with pytest.raises(SnapshotError) as error:
        b"".join(capture._zstd_chunks(iter([blob])))
    assert error.value.code == "payload_too_large"


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_compressed_rollout_link_rules_match_plain_files(store: Store, kind: str) -> None:
    target = compress(codex(store))
    outside = store.home / "outside.jsonl.zst"
    outside.write_bytes(target.read_bytes())
    target.unlink()
    if kind == "symlink":
        target.symlink_to(outside)
    else:
        os.link(outside, target)
    snapshots, gaps = gaps_of(store)
    assert snapshots == [] and gaps == [("codex", "unsafe_path")]


def test_unrecognized_compressed_names_are_reported(store: Store) -> None:
    target = store.roots["codex"] / "sessions/2026/10/07/rollout-not-a-rollout.jsonl.zst"
    target.parent.mkdir(parents=True)
    target.write_bytes(zstandard.ZstdCompressor().compress(b"{}\n"))
    snapshots, gaps = gaps_of(store)
    assert snapshots == [] and gaps == [("codex", "unsupported_schema")]


def test_compressed_flag_is_codex_only(store: Store) -> None:
    claude(store)
    session = replace(store.sessions()[0], compressed=True)
    with pytest.raises(SnapshotError):
        capture_one(session)


def test_backfill_spools_compressed_rollouts_without_gaps(store: Store) -> None:
    plain = codex(store)
    original = plain.read_bytes()
    compress(plain)
    gaps: list[CaptureGap] = []
    state = capture._NativeCapture(home=store.home, provider_roots=store.roots)
    scan = state._scan(on_gap=gaps.append)
    offers = 0
    try:
        while offer := scan._next_offer():
            offers += 1
            (ref,) = offer.snapshot.manifest.artifacts
            assert offer.snapshot.files[ref.path] == original
            scan._acknowledge(offer)
    finally:
        scan.close()
    assert offers == 1
    assert [gap.code for gap in gaps] == ["hosted_unavailable"]


def test_missing_zstandard_costs_only_compressed_rollouts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The compiled wheel is imported lazily: without it a compressed rollout is one
    missing_dependency gap, and capture (and the CLI) still import and run."""
    import subprocess
    import sys

    probe = (
        "import sys; sys.modules['zstandard'] = None; "
        "import neura.sessions.capture, neura.sessions.cli; print('ok')"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=60
    )
    assert result.stdout.strip() == "ok", result.stderr[-500:]
    monkeypatch.setitem(sys.modules, "zstandard", None)
    with pytest.raises(SnapshotError) as caught:
        list(capture._zstd_chunks([zstandard.ZstdCompressor().compress(b"{}\n")]))
    assert caught.value.code == "missing_dependency"


def test_broken_capture_install_is_a_counted_failure_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A watcher whose capture cannot run still prints its counters line."""
    from unittest.mock import Mock

    from neura.sessions.publication import NativePublisher

    def broken(**_options):
        raise ImportError("synthetic broken capture install")

    monkeypatch.setattr(capture, "discover_native_sessions", broken)
    publisher = NativePublisher(Mock(), reuse_signatures=True)
    assert publisher.poll() == {"uploaded": 0, "skipped": 0, "failed": 1}
