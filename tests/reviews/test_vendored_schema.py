"""The vendored neura-review schemas are untouched copies of the recorded commit."""

from __future__ import annotations

import hashlib
import json
import os
from importlib import resources
from pathlib import Path

import pytest

from neura.reviews import fingerprint as fp_module
from neura.reviews.validation import SCHEMA_FILES, load_schema

_SCHEMA_DIR = resources.files("neura.reviews").joinpath("schema")
_VENDOR = json.loads(_SCHEMA_DIR.joinpath("VENDOR.json").read_text(encoding="utf-8"))
_CHECKOUT = Path(os.environ.get("NEURA_REVIEW_DIR", "~/data/code/neura-review")).expanduser()
_SOURCE_DIR = _CHECKOUT / "src" / "neura_review" / "schema"


def test_vendor_metadata_names_the_source() -> None:
    assert _VENDOR["source_repo"] == "abhirupghosh/neura-review"
    assert len(_VENDOR["source_commit"]) == 40
    assert sorted(_VENDOR["files"]) == sorted(SCHEMA_FILES)
    assert _VENDOR["fingerprint_version"] == fp_module.FINGERPRINT_VERSION


@pytest.mark.parametrize("name", SCHEMA_FILES)
def test_vendored_file_matches_recorded_hash(name: str) -> None:
    data = _SCHEMA_DIR.joinpath(name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == _VENDOR["files"][name], (
        f"{name} was edited in place; re-vendor it from neura-review and update VENDOR.json"
    )


def test_schemas_parse_and_cross_reference() -> None:
    review = load_schema("review.schema.json")
    finding = load_schema("finding.schema.json")
    assert review["properties"]["findings"]["items"] == {"$ref": "finding.schema.json"}
    assert review["$id"].rsplit("/", 1)[0] == finding["$id"].rsplit("/", 1)[0]


@pytest.mark.skipif(not _SOURCE_DIR.is_dir(), reason="no neura-review checkout to compare with")
@pytest.mark.parametrize("name", SCHEMA_FILES)
def test_no_drift_from_a_local_neura_review_checkout(name: str) -> None:
    vendored = _SCHEMA_DIR.joinpath(name).read_bytes()
    if not (_SOURCE_DIR / name).is_file():
        pytest.skip(f"{_SOURCE_DIR} predates {name}")
    upstream = (_SOURCE_DIR / name).read_bytes()
    if vendored != upstream:
        pytest.fail(
            f"{name} differs from {_SOURCE_DIR}; if neura-review changed the contract, "
            "re-vendor it (see src/neura/reviews/schema/README.md)"
        )


def test_narrative_schema_is_released_and_self_contained() -> None:
    narrative = load_schema("narrative.schema.json")
    assert narrative["$id"].endswith("/review/v1/narrative.schema.json")
    assert narrative["properties"]["schema_version"]["const"] == "narrative-1"
    refs = [v for v in json.dumps(narrative).split('"$ref": ')[1:]]
    assert all(r.startswith('"#/') for r in refs)


def test_narrative_example_validates_and_bad_one_does_not() -> None:
    from neura.reviews.validation import narrative_errors

    example = json.loads(
        (Path(__file__).parent / "fixtures" / "narrative.example.json").read_text("utf-8")
    )
    assert narrative_errors(example) == []
    bad = dict(example, schema_version="narrative-1-draft")
    assert narrative_errors(bad)
    assert narrative_errors({**example, "behavior_changes": []})
