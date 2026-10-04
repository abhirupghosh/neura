"""``neura.telemetry.redacted_cut``: redact before a cut, never after.

The summary payload cut (``api_telemetry._truncate_summary_text``), the
session subject (``chat_network.preview``) and an oversized event's preview
all route through :func:`redact_head`, so these straddle cases pin the one
place the redact-then-cut step lives.
"""

from __future__ import annotations

import pytest

from neura.telemetry import redacted_cut
from neura.telemetry.redacted_cut import (
    MAX_TOKEN_RUN_CHARS,
    drop_partial_token,
    redact_head,
    redaction_memo,
)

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


def test_a_token_longer_than_the_window_is_read_to_its_end() -> None:
    """No whitespace to step back to: the straddling token is finished, not cut."""
    text = "x" * 500 + " tail " * 100
    assert redact_head(text, 100, lookahead=50) == "x" * 500
    # A long JWT straddling the edge is redacted whole, not clipped to a
    # header-and-claims prefix the JWT pattern no longer recognises.
    jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIx" + "Q" * 3000 + "." + "sig_" + "A" * 43
    text = "w " * 40 + jwt + " after"
    head = redact_head(text, 100, lookahead=50)
    assert "eyJzdWIi" not in head
    assert "[REDACTED:" in head


def test_a_token_run_is_read_at_most_to_its_bound() -> None:
    text = "lead " + "x" * (MAX_TOKEN_RUN_CHARS + 500)
    assert len(redact_head(text, 10, lookahead=10)) == 20 + MAX_TOKEN_RUN_CHARS


def test_a_pem_block_straddling_the_edge_is_redacted_from_begin() -> None:
    body = "\n".join("MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" + f"{i:032d}" for i in range(80))
    pem = f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----"
    text = "see the key below\n" + pem + "\nthanks"
    head = redact_head(text, 500, lookahead=2560)
    assert "MIIEvQIBADAN" not in head[:600]


def test_memo_reuses_a_head_inside_its_scope() -> None:
    calls: list[str] = []

    def counting(text: str) -> str:
        calls.append(text)
        return text.upper()

    text = "a " * 400
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(redacted_cut, "redact_text", counting)
        with redaction_memo():
            first = redact_head(text, 100, lookahead=50)
            assert redact_head(text + " different tail", 100, lookahead=50) == first
        assert len(calls) == 1
        redact_head(text, 100, lookahead=50)
        assert len(calls) == 2  # outside the scope: no memo


def test_short_text_is_redacted_whole() -> None:
    assert redact_head(f"use {GHP}", 100, lookahead=50) == "use [REDACTED:github_token]"


def test_drop_partial_token() -> None:
    assert drop_partial_token("my token: " + GHP[:12]) == "my token: "
    # ``=`` is base64 padding, so a run through it goes too.
    assert drop_partial_token("export TOKEN=" + GHP[:12]) == "export "
    assert drop_partial_token('{"text": "hello ') == '{"text": "hello '
    assert drop_partial_token("abc") == ""
    assert drop_partial_token("") == ""


def test_redact_head_covered_says_whether_the_head_reached_the_end() -> None:
    from neura.telemetry.redacted_cut import redact_head_covered

    jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0In0" * 200 + ".c2lnbmF0dXJl"
    # The head reads on to the end of a long token straddling the window.
    head, covered = redact_head_covered("see this token " + jwt, 20, 10)
    assert (head, covered) == ("see this token [REDACTED:jwt]", True)
    # Words past the window are left out.
    head, covered = redact_head_covered("word " * 100, 20, 10)
    assert not covered and len(head) < 100
    # Trailing whitespace past the head is not "left out".
    assert redact_head_covered("short text" + " " * 50, 10, 5)[1] is True
