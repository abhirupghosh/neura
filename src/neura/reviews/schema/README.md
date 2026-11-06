# Vendored neura-review contract

`finding.schema.json` and `review.schema.json` are byte-for-byte copies of the canonical
schemas in `abhirupghosh/neura-review` at the commit recorded in `VENDOR.json`
(`src/neura_review/schema/`). Do not edit them here. To update:

1. Copy both files from the new neura-review commit.
2. Update `source_commit` and the sha256 of each file in `VENDOR.json`.
3. If neura-review bumped `FINGERPRINT_VERSION`, port the recipe change to
   `neura/reviews/fingerprint.py` and update `fingerprint_version`.
4. Run `uv run pytest tests/reviews`. `test_vendored_schema.py` fails on a hash mismatch and,
   when a neura-review checkout is available (`NEURA_REVIEW_DIR`, default
   `~/data/code/neura-review`), on drift from that checkout.

Additive optional fields keep `schema_version` "1"; a breaking change bumps it, and the ingest
endpoint only accepts the versions this copy describes.
