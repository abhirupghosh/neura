"""``GET /api/telemetry/export/digests`` — the company-brain feed (telemetry migration 027).

The route's auth (a dedicated service bearer checked against
``TELEMETRY_EXPORT_TOKEN_HASH``), its cursor and its projection, over a stub
digest repository. The repository's SQL — change stamps, tombstones, the
settle horizon — is covered by ``tests/test_telemetry_digest_export_integration.py``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

import neura.telemetry.session_text_derivation as std
from neura.config import Settings, get_settings
from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.telemetry_session_digest_repo import (
    ExportPage,
    UnservableDigestError,
)
from neura.server import api_telemetry_export as export
from neura.server.api_telemetry_export import (
    ERROR_HEADER,
    RETRY_AFTER_SECONDS,
    SETTLE_SECONDS,
    TOKEN_PREFIX,
    configured_token_hashes,
    decode_cursor,
    encode_cursor,
    rewind_cursor,
    telemetry_export_router,
    token_matches,
)
from neura.telemetry.session_digest import OUTCOMES

TOKEN = "svc-export-" + "x" * 40
TOKEN_HASH = hashlib.sha256(TOKEN.encode()).hexdigest()
ROOT_A = "0b4f3a52-3c35-4f3e-9d63-6b8f0c1d2e3a"
ROOT_B = "8d0e6a1b-7a5c-4f1d-b2e3-9c4d5e6f7a8b"
T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
HORIZON = T0 + timedelta(hours=1)
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "TELEMETRY_EXPORT_TOKEN_HASH", TOKEN_HASH)
    monkeypatch.setattr(get_settings(), "APP_PUBLIC_BASE_URL", "https://neura.example")
    export._rate_limiter.reset()
    configured_token_hashes.cache_clear()


def _digest_row(root: str = ROOT_A, *, changed_at: datetime = T0, **extra: Any) -> dict:
    row: dict[str, Any] = {
        "kind": "digest",
        "family_root_session_id": root,
        "changed_at": changed_at,
        "user_id": "user-2",
        "tool": "claude",
        "repo_owner": "abhirupghosh",
        "repo_name": "neura",
        "branch": "main",
        "title": "Repair the alembic head",
        "goal": "Unblock migrations",
        "outcome": "shipped",
        "summary_md": "# Repair the alembic head\n",
        "decisions": [{"what": "rebase", "why": "two heads", "alternatives_rejected": ["merge"]}],
        "dead_ends": [{"tried": "stamp", "why_failed": "hid it"}],
        "gotchas": [{"symptom": "two heads", "cause": "parallel work", "fix": "rebase"}],
        "follow_ups": ["add a CI check"],
        "artifacts": {
            "repos": ["abhirupghosh/neura"],
            "branches": ["main"],
            "prs": [
                {
                    "repo": "abhirupghosh/neura",
                    "number": 412,
                    "url": "https://github.com/abhirupghosh/neura/pull/412",
                    "confidence": "high",
                }
            ],
            "commits": [{"sha": "abc1234", "repo": None, "branch": None}],
            "files_touched": ["a.py"],
        },
        "model": "moonshotai/kimi-k3",
        "prompt_version": "1",
        "redaction_version": "4",
        "input_tokens": 1000,
        "output_tokens": 200,
        "source_watermark": T0,
        "source_units": 5,
        "source_sessions": 2,
        "family_started_at": T0,
        "family_last_activity_at": T0,
        "generated_at": T0,
    }
    row.update(extra)
    return row


def _tombstone(root: str = ROOT_B, *, changed_at: datetime = T0) -> dict:
    return {"kind": "deleted", "family_root_session_id": root, "changed_at": changed_at}


#: ``_client(users=_NO_USER_REPO)``: bootstrap left ``ctx.user_repo`` unset.
_NO_USER_REPO = object()


def _client(
    *, items: list[dict] | None = None, has_more: bool = False, users: object | None = None
) -> tuple[TestClient, AsyncMock]:
    digests = AsyncMock()
    digests.export_page.return_value = ExportPage(items or [], has_more, HORIZON)
    if users is None:
        users = AsyncMock()
        users.list_profiles.return_value = [
            {"id": "user-2", "name": "Ada Lovelace", "email": "ada@abhirupghosh.com"}
        ]
    app = FastAPI()
    app.include_router(telemetry_export_router)
    ctx = SimpleNamespace(telemetry_session_digest_repo=digests)
    if users is not _NO_USER_REPO:
        ctx.user_repo = users
    app.state.ctx = ctx
    return TestClient(app), digests


# ---------------------------------------------------------------- auth


class TestAuth:
    def test_the_setting_defaults_off(self) -> None:
        assert Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="x").TELEMETRY_EXPORT_TOKEN_HASH == ""

    def test_unconfigured_is_503_even_with_a_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(get_settings(), "TELEMETRY_EXPORT_TOKEN_HASH", "")
        client, digests = _client()
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503
        digests.export_page.assert_not_awaited()

    def test_missing_or_wrong_bearer_is_401(self) -> None:
        client, digests = _client()
        assert client.get("/api/telemetry/export/digests").status_code == 401
        wrong = {"Authorization": "Bearer not-the-token"}
        assert client.get("/api/telemetry/export/digests", headers=wrong).status_code == 401
        basic = {"Authorization": f"Basic {TOKEN}"}
        assert client.get("/api/telemetry/export/digests", headers=basic).status_code == 401
        digests.export_page.assert_not_awaited()

    def test_the_shared_api_token_is_not_the_export_token(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "API_AUTH_TOKEN", "shared-dashboard-token")
        client, _ = _client()
        shared = {"Authorization": "Bearer shared-dashboard-token"}
        assert client.get("/api/telemetry/export/digests", headers=shared).status_code == 401

    def test_the_hash_itself_does_not_authenticate(self) -> None:
        client, _ = _client()
        r = client.get(
            "/api/telemetry/export/digests", headers={"Authorization": f"Bearer {TOKEN_HASH}"}
        )
        assert r.status_code == 401

    def test_a_plaintext_token_in_the_hash_setting_never_matches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(get_settings(), "TELEMETRY_EXPORT_TOKEN_HASH", TOKEN)
        client, _ = _client()
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        # Only malformed entries: treated as unconfigured, never compared.
        assert r.status_code == 503

    def test_rotation_accepts_either_listed_token(self, monkeypatch: pytest.MonkeyPatch) -> None:
        nxt = "svc-export-next-" + "y" * 40
        both = f"{TOKEN_HASH.upper()} , {hashlib.sha256(nxt.encode()).hexdigest()}"
        monkeypatch.setattr(get_settings(), "TELEMETRY_EXPORT_TOKEN_HASH", both)
        client, _ = _client()
        for token in (TOKEN, nxt):
            r = client.get(
                "/api/telemetry/export/digests", headers={"Authorization": f"Bearer {token}"}
            )
            assert r.status_code == 200, token

    def test_rate_limited_past_the_cap(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(export._rate_limiter, "max_requests", 2)
        client, _ = _client()
        codes = [client.get("/api/telemetry/export/digests", headers=AUTH).status_code]
        codes += [client.get("/api/telemetry/export/digests", headers=AUTH).status_code]
        codes += [client.get("/api/telemetry/export/digests", headers=AUTH).status_code]
        assert codes == [200, 200, 429]

    def test_failed_auth_does_not_spend_the_shared_bucket(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One global key: a stranger must never be able to hold the collector at 429."""
        monkeypatch.setattr(export._rate_limiter, "max_requests", 2)
        client, _ = _client()
        wrong = {"Authorization": "Bearer not-the-token"}
        codes = [client.get("/api/telemetry/export/digests").status_code]
        codes += [client.get("/api/telemetry/export/digests", headers=wrong).status_code]
        codes += [client.get("/api/telemetry/export/digests", headers=wrong).status_code]
        assert codes == [401, 401, 401]
        assert client.get("/api/telemetry/export/digests", headers=AUTH).status_code == 200


