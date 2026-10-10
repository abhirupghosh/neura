"""The main migration command must include both independently merged branches."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_main_migration_head_includes_native_sessions_and_deployment_provenance():
    root = Path(__file__).resolve().parents[1]
    script = ScriptDirectory.from_config(Config(str(root / "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1
    ancestors = {revision.revision for revision in script.walk_revisions()}
    assert {
        "080_native_sessions",
        "081_deployment_provenance",
        "082_merge_sessions_plane",
    } <= ancestors
    assert script.get_revision("082_merge_sessions_plane").down_revision == (
        "080_native_sessions",
        "081_deployment_provenance",
    )
