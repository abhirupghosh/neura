"""Website-inquiry model dataclass (project 030).

Mirrors the row shape of the ``website_inquiries`` table added by
migration ``068_website_inquiries``. See
``docs/projects/030-website-inquiries/spec.md`` §Data model and
ADR-0028 (``docs/decisions/0028-website-inquiry-ingest.md``) for the
binding context.

Dataclass conventions follow ``src/neura/db/models/automation.py``:

* IDs are stringified UUIDs (matches the codebase convention even
  though the DB stores real ``UUID`` types on this table).
* Enum-like columns are :class:`typing.Literal`; the DB enforces them
  via ``TEXT`` + ``CHECK``, not a native PG enum.
* JSONB columns surface as ``dict[str, Any]`` after the repo decode
  step.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

WebsiteInquiryFormType = Literal["demo", "contact"]
WebsiteInquiryProcessingStatus = Literal[
    "pending",
    "snapshot_done",
    "snapshot_skipped",
    "snapshot_failed",
]


@dataclass
class WebsiteInquiry:
    """Represents one row in the ``website_inquiries`` table.

    ``request_id`` is the website-generated idempotency key (uuid v4);
    the unique constraint on it is what makes ingest replay-safe.

    ``submitted_at`` is stamped by the *website* at send time and is
    therefore advisory — a rescue retry produces a later
    ``submitted_at`` for the same lead. ``received_at`` is stamped by
    Postgres on insert and is the authoritative arrival time.

    ``posthog_snapshot`` / ``posthog_snapshot_at`` / ``processing_status``
    are written by the deferred PostHog interaction-set pull, not by the
    ingest endpoint.
    """

    id: str
    request_id: str
    form_type: WebsiteInquiryFormType
    name: str
    work_email: str
    company: str
    systems: str | None
    topic: str | None
    message: str | None
    context: dict[str, Any]
    submitted_at: datetime | None
    received_at: datetime
    posthog_snapshot: dict[str, Any] | None
    posthog_snapshot_at: datetime | None
    processing_status: WebsiteInquiryProcessingStatus
    created_at: datetime