def test_configured_token_hashes_keeps_only_hex_digests() -> None:
    assert configured_token_hashes(f" {TOKEN_HASH.upper()},,nope,{'a' * 63}") == (TOKEN_HASH,)
    assert configured_token_hashes("") == ()


def test_a_malformed_hash_setting_warns_once_not_per_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auth runs before the rate limiter: per-request parsing let probes flood the logs."""
    monkeypatch.setattr(get_settings(), "TELEMETRY_EXPORT_TOKEN_HASH", f"{TOKEN_HASH},nope")
    client, _ = _client()
    with capture_logs() as logs:
        for _ in range(5):
            client.get("/api/telemetry/export/digests")
        assert client.get("/api/telemetry/export/digests", headers=AUTH).status_code == 200
    warnings = [e for e in logs if e["event"] == "telemetry_export.malformed_token_hash"]
    assert len(warnings) == 1


def test_a_minted_token_can_never_pass_for_its_hash() -> None:
    """The §9.4 recipe's prefix is not hex, so a pasted token is named, never compared."""
    pasted = TOKEN_PREFIX + "a" * 60  # 64 characters, like a digest
    with capture_logs() as logs:
        assert configured_token_hashes(pasted) == ()
    assert [e["event"] for e in logs] == ["telemetry_export.plaintext_token_in_hash_setting"]


def test_the_documented_token_recipe_mints_a_prefixed_token() -> None:

    doc = (Path(__file__).parents[1] / "docs" / "telemetry-analytics.md").read_text()
    assert f'token="{TOKEN_PREFIX}$(openssl rand' in doc
    assert "token=$(openssl rand -hex 32)" not in doc


