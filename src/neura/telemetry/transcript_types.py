"""Shared vocabulary of transcript reads: whose sessions, which coding tool.

Used by the REST read routes (:mod:`neura.server.api_telemetry`) and the
workbench MCP alike, so the MCP does not import a FastAPI router module for a
type, and both advertise the same closed set of values in their schemas.

Not in :mod:`neura.telemetry.session_text`: that module's code is
fingerprinted into the stored L1 rule version, and these types have nothing to
do with what the projection stores.
"""

from __future__ import annotations

from typing import Literal

#: Whose transcripts a read covers (D2, 2026-10-03: transcripts are
#: team-readable). ``team`` is every user's sessions, ``mine`` the caller's.
TranscriptScope = Literal["mine", "team"]

#: The coding tool a session came from. DB-side source of truth is the
#: ``ck_telemetry_sessions_tool`` CHECK in
#: ``db/migrations_telemetry/versions/008_chat_network.py`` (``_TOOLS``).
#: Keep the two in sync: an unlisted value used to reach asyncpg and raise
#: CheckViolation → HTTP 500, which a retrying daemon replays forever.
TelemetryTool = Literal["claude", "codex", "grok", "cursor", "devin"]

#: How far a cross-session (family) search got. ``complete``: every session
#: in the search's scope was searched through its latest activity (as of the
#: projection's ``indexed_through``). ``partial``: some sessions in scope have
#: text the search could not see — projected under older redaction /
#: extraction rules, activity past their (hourly) projection, never projected,
#: or a failed / in-progress projection — or the query matched more units
#: than one search ranks; a miss is not proof of absence.
#: ``timed_out``: the request deadline (or the wait for a search slot) cut it
#: off — refine the query, or retry.
#: ``skipped``: too short, or nothing but stop words / negations.
#: ``unavailable``: the L1 session text is not migrated on this database.
FamilySearchScan = Literal["complete", "partial", "timed_out", "skipped", "unavailable"]

#: How far an in-session search got. ``complete``: everything up to the page
#: (or the session's end) was scanned. ``partial``: the scan stopped at its
#: batch or time bound with events left unread; the resume cursor continues
#: it, so an empty page is "nothing so far", not "nothing". ``timed_out``: a
#: statement timeout (or a spent budget) cut it off. ``skipped``: query too
#: short.
SessionSearchScan = Literal["complete", "partial", "timed_out", "skipped"]
