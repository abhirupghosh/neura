"""User identity link model dataclass (project 014, Phase 4a).

Mirrors the row shape of the ``user_identity_links`` table added by
migration ``042_user_identity_links``. See the migration header for
column semantics and the Phase 4a section of
``docs/projects/014-automations/spec.md`` (§Resolution of open
questions item 2) for the binding context.

Conventions follow :mod:`neura.db.models.automation`:

* IDs are stringified UUIDs (matches the codebase convention).
* Timestamps surface as :class:`datetime.datetime`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class UserIdentityLink:
    """Represents one row in the ``user_identity_links`` table.

    A link binds a Neura ``users.id`` to a provider-side person
    identifier (``provider`` + ``external_id``). The Phase 4b fan-out
    resolver consults this table to translate, for example, a Notion
    person UUID extracted from a meeting attendee list into the Neura
    user whose chat list should receive the personalized brief.

    ``verified_at`` is set the moment the user confirms the match in
    the ``/settings/identities`` UI. The column shape leaves room for
    a future asynchronous verification flow (e.g. email round-trip).
    """

    id: str
    user_id: str
    provider: str
    external_id: str
    external_email: str | None
    verified_at: datetime | None
    created_at: datetime