def test_token_matches_compares_digests() -> None:
    assert token_matches(TOKEN, ["0" * 64, TOKEN_HASH])
    assert not token_matches(TOKEN, ["0" * 64])
    assert not token_matches(TOKEN, [])


# ---------------------------------------------------------------- cursor


def _raw_cursor(data: object) -> str:
    """A well-encoded cursor around any JSON value."""
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class TestCursor:
    def test_round_trips_exactly(self) -> None:
        at = datetime(2026, 9, 20, 10, 0, 0, 123456, tzinfo=UTC)
        assert decode_cursor(encode_cursor(at, ROOT_A)) == (at, ROOT_A)

    def test_normalises_the_root_spelling(self) -> None:
        assert decode_cursor(encode_cursor(T0, ROOT_A.upper()))[1] == ROOT_A

    @pytest.mark.parametrize(
        "bad",
        [
            "!!!",
            "e30",  # {}
            encode_cursor(T0, "not-a-uuid"),
            encode_cursor(datetime(2026, 9, 20, 10, 0), ROOT_A),  # naive
            _raw_cursor({"t": T0.isoformat(), "id": 123}),
            _raw_cursor({"t": T0.isoformat(), "id": [ROOT_A]}),
            _raw_cursor({"t": T0.isoformat(), "id": {"id": ROOT_A}}),
            _raw_cursor({"t": 1726826400, "id": ROOT_A}),
            _raw_cursor({"t": T0.isoformat()}),
            _raw_cursor([T0.isoformat(), ROOT_A]),
            _raw_cursor("just a string"),
            _raw_cursor(None),
            # Valid ISO instants that overflow when rewound or converted to UTC.
            _raw_cursor({"t": "0001-01-01T00:00:00+00:00", "id": ROOT_A}),
            _raw_cursor({"t": "0001-01-01T00:00:00+05:00", "id": ROOT_A}),
            _raw_cursor({"t": "9999-12-31T23:59:59-05:00", "id": ROOT_A}),
            # Converts to UTC and rewinds, but the rewound instant does not convert.
            _raw_cursor({"t": "0001-01-01T10:02:00+10:00", "id": ROOT_A}),
            # Nested past the recursion limit: still just a bad cursor.
            pytest.param(
                base64.urlsafe_b64encode(b"[" * 20_000).decode().rstrip("="),
                id="nested-past-recursion-limit",
            ),
        ],
    )
    def test_rejects_anything_else_with_400(self, bad: str) -> None:
        client, digests = _client()
        r = client.get("/api/telemetry/export/digests", params={"since": bad}, headers=AUTH)
        assert r.status_code == 400
        assert r.headers[ERROR_HEADER] == "invalid_cursor"
        digests.export_page.assert_not_awaited()

    @pytest.mark.parametrize(
        "instant",
        [
            "0001-01-01T10:07:00+10:00",
            "0001-01-01T10:05:00+10:00",
            "0001-01-01T00:05:00+00:00",
            "0001-01-01T00:05:00-05:00",
            "9999-12-31T23:59:59+00:00",
            "9999-12-31T23:59:59+05:00",
            T0.isoformat(),
        ],
    )
    def test_every_accepted_cursor_rewinds_to_one_it_accepts(self, instant: str) -> None:
        """The server never hands out a cursor it would reject (positive offsets near year 1)."""
        position = decode_cursor(_raw_cursor({"t": instant, "id": ROOT_A}))
        rewound = rewind_cursor(position)
        assert rewound is not None
        again = decode_cursor(rewound)
        assert decode_cursor(rewind_cursor(again)) == again  # type: ignore[arg-type]


# ---------------------------------------------------------------- page


