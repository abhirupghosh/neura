"""Tests for package imports."""

from __future__ import annotations


def test_myra_package_imports() -> None:
    """All sub-packages are importable."""
    import neura
    import neura.config

    assert neura.__version__ == "0.1.0"
    assert neura.config is not None

    from neura import agents, events, flows, git, github, queue, router, server

    assert all(
        mod is not None for mod in [server, queue, router, flows, agents, git, github, events]
    )


def test_main_entry_point_exists() -> None:
    """main.py exists and is importable."""
    from neura.main import app, main

    assert app is not None
    assert main is not None
