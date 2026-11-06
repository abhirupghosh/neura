"""Neura's fingerprint port stays byte-compatible with neura-review."""

from __future__ import annotations

from neura.reviews.fingerprint import compute_fingerprint, fingerprint
from tests.reviews.helpers import GOLDEN_FINGERPRINTS, golden_review


def test_matches_fingerprints_computed_by_neura_review() -> None:
    findings = golden_review()["findings"]
    assert tuple(fingerprint(f) for f in findings) == GOLDEN_FINGERPRINTS
    assert tuple(f["fingerprint"] for f in findings) == GOLDEN_FINGERPRINTS


def _fp(**overrides: str) -> str:
    args = {
        "taxonomy_class": "wrong-config-source",
        "path": "apps/api/worker.py",
        "existing_code": "redis_url = config.services.cache",
        "mechanism_key": "config-key-unset-in-runtime",
    }
    args.update(overrides)
    return compute_fingerprint(**args)


def test_whitespace_path_and_mechanism_spelling_do_not_matter() -> None:
    assert _fp(existing_code="\tredis_url=config.services.cache\r\n") == _fp()
    assert _fp(path="./apps//api/worker.py") == _fp()
    assert _fp(path="apps\\api\\worker.py") == _fp()
    assert _fp(mechanism_key="Config_Key Unset-in-Runtime") == _fp()


def test_identity_fields_change_the_fingerprint() -> None:
    assert _fp(taxonomy_class="logic-error") != _fp()
    assert _fp(path="apps/api/other.py") != _fp()
    assert _fp(existing_code="redis_url = config.worker.redis_url") != _fp()
    assert _fp(mechanism_key="another-mechanism") != _fp()


def test_line_numbers_do_not_change_the_fingerprint() -> None:
    finding = golden_review()["findings"][0]
    moved = {**finding, "anchor": {**finding["anchor"], "start_line": 90, "end_line": 90}}
    assert fingerprint(moved) == fingerprint(finding)
