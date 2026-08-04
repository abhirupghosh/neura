"""Hookdeck event-gateway trust helpers (project 028).

When webhooks transit Hookdeck, deliveries arrive from Hookdeck's
infrastructure with the original provider headers passed through
unchanged, plus Hookdeck's own delivery signature: an HMAC-SHA256 of the
raw body keyed by the project signing secret, base64-encoded, in
``x-hookdeck-signature`` (and ``x-hookdeck-signature-2`` for the
previous secret during secret rolls).

A valid gateway signature is used as a trust root in two places:
- ``IPAllowlistMiddleware`` — Hookdeck delivery IPs are not GitHub's,
  so verified gateway deliveries bypass the GitHub CIDR allowlist.
- ``HMACMiddleware`` — preview environments cannot always re-verify the
  original provider signature (the DB-stored GitHub App secret only
  exists in the production database), so a verified gateway delivery
  satisfies the HMAC gate.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from fastapi import Request

HOOKDECK_SIGNATURE_HEADER = "x-hookdeck-signature"
HOOKDECK_SIGNATURE_HEADER_2 = "x-hookdeck-signature-2"


def request_hookdeck_signatures(request: Request) -> tuple[str | None, str | None]:
    """Return the (primary, secondary) Hookdeck signature headers, if present."""
    return (
        request.headers.get(HOOKDECK_SIGNATURE_HEADER),
        request.headers.get(HOOKDECK_SIGNATURE_HEADER_2),
    )


def verify_hookdeck_signature(secret: str, body: bytes, *signatures: str | None) -> bool:
    """Return True when any provided signature matches our signing secret.

    During a secret roll Hookdeck signs with both the new and previous
    secret; whichever header matches the one secret we hold wins.
    """
    if not secret:
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()
    return any(sig and hmac.compare_digest(expected, sig) for sig in signatures)
