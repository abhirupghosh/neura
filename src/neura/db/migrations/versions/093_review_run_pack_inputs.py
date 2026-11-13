"""Record which knowledge inputs each review's context pack used.

Revision ID: 093_review_run_pack_inputs
Revises: 092_launcher_prune_payload

The review worker builds the context pack itself
(``neura.reviews.runner_bridge``). Until now nothing recorded whether the pack
had the knowledge base, the taxonomy or the corpus inputs, so a worker image
without them reviewed with none, unobserved. ``review_runs.pack_inputs`` stores
what the pack used, written by the review worker right after ingest:

``{"inputs": {<name>: {"state", "path", "reason"}, ...}, "pins": {...}}``

``inputs`` is the pack manifest's block (neura-review ``packer.pack.
input_states``): ``kb``, ``taxonomy``, ``bugs``, ``split`` and ``themes``, each
``used``, ``absent`` or ``disabled``, and ``kb.commit``. ``pins`` is the image's
``pins.json`` (``scripts/fetch-review-inputs.sh``): the codebase-knowledge and
review-corpus commits it baked. NULL for rows ingested before this column, for
document-less (queued) rows, and for packs whose manifest has no ``inputs``.

Nullable with no default, so ``ADD COLUMN`` is a catalog-only change that does
not rewrite or scan the table. The review worker does not run Alembic, so the
column is kept out of the shared run projections and written by a separate,
best-effort UPDATE (``ReviewRepository.set_pack_inputs``): a worker that starts
before neura-api has applied this migration still ingests and posts, and only
loses ``pack_inputs`` for those runs. Postgres-only, like every migration in this
tree. Downgrade drops the column.
"""

from __future__ import annotations

from alembic import op

revision = "093_review_run_pack_inputs"
down_revision = "092_launcher_prune_payload"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS pack_inputs JSONB")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("ALTER TABLE review_runs DROP COLUMN IF EXISTS pack_inputs")
