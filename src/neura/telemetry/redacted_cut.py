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

from neura.telemetry.redaction import redact_text

#: Characters a credential can be made of: base64 (standard and URL-safe),
#: hex, JWT dots, percent-encoding, ``~``. A cut inside a run of these may
#: have split a secret.
TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_+/=.~%")


def redact_head(text: str, keep: int, lookahead: int) -> str:
    """The redacted head of ``text`` that covers its first ``keep`` characters.

    Reads ``keep + lookahead`` raw characters, steps back to the last
    whitespace at or past ``keep`` so the lookahead edge itself does not split
    a token, and redacts that. The caller cuts the result to what it shows;
    cutting a ``[REDACTED:…]`` marker leaks nothing. ``text`` that fits in
    ``keep + lookahead`` is redacted whole.
    """
    head = text[: keep + lookahead]
    if len(head) < len(text):
        edge = max(head.rfind(" "), head.rfind("\n"), head.rfind("\t"), head.rfind("\r"))
        if edge >= keep:
            head = head[:edge]
    return redact_text(head)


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