class TestExportDigests:
    def test_projects_digests_and_tombstones_in_order(self) -> None:
        later = T0 + timedelta(minutes=5)
        client, digests = _client(
            items=[_digest_row(), _tombstone(changed_at=later)], has_more=True
        )
        r = client.get("/api/telemetry/export/digests", params={"limit": 2}, headers=AUTH)
        assert r.status_code == 200
        body = r.json()
        digests.export_page.assert_awaited_once_with(
            after=None, limit=2, settle_seconds=SETTLE_SECONDS
        )
        first, second = body["items"]
        assert first["kind"] == "digest"
        assert first["family_root_session_id"] == ROOT_A
        assert first["url"] == f"https://neura.example/transcripts/{ROOT_A}"
        assert decode_cursor(first["cursor"]) == (T0, ROOT_A)
        d = first["digest"]
        assert d["title"] == "Repair the alembic head" and d["outcome"] == "shipped"
        assert d["owner"] == {
            "user_id": "user-2",
            "name": "Ada Lovelace",
            "email": "ada@abhirupghosh.com",
        }
        assert d["repo"] == "abhirupghosh/neura" and d["branch"] == "main"
        assert d["tool"] == "claude" and d["source_sessions"] == 2
        assert d["artifacts"]["prs"][0]["number"] == 412
        assert d["decisions"][0]["alternatives_rejected"] == ["merge"]
        # Bookkeeping columns stay home.
        for key in ("redaction_version", "input_tokens", "source_units", "kind"):
            assert key not in d
        assert second == {
            "kind": "deleted",
            "family_root_session_id": ROOT_B,
            "changed_at": later.isoformat().replace("+00:00", "Z"),
            "cursor": second["cursor"],
            "url": f"https://neura.example/transcripts/{ROOT_B}",
            "digest": None,
        }
        assert decode_cursor(second["cursor"]) == (later, ROOT_B)
        assert body["next_cursor"] == second["cursor"]
        assert body["has_more"] is True
        assert body["horizon"].startswith("2026-09-20T11:00:00")

    def test_since_is_decoded_into_the_keyset(self) -> None:
        client, digests = _client()
        since = encode_cursor(T0, ROOT_A)
        r = client.get("/api/telemetry/export/digests", params={"since": since}, headers=AUTH)
        assert r.status_code == 200
        digests.export_page.assert_awaited_once_with(
            after=(T0, ROOT_A), limit=50, settle_seconds=SETTLE_SECONDS
        )
        # An empty page resumes from where it was asked.
        assert r.json() == {
            "items": [],
            "next_cursor": since,
            "rewind_cursor": rewind_cursor((T0, ROOT_A)),
            "has_more": False,
            "horizon": r.json()["horizon"],
        }

    def test_an_empty_first_page_has_no_cursor(self) -> None:
        client, _ = _client()
        body = client.get("/api/telemetry/export/digests", headers=AUTH).json()
        assert body["items"] == [] and body["next_cursor"] is None
        assert body["rewind_cursor"] is None

    def test_an_empty_since_is_no_cursor_on_an_empty_page(self) -> None:
        """``since=$CURSOR`` with nothing stored yet: the documented first run."""
        client, digests = _client()
        r = client.get("/api/telemetry/export/digests?since=", headers=AUTH)
        assert r.status_code == 200
        digests.export_page.assert_awaited_once_with(
            after=None, limit=50, settle_seconds=SETTLE_SECONDS
        )
        body = r.json()
        assert body["items"] == []
        assert body["next_cursor"] is None and body["rewind_cursor"] is None

    def test_an_empty_since_is_no_cursor_on_a_page_with_items(self) -> None:
        client, digests = _client(items=[_tombstone()])
        r = client.get("/api/telemetry/export/digests?since=", headers=AUTH)
        assert r.status_code == 200
        digests.export_page.assert_awaited_once_with(
            after=None, limit=50, settle_seconds=SETTLE_SECONDS
        )
        body = r.json()
        assert decode_cursor(body["next_cursor"]) == (T0, ROOT_B)
        assert decode_cursor(body["rewind_cursor"])[0] == T0 - timedelta(seconds=SETTLE_SECONDS)

    def test_rewind_cursor_is_next_cursor_one_settle_window_back(self) -> None:
        """The collector cannot build this itself: the cursor is opaque."""
        later = T0 + timedelta(minutes=5)
        client, _ = _client(items=[_digest_row(), _tombstone(changed_at=later)])
        body = client.get("/api/telemetry/export/digests", headers=AUTH).json()
        assert decode_cursor(body["next_cursor"]) == (later, ROOT_B)
        assert decode_cursor(body["rewind_cursor"]) == (
            later - timedelta(seconds=SETTLE_SECONDS),
            "00000000-0000-0000-0000-000000000000",
        )

    def test_an_empty_page_rewinds_from_its_since(self) -> None:
        client, _ = _client()
        since = encode_cursor(T0, ROOT_A)
        body = client.get(
            "/api/telemetry/export/digests", params={"since": since}, headers=AUTH
        ).json()
        assert decode_cursor(body["rewind_cursor"])[0] == T0 - timedelta(seconds=SETTLE_SECONDS)

    def test_an_empty_page_from_a_rewind_cursor_hands_it_back(self) -> None:
        """Each quiet run must not move the stored resume point back another window."""
        client, _ = _client()
        rewound = rewind_cursor((T0, ROOT_A))
        assert rewound is not None
        for _ in range(3):
            body = client.get(
                "/api/telemetry/export/digests", params={"since": rewound}, headers=AUTH
            ).json()
            assert body["next_cursor"] == rewound and body["rewind_cursor"] == rewound
            rewound = body["rewind_cursor"]

    def test_plain_identifiers_pass_through(self) -> None:
        client, _ = _client(items=[_digest_row(branch=None)])
        d = client.get("/api/telemetry/export/digests", headers=AUTH).json()["items"][0]["digest"]
        assert d["branch"] is None and d["repo"] == "abhirupghosh/neura"

    def test_a_digest_that_will_not_validate_is_a_503_naming_it(self) -> None:
        """Never skipped (the cursor would pass it for good), never a bare 500."""
        client, _ = _client(items=[_digest_row(ROOT_B, artifacts={"prs": "not-a-list"})])
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503 and ROOT_B in r.json()["detail"]

    def test_a_digest_the_repo_cannot_scrub_is_a_503_naming_it(self) -> None:
        client, digests = _client()
        digests.export_page.side_effect = UnservableDigestError(ROOT_A, T0, "JSONDecodeError")
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503 and ROOT_A in r.json()["detail"]

    def test_the_contract_names_the_outcome_vocabulary(self) -> None:
        app = FastAPI()
        app.include_router(telemetry_export_router)
        outcome = app.openapi()["components"]["schemas"]["DigestExportBody"]["properties"][
            "outcome"
        ]
        assert outcome["type"] == "string"
        assert all(o in outcome["description"] for o in OUTCOMES)

    @pytest.mark.parametrize("limit", [0, 201])
    def test_limit_is_bounded(self, limit: int) -> None:
        client, _ = _client()
        r = client.get("/api/telemetry/export/digests", params={"limit": limit}, headers=AUTH)
        assert r.status_code == 422

    def test_owners_are_looked_up_once_for_the_page(self) -> None:
        users = AsyncMock()
        users.list_profiles.return_value = [{"id": "user-2", "name": " ", "email": "a@b.c"}]
        client, _ = _client(
            items=[_digest_row(), _digest_row(ROOT_B, user_id="gone"), _tombstone(ROOT_A)],
            users=users,
        )
        body = client.get("/api/telemetry/export/digests", headers=AUTH).json()
        users.list_profiles.assert_awaited_once_with(["gone", "user-2"])
        owners = [i["digest"]["owner"] for i in body["items"] if i["digest"]]
        # A blank name is no name; an unknown id keeps its id.
        assert owners == [
            {"user_id": "user-2", "name": None, "email": "a@b.c"},
            {"user_id": "gone", "name": None, "email": None},
        ]

    def test_a_failed_owner_lookup_fails_the_page(self) -> None:
        users = AsyncMock()
        users.list_profiles.side_effect = RuntimeError("main db down")
        client, _ = _client(items=[_digest_row()], users=users)
        assert client.get("/api/telemetry/export/digests", headers=AUTH).status_code == 503

    def test_a_tombstone_only_page_needs_no_owner_lookup(self) -> None:
        users = AsyncMock()
        client, _ = _client(items=[_tombstone()], users=users)
        assert client.get("/api/telemetry/export/digests", headers=AUTH).status_code == 200
        users.list_profiles.assert_not_awaited()

    def test_digests_without_a_user_repo_fail_the_page(self) -> None:
        """No owner lookup at all is the same as a failed one: never serve owner-less digests."""
        client, _ = _client(items=[_digest_row()], users=_NO_USER_REPO)
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503 and "Owner lookup" in r.json()["detail"]

    def test_tombstones_without_a_user_repo_still_serve(self) -> None:
        client, _ = _client(items=[_tombstone()], users=_NO_USER_REPO)
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 200 and r.json()["items"][0]["kind"] == "deleted"

    def test_repo_name_alone_when_the_owner_is_unknown(self) -> None:
        client, _ = _client(items=[_digest_row(repo_owner=None)])
        body = client.get("/api/telemetry/export/digests", headers=AUTH).json()
        assert body["items"][0]["digest"]["repo"] == "neura"

    def test_no_digest_repo_is_503(self) -> None:
        app = FastAPI()
        app.include_router(telemetry_export_router)
        app.state.ctx = SimpleNamespace()
        r = TestClient(app).get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503

    @pytest.mark.parametrize(
        "sqlstate",
        [
            "42P01",  # the tombstone table is missing
            "42703",  # changed_at is missing
        ],
    )
    def test_schema_behind_is_503(self, sqlstate: str) -> None:
        client, digests = _client()
        err = RuntimeError("db")
        err.sqlstate = sqlstate  # type: ignore[attr-defined]
        digests.export_page.side_effect = err
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503 and "migration 027" in r.json()["detail"]

    @staticmethod
    def _wrapped_timeout() -> Exception:
        try:
            try:
                raise asyncpg.QueryCanceledError("canceling statement due to statement timeout")
            except asyncpg.QueryCanceledError as inner:
                raise RuntimeError("export read failed") from inner
        except RuntimeError as outer:
            return outer

    @pytest.mark.parametrize(
        "error",
        [
            asyncpg.QueryCanceledError("canceling statement due to statement timeout"),
            _wrapped_timeout(),
        ],
        ids=["bare", "wrapped"],
    )
    def test_a_statement_timeout_is_503(self, error: Exception) -> None:
        """The shared ``_is_query_canceled`` rule, so a wrapped timeout is still a timeout."""
        client, digests = _client()
        digests.export_page.side_effect = error
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503 and "timed out" in r.json()["detail"]

    @pytest.mark.parametrize(
        "error",
        [
            PoolNotConnectedError(),
            asyncpg.ConnectionDoesNotExistError("connection was closed"),
            asyncpg.CannotConnectNowError("the database system is starting up"),
            ConnectionRefusedError(111, "Connection refused"),
            OSError("Name or service not known"),
            TimeoutError(),
            asyncpg.TooManyConnectionsError("sorry, too many clients already"),
        ],
        ids=lambda e: type(e).__name__,
    )
    def test_an_unreachable_telemetry_db_is_503(self, error: Exception) -> None:
        """§9.4 tells the collector an unavailable telemetry DB means retry later."""
        client, digests = _client()
        digests.export_page.side_effect = error
        r = client.get("/api/telemetry/export/digests", headers=AUTH)
        assert r.status_code == 503 and "unavailable" in r.json()["detail"]

    def test_other_errors_propagate(self) -> None:
        client, digests = _client()
        digests.export_page.side_effect = RuntimeError("boom")
        with pytest.raises(RuntimeError):
            client.get("/api/telemetry/export/digests", headers=AUTH)


