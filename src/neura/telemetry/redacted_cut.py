"""Cut team-readable text short without leaking a secret across the cut.

A secret clipped by a cut is too short for its pattern: ``ghp_aB3dE5`` is not
a GitHub token any more, so redacting *after* the cut leaks its prefix. Every
place that shows the first ``n`` characters of transcript text to the team
(summary-mode tool payloads, the session subject, an oversized event's
preview) therefore redacts first, over a bounded head that runs past the cut,
and only then cuts. :func:`redact_head` is that step, in one place.

:func:`drop_partial_token` is the read-side guard for text that was already
cut raw before it was stored: it drops the token the cut may have ended
inside.

This module is deliberately separate from :mod:`neura.telemetry.redaction`:
that module's code is fingerprinted into the stored L1 rule version
(:func:`neura.telemetry.redaction.pattern_fingerprint`), and how a reader
cuts redacted text changes nothing stored there.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from neura.telemetry.redaction import redact_text

#: Characters a credential can be made of: base64 (standard and URL-safe),
#: hex, JWT dots, percent-encoding, ``~``. A cut inside a run of these may
#: have split a secret.
TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_+/=.~%")


#: How far past ``keep + lookahead`` a head may run to finish the one token
#: that straddles the window's edge (a long JWT or base64 blob has no
#: whitespace to step back to). A run longer still is cut there: that edge is
#: so far past ``keep`` that only redaction shrinking the head by as much
#: could bring it into view, and the entropy layer judges the run's head.
MAX_TOKEN_RUN_CHARS = 8192
_WHITESPACE_RE = re.compile(r"\s")

#: Redacted heads already computed in the current scope, by raw head (see
#: :func:`redaction_memo`). ``None`` outside one.
_memo: ContextVar[dict[str, str] | None] = ContextVar("redacted_cut_memo", default=None)


@contextmanager
def redaction_memo() -> Iterator[None]:
    """Reuse :func:`redact_head` results inside this block.

    One event's summary reads the same raw text several times — the event's
    one-line summary, its content block, the tool input under both — and
    each read used to redact the same head again. Scope it to one event (or
    one response), not a process: the memo holds raw text.
    """
    token = _memo.set({})
    try:
        yield
    finally:
        _memo.reset(token)


def _raw_head(text: str, keep: int, lookahead: int) -> str:
    """The raw head :func:`redact_head` redacts: through ``keep``, ending on a
    whitespace boundary (or the text's end), never inside a token."""
    if len(text) <= keep + lookahead:
        return text
    head = text[: keep + lookahead]
    edge = max(head.rfind(" "), head.rfind("\n"), head.rfind("\t"), head.rfind("\r"))
    if edge >= keep:
        return head[:edge]
    # No whitespace in the window past ``keep``: one token runs over its
    # edge. Read it to its end (bounded) rather than cut it.
    bound = keep + lookahead + MAX_TOKEN_RUN_CHARS
    found = _WHITESPACE_RE.search(text, keep + lookahead, bound)
    if found is not None:
        return text[: found.start()]
    return text[:bound]


def redact_head(text: str, keep: int, lookahead: int) -> str:
    """The redacted head of ``text`` that covers its first ``keep`` characters.

    Reads ``keep + lookahead`` raw characters and steps back to the last
    whitespace at or past ``keep``, so the edge itself does not split a
    token; when there is none (one long token straddles the edge), reads on
    to that token's end, up to :data:`MAX_TOKEN_RUN_CHARS` further. Then
    redacts. The caller cuts the result
    to what it shows; cutting a ``[REDACTED:…]`` marker leaks nothing.
    ``text`` that fits in ``keep + lookahead`` is redacted whole.
    """
    return redact_head_covered(text, keep, lookahead)[0]


def redact_head_covered(text: str, keep: int, lookahead: int) -> tuple[str, bool]:
    """:func:`redact_head`, and whether the raw head reached the end of ``text``.

    ``covered`` is what a caller deciding "was anything cut?" needs: a raw
    length against the window says nothing when the head read on to a long
    token's end (``see this token <4 KiB JWT>`` is redacted whole, and its
    redacted head is the entire value). Trailing whitespace past the head
    does not count as cut.
    """
    head = _raw_head(text, keep, lookahead)
    covered = len(head) == len(text) or not text[len(head) :].strip()
    memo = _memo.get()
    if memo is None:
        return redact_text(head), covered
    cached = memo.get(head)
    if cached is None:
        cached = memo[head] = redact_text(head)
    return cached, covered


def drop_partial_token(text: str) -> str:
    """``text`` without the run of token characters it ends in.

    For text cut raw at a fixed length before it was stored: the cut may sit
    inside a secret, whose remaining prefix no pattern recognises. Linear in
    the length of the dropped run.
    """
    end = len(text)
    while end > 0 and text[end - 1] in TOKEN_CHARS:
        end -= 1
    return text[:end]
