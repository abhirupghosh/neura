"""``neura.telemetry.redacted_cut``: redact before a cut, never after.

The summary payload cut (``api_telemetry._truncate_summary_text``), the
session subject (``chat_network.preview``) and an oversized event's preview
all route through :func:`redact_head`, so these straddle cases pin the one
place the redact-then-cut step lives.
"""

from __future__ import annotations

import pytest

from neura.telemetry.redacted_cut import drop_partial_token, redact_head

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
HEX64 = "a1b2c3d4" * 8


@pytest.mark.parametrize("secret", [GHP, HEX64])
@pytest.mark.parametrize("sep", [" ", "\n", "\t", "\r\n"])
def test_a_secret_straddling_the_keep_point_is_redacted_whole(secret: str, sep: str) -> None:
    keep = 100
    text = "w" * (keep - 20) + sep + "api token " + secret + sep + "more " * 50
    assert text.index(secret) < keep < text.index(secret) + len(secret)

    head = redact_head(text, keep, lookahead=64)

    assert secret[:8] not in head[:keep]
    assert "[REDACTED:" in head


def test_the_lookahead_edge_steps_back_to_whitespace() -> None:
    """A token cut by the lookahead edge itself would leak its prefix too."""
    keep, lookahead = 50, 30
    # The token starts inside the lookahead and runs past its edge.
    text = "w" * keep + " pad " + "api token " + GHP + " tail"
    assert text.index(GHP) < keep + lookahead < text.index(GHP) + len(GHP)

    head = redact_head(text, keep, lookahead)

    assert "ghp_" not in head
    assert head.startswith("w" * keep)


def test_no_whitespace_past_keep_keeps_the_whole_window() -> None:
    text = "x" * 500
    assert redact_head(text, 100, lookahead=50) == "x" * 150


def test_short_text_is_redacted_whole() -> None:
    assert redact_head(f"use {GHP}", 100, lookahead=50) == "use [REDACTED:github_token]"


def test_drop_partial_token() -> None:
    assert drop_partial_token("my token: " + GHP[:12]) == "my token: "
    # ``=`` is base64 padding, so a run through it goes too.
    assert drop_partial_token("export TOKEN=" + GHP[:12]) == "export "
    assert drop_partial_token('{"text": "hello ') == '{"text": "hello '
    assert drop_partial_token("abc") == ""
    assert drop_partial_token("") == ""