# ---------------------------------------------------------------- error contract


def _schema_behind() -> Exception:
    err = RuntimeError("db")
    err.sqlstate = "42703"  # type: ignore[attr-defined]
    return err


def _error_response(case: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Drive the route into one error case and return the response."""
    url = "/api/telemetry/export/digests"
    if case == "unconfigured":
        monkeypatch.setattr(get_settings(), "TELEMETRY_EXPORT_TOKEN_HASH", "")
        return _client()[0].get(url, headers=AUTH)
    if case == "no_bearer":
        return _client()[0].get(url)
    if case == "bad_cursor":
        return _client()[0].get(url, params={"since": "!!!"}, headers=AUTH)
    if case == "rate_limited":
        monkeypatch.setattr(export._rate_limiter, "max_requests", 1)
        client = _client()[0]
        client.get(url, headers=AUTH)
        return client.get(url, headers=AUTH)
    if case == "no_digest_repo":
        app = FastAPI()
        app.include_router(telemetry_export_router)
        app.state.ctx = SimpleNamespace()
        return TestClient(app).get(url, headers=AUTH)
    if case == "no_user_repo":
        return _client(items=[_digest_row()], users=_NO_USER_REPO)[0].get(url, headers=AUTH)
    if case == "owner_lookup_failed":
        users = AsyncMock()
        users.list_profiles.side_effect = RuntimeError("main db down")
        return _client(items=[_digest_row()], users=users)[0].get(url, headers=AUTH)
    if case == "unservable":
        client, digests = _client()
        digests.export_page.side_effect = UnservableDigestError(ROOT_A, T0, "JSONDecodeError")
        return client.get(url, headers=AUTH)
    if case == "invalid_row":
        items = [_digest_row(ROOT_B, artifacts={"prs": "not-a-list"})]
        return _client(items=items)[0].get(url, headers=AUTH)
    errors: dict[str, Exception] = {
        "db_unreachable": PoolNotConnectedError(),
        "db_full": asyncpg.TooManyConnectionsError("sorry, too many clients already"),
        "timeout": asyncpg.QueryCanceledError("canceling statement due to statement timeout"),
        "schema_behind": _schema_behind(),
    }
    client, digests = _client()
    digests.export_page.side_effect = errors[case]
    return client.get(url, headers=AUTH)


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("bad_cursor", 400, "invalid_cursor"),
        ("no_bearer", 401, "unauthorized"),
        ("rate_limited", 429, "rate_limited"),
        ("unconfigured", 503, "not_configured"),
        ("no_digest_repo", 503, "not_configured"),
        ("no_user_repo", 503, "not_configured"),
        ("db_unreachable", 503, "unavailable"),
        ("db_full", 503, "unavailable"),
        ("timeout", 503, "unavailable"),
        ("schema_behind", 503, "unavailable"),
        ("owner_lookup_failed", 503, "unavailable"),
        ("unservable", 503, "row_unservable"),
        ("invalid_row", 503, "row_unservable"),
    ],
)
def test_every_error_carries_a_stable_machine_readable_code(
    case: str, status: int, code: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§9.4: the collector branches on ``X-Neura-Export-Error``, never the detail wording.

    Only the retryable codes carry ``Retry-After``; a permanent one must page
    an operator rather than be retried forever.
    """
    r = _error_response(case, monkeypatch)
    assert r.status_code == status, r.text
    assert r.headers[ERROR_HEADER] == code
    assert export.ERROR_CODES[code] is (code in {"rate_limited", "unavailable"})
    if export.ERROR_CODES[code]:
        assert r.headers["Retry-After"] == str(RETRY_AFTER_SECONDS)
    else:
        assert "Retry-After" not in r.headers


def test_the_docs_list_every_error_code() -> None:
    doc = (Path(__file__).parents[1] / "docs" / "telemetry-analytics.md").read_text()
    assert f"`{ERROR_HEADER}`" in doc
    for code in export.ERROR_CODES:
        assert f"`{code}`" in doc, code


def _dependency_calls(dependant: Any) -> list[Any]:
    """Every callable in a route's dependency tree."""
    out: list[Any] = []
    for sub in dependant.dependencies:
        out.append(sub.call)
        out.extend(_dependency_calls(sub))
    return out


def test_the_app_mounts_the_export_without_the_api_token_dependency() -> None:
    """The real app serves the route behind the export bearer and never ``api_auth_dependency``.

    Checked on ``create_app()``'s own route, not the router: a dropped
    ``include_router`` (the collector gets 404) or one mounted with
    ``dependencies=[Depends(api_auth_dependency)]`` (the service bearer gets
    401) both fail here.
    """
    from fastapi.routing import APIRoute

    from neura.main import create_app
    from neura.server.api_auth import api_auth_dependency

    routes = [
        r
        for r in create_app().routes
        if isinstance(r, APIRoute) and r.path == "/api/telemetry/export/digests"
    ]
    assert len(routes) == 1, "the export route is not mounted exactly once"
    calls = _dependency_calls(routes[0].dependant)
    assert export.export_auth_dependency in calls
    assert api_auth_dependency not in calls


# ---------------------------------------------------------------- settle window


def _seconds(value: str) -> float:
    """A Postgres duration as written in the write bounds (``"30s"``, ``"500ms"``, ``"1min"``)."""
    units = {"ms": 0.001, "s": 1, "min": 60}
    number, unit = re.fullmatch(r"(\d+)(ms|s|min)", value).groups()  # type: ignore[union-attr]
    return int(number) * units[unit]


def test_the_settle_window_covers_a_bounded_digest_write() -> None:
    """``SETTLE_SECONDS`` must outlast every digest/tombstone write left open after its stamp.

    From the stamp, a write runs the stamping statement and at most one more
    (``store_digest``: the upsert, then the failure-row delete), each under
    the statement timeout, with an idle gap before each following statement
    and before ``COMMIT``, each under the idle timeout. The window keeps a
    1.5x margin over that worst case.
    """
    statements_after_stamp = 2
    worst = statements_after_stamp * (
        _seconds(std.WRITE_STATEMENT_TIMEOUT) + _seconds(std.WRITE_IDLE_TIMEOUT)
    )
    assert worst > 0
    assert 1.5 * worst <= SETTLE_SECONDS


async def test_write_transactions_bound_idle_time_not_just_statements() -> None:
    """``statement_timeout`` does not cover the gaps or ``COMMIT``; the idle timeout must be set."""
    executed: list[str] = []

    class _Conn:
        async def execute(self, query: str) -> None:
            executed.append(query)

    await std.bound_write_transaction(_Conn())
    assert executed == [
        f"SET LOCAL lock_timeout = '{std.WRITE_LOCK_TIMEOUT}'",
        f"SET LOCAL statement_timeout = '{std.WRITE_STATEMENT_TIMEOUT}'",
        f"SET LOCAL idle_in_transaction_session_timeout = '{std.WRITE_IDLE_TIMEOUT}'",
    ]


# ---------------------------------------------------------------- repo -> route


def _export_column_names() -> list[str]:
    """The names ``export_page``'s digest read selects, from the repository's own constant."""
    from neura.db.repositories.telemetry_session_digest_repo import _EXPORT_COLUMNS

    names = []
    for column in _EXPORT_COLUMNS.split(", "):
        names.append(column.split(" AS ")[-1] if " AS " in column else column.split(".")[-1])
    return names


def test_the_route_serves_rows_shaped_like_the_real_export_read() -> None:
    """The real repository over a fake connection, mounted in the route.

    The stub digest row carries exactly the columns ``_EXPORT_COLUMNS``
    selects, so a column the projection needs that the read drops (or
    renames) fails here instead of as a bare 500 in production.
    """
    from neura.db.repositories.telemetry_session_digest_repo import (
        TelemetrySessionDigestRepository,
    )
    from neura.telemetry.redaction import REDACTION_VERSION
    from tests.test_telemetry_session_digest_repo import _ExportConn, _ExportPool

    ghp = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
    full = _digest_row(
        redaction_version=REDACTION_VERSION,
        branch=f"fix/{ghp}",
        repo_owner=f"o-{ghp}",
        repo_name=f"leak-{ghp}",
    )
    # Stored shapes: JSON columns arrive as text, as asyncpg returns ``jsonb``.
    for key in ("decisions", "dead_ends", "gotchas", "follow_ups", "artifacts"):
        full[key] = json.dumps(full[key])
    names = _export_column_names()
    assert "changed_at" in names and "user_id" in names
    digest = {name: full[name] for name in names}
    later = T0 + timedelta(minutes=1)
    conn = _ExportConn(HORIZON, [digest], [{"family_root_session_id": ROOT_B, "deleted_at": later}])
    repo = TelemetrySessionDigestRepository(SimpleNamespace(pool=_ExportPool(conn)))  # type: ignore[arg-type]
    users = AsyncMock()
    users.list_profiles.return_value = [
        {"id": "user-2", "name": "Ada Lovelace", "email": "ada@abhirupghosh.com"}
    ]
    app = FastAPI()
    app.include_router(telemetry_export_router)
    app.state.ctx = SimpleNamespace(telemetry_session_digest_repo=repo, user_repo=users)

    r = TestClient(app).get("/api/telemetry/export/digests", headers=AUTH)

    assert r.status_code == 200, r.text
    body = r.json()
    assert ghp not in json.dumps(body)
    first, second = body["items"]
    assert first["kind"] == "digest" and first["family_root_session_id"] == ROOT_A
    d = first["digest"]
    assert d["owner"] == {"user_id": "user-2", "name": "Ada Lovelace", "email": "ada@abhirupghosh.com"}
    assert d["title"] == "Repair the alembic head" and d["tool"] == "claude"
    assert d["model"] == "moonshotai/kimi-k3" and d["prompt_version"] == "1"
    assert d["generated_at"].startswith("2026-09-20T10:00:00")
    assert d["decisions"][0]["alternatives_rejected"] == ["merge"]
    assert d["artifacts"]["prs"][0]["number"] == 412
    # The raw identifier columns come out redacted, and ``repo`` from those copies.
    assert d["branch"].startswith("fix/") and "[REDACTED" in d["branch"]
    assert "[REDACTED" in d["repo_owner"] and "[REDACTED" in d["repo_name"]
    assert d["repo"] == f"{d['repo_owner']}/{d['repo_name']}"
    assert second["kind"] == "deleted" and second["family_root_session_id"] == ROOT_B
    assert second["digest"] is None
    assert decode_cursor(body["next_cursor"]) == (later, ROOT_B)


# ---------------------------------------------------------------- external schema

#: The feed's response schema as the collector sees it, checked in. The body
#: embeds the dashboard's digest models (``DigestDecision`` and friends), so a
#: change made for the dashboard would otherwise change the external feed
#: silently. To change the contract on purpose, regenerate it with
#: ``NEURA_UPDATE_EXPORT_SCHEMA=1 uv run pytest tests/test_api_telemetry_export.py -k
#: external_schema`` and review the diff (and §9.4) in the same change.
_SCHEMA_SNAPSHOT = Path(__file__).parent / "fixtures" / "telemetry" / "digest_export_schema.json"


def _referenced_schemas(schemas: dict[str, Any], roots: list[str]) -> dict[str, Any]:
    """``roots`` and every component schema they reach through ``$ref``."""
    out: dict[str, Any] = {}
    pending = list(roots)

    def refs(node: Any) -> list[str]:
        if isinstance(node, dict):
            found = []
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
                found.append(ref.rsplit("/", 1)[-1])
            for value in node.values():
                found.extend(refs(value))
            return found
        if isinstance(node, list):
            return [r for item in node for r in refs(item)]
        return []

    while pending:
        name = pending.pop()
        if name in out:
            continue
        out[name] = schemas[name]
        pending.extend(refs(schemas[name]))
    return dict(sorted(out.items()))


def test_the_external_schema_matches_the_checked_in_snapshot() -> None:
    from neura.main import create_app

    schemas = create_app().openapi()["components"]["schemas"]
    current = _referenced_schemas(
        schemas,
        ["DigestExportResponse", "DigestExportItem", "DigestExportBody", "DigestExportOwner"],
    )
    rendered = json.dumps(current, indent=2, sort_keys=True) + "\n"
    if os.environ.get("NEURA_UPDATE_EXPORT_SCHEMA") == "1":
        _SCHEMA_SNAPSHOT.write_text(rendered)
    assert _SCHEMA_SNAPSHOT.exists(), "run with NEURA_UPDATE_EXPORT_SCHEMA=1 to create it"
    assert json.loads(_SCHEMA_SNAPSHOT.read_text()) == current, (
        "the digest export schema changed; if intended, regenerate the snapshot "
        "(NEURA_UPDATE_EXPORT_SCHEMA=1) and update docs/telemetry-analytics.md §9.4"
    )
