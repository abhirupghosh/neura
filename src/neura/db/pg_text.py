"""Strip code points Postgres cannot store from user-supplied text.

Postgres rejects two categories of otherwise-legal Python ``str``
content, and both show up in real user input:

1. **U+0000 (NUL).** Postgres' text layer uses NUL as the C-string
   terminator, so neither ``text`` nor ``jsonb`` can hold it. A ``text``
   bind raises ``22021 character not in repertoire``; a ``jsonb`` bind
   raises on the ``\\u0000`` escape. Originally NEURA-653.
2. **Lone UTF-16 surrogates** — half a pair with no mate. ``jsonb``
   rejects them as ``InvalidTextRepresentationError`` (NEURA-654), and
   asyncpg cannot even encode them for a ``text`` parameter: UTF-8 has
   no representation for an unpaired surrogate, so it raises
   ``UnicodeEncodeError`` client-side.

Neither carries meaning in any domain we store, so dropping the
offending code points is safe and lossless in practice.

**Sanitize the decoded object, never the encoded text.** The first cut
of this (NEURA-653 / NEURA-654) regex-replaced ``\\u0000`` and lone-surrogate
escape sequences in the *output* of ``json.dumps``. That had collateral
damage (NEURA-658): a message containing the literal six characters
``\\u0000`` — someone describing this very bug in a chat — was mangled
into an invalid JSON escape that 500'd the whole batch. Walking the
decoded structure only ever sees the actual code points.

Two callers, deliberately layered:

* :mod:`neura.server.api_website_inquiries` sanitizes the decoded
  request payload **before pydantic validation**. Pydantic 2.12 rejects
  a lone surrogate outright, and its ``ValidationError`` echoes the
  offending input back — which then blows up ``JSONResponse.render``
  with ``UnicodeEncodeError`` and turns a 422 into a 500. Sanitizing
  first means neither pydantic nor Starlette ever sees one.
* :mod:`neura.db.repositories.website_inquiry_repo` sanitizes again at
  the bind boundary, for every column it writes. Belt and braces: the
  route is not the only possible writer.
"""

from __future__ import annotations

import re
from typing import Any

# Quick-reject probe so clean strings skip the per-character walk. NUL
# is checked with a plain ``in`` test inline.
_HAS_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def sanitize_pg_text(value: Any) -> Any:
    """Recursively drop NUL bytes and lone surrogates from ``value``.

    Walks ``dict`` values *and keys*, ``list``/``tuple`` items, and
    ``str`` leaves. Every other type passes through untouched.
    Idempotent, and a no-op (bar the probe) on clean input.
    """
    if isinstance(value, str):
        return _sanitize_str(value)
    if isinstance(value, dict):
        return {sanitize_pg_text(k): sanitize_pg_text(v) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize_pg_text(item) for item in value]
    if isinstance(value, tuple):
        return tuple(sanitize_pg_text(item) for item in value)
    return value


def _sanitize_str(value: str) -> str:
    """Drop NUL and unpaired surrogates, keeping valid surrogate pairs."""
    if "\x00" not in value and not _HAS_SURROGATE_RE.search(value):
        return value

    out_chars: list[str] = []
    i = 0
    n = len(value)
    while i < n:
        ch = value[i]
        cp = ord(ch)
        if cp == 0x00:
            i += 1
            continue
        if 0xD800 <= cp <= 0xDBFF:
            # High surrogate — keep the pair only when its low half
            # follows (a legitimately-encoded astral character).
            if i + 1 < n and 0xDC00 <= ord(value[i + 1]) <= 0xDFFF:
                out_chars.append(ch)
                out_chars.append(value[i + 1])
                i += 2
                continue
            i += 1
            continue
        if 0xDC00 <= cp <= 0xDFFF:
            # Lone low half; any paired low was consumed above.
            i += 1
            continue
        out_chars.append(ch)
        i += 1
    return "".join(out_chars)


__all__ = ["sanitize_pg_text"]
