"""Tests for the retired multi-source backfill CLI stub."""

from __future__ import annotations

import scripts.backfill as backfill


def test_backfill_script_is_retired_stub(capsys) -> None:
    code = backfill.main()
    assert code == 1
    err = capsys.readouterr().err
    assert "removed" in err.lower()
    assert "webhooks" in err.lower()
