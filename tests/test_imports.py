"""Tests for package imports."""

from __future__ import annotations


def test_runners_package_imports() -> None:
    """All sub-packages are importable."""
    import runners
    import runners.config

    assert runners.__version__ == "0.1.0"
    assert runners.config is not None

    from runners import agents, flows, git, github, queue, router, server

    assert all(
        mod is not None for mod in [server, queue, router, flows, agents, git, github]
    )


def test_main_entry_point_exists() -> None:
    """main.py exists and is importable."""
    from runners.main import app, main

    assert app is not None
    assert main is not None
