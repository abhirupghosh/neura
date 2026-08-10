"""Tests for :func:`neura.db.pg_text.sanitize_pg_text`.

The two hazards this exists for — U+0000 and unpaired UTF-16
surrogates — are both legal in a Python ``str`` and both fatal at the
Postgres bind boundary, so the walker has to be exactly right about
which code points it drops and which it keeps.
"""

from __future__ import annotations

import json

import pytest

from neura.db.pg_text import sanitize_pg_text


class TestStrings:
    def test_clean_string_passes_through_unchanged(self) -> None:
        value = "Salesforce, SAP ECC — ~40k tickets/month"
        assert sanitize_pg_text(value) is value

    def test_drops_nul(self) -> None:
        assert sanitize_pg_text("epic\x00cerner") == "epiccerner"

    def test_drops_multiple_nuls(self) -> None:
        assert sanitize_pg_text("\x00a\x00b\x00") == "ab"

    def test_drops_lone_high_surrogate(self) -> None:
        assert sanitize_pg_text("epic" + chr(0xD83D)) == "epic"

    def test_drops_lone_low_surrogate(self) -> None:
        assert sanitize_pg_text("a" + chr(0xDC00) + "b") == "ab"

    def test_keeps_valid_surrogate_pair(self) -> None:
        # An emoji is a single code point in Python; a browser that
        # split one mid-pair is what produces the lone halves above.
        assert sanitize_pg_text("smile 😀 here") == "smile 😀 here"

    def test_keeps_pair_while_dropping_an_adjacent_lone_half(self) -> None:
        value = "broken " + chr(0xD83D) + " done 😀"
        assert sanitize_pg_text(value) == "broken  done 😀"

    def test_result_is_always_utf8_encodable(self) -> None:
        """The property that actually matters — asyncpg encodes to UTF-8."""
        value = "a" + chr(0xD800) + "b" + chr(0xDFFF) + "\x00c"
        with pytest.raises(UnicodeEncodeError):
            value.encode("utf-8")
        sanitize_pg_text(value).encode("utf-8")

    def test_is_idempotent(self) -> None:
        value = "x\x00y" + chr(0xD800)
        once = sanitize_pg_text(value)
        assert sanitize_pg_text(once) == once

    def test_literal_backslash_u0000_text_is_untouched(self) -> None:
        """NEURA-658: only real code points are dropped, not their spelling."""
        value = "we hit a \\u0000 in the export"
        assert sanitize_pg_text(value) == value
        assert json.loads(json.dumps(sanitize_pg_text(value))) == value


class TestContainers:
    def test_walks_dict_values(self) -> None:
        assert sanitize_pg_text({"a": "x\x00y"}) == {"a": "xy"}

    def test_walks_dict_keys(self) -> None:
        assert sanitize_pg_text({"k\x00ey": "v"}) == {"key": "v"}

    def test_walks_lists_and_nesting(self) -> None:
        payload = {"outer": [{"inner": ["a\x00b", "c" + chr(0xD800)]}]}
        assert sanitize_pg_text(payload) == {"outer": [{"inner": ["ab", "c"]}]}

    def test_walks_tuples_and_preserves_the_type(self) -> None:
        assert sanitize_pg_text(("a\x00", "b")) == ("a", "b")

    def test_non_string_scalars_pass_through(self) -> None:
        payload = {"n": 1, "f": 1.5, "b": True, "z": None}
        assert sanitize_pg_text(payload) == payload

    def test_does_not_mutate_the_input(self) -> None:
        payload = {"a": "x\x00y"}
        sanitize_pg_text(payload)
        assert payload == {"a": "x\x00y"}
