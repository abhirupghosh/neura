"""Opt-in two-employee handoff against an explicitly disposable local main DB."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi import FastAPI

from neura.db.connection import DatabasePool
from neura.db.repositories.user_api_token_repo import UserApiTokenRepository
from neura.db.repositories.user_repo import UserRepository
from neura.server import api_auth
from neura.server.api_employee_sessions import employee_sessions_router
from neura.sessions.models import GitBinding, NativeArtifact, SessionSnapshot
from neura.sessions.repository import EmployeeSessionRepository
from neura.sessions.service import EmployeeSessionService

DSN = os.environ.get("NEURA_NATIVE_SESSION_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="Requires an explicit disposable local native DB.")


def snapshot() -> SessionSnapshot:
    sid, message_id, assistant_id = str(uuid4()), str(uuid4()), str(uuid4())
    rows = [
        {
            "type": "user",
            "sessionId": sid,
            "uuid": message_id,
            "parentUuid": None,
            "cwd": "/synthetic/repository",
            "version": "2.1.293",
            "timestamp": "2026-10-07T12:00:00Z",
            "isSidechain": False,
            "userType": "external",
            "message": {"role": "user", "content": "synthetic native conversation"},
        },
        {
            "type": "assistant",
            "sessionId": sid,
            "uuid": assistant_id,
            "parentUuid": message_id,
            "cwd": "/synthetic/repository",
            "version": "2.1.293",
            "timestamp": "2026-10-07T12:00:00Z",
            "isSidechain": False,
            "userType": "external",
            "message": {
                "role": "assistant",
                "id": "msg_synthetic",
                "type": "message",
                "model": "claude-sonnet-4-6",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 12, "output_tokens": 8},
                "content": [{"type": "text", "text": "Synthetic native assistant history."}],
            },
        },
    ]
    data = b"".join((json.dumps(row) + "\n").encode() for row in rows)
    return SessionSnapshot(
        provider="claude",
        external_session_id=sid,
        provider_version="2.1.293",
        captured_at=datetime.now(UTC),
        complete=True,
        source_hostname="synthetic-host",
        source_active=False,
        git=GitBinding(
            repo_url="https://github.com/example/native-fixture.git",
            commit_sha="a" * 40,
            source_cwd="/synthetic/repository",
            dirty=False,
        ),
        artifacts=(
            NativeArtifact(
                path=f"projects/-synthetic-repository/{sid}.jsonl",
                data_base64=base64.b64encode(data).decode("ascii"),
                sha256=hashlib.sha256(data).hexdigest(),
            ),
        ),
    )


@pytest_asyncio.fixture
async def server(monkeypatch):
    from neura.sessions.providers import validate_provider_snapshot

    parsed = urlsplit(DSN or "")
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.removeprefix("/").startswith("neura_native_test")
    pool = DatabasePool(
        host=parsed.hostname,
        port=parsed.port or 5432,
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        db=parsed.path.removeprefix("/"),
        ssl="disable",
    )
    await pool.connect()
    actors = ["NativeOwner_" + uuid4().hex[:20], "NativeRecipient_" + uuid4().hex[:20]]
    tokens = ["synthetic-native-" + uuid4().hex for _ in actors]
    token_repo = UserApiTokenRepository(pool)
    monkeypatch.setattr(api_auth, "_get_api_auth_token", lambda: "synthetic-shared-token")
    try:
        await pool.execute("TRUNCATE employee_session_audit, employee_session_snapshots")
        for actor, token in zip(actors, tokens, strict=True):
            await pool.execute(
                "INSERT INTO users (id,email,name,password_hash,role,is_active) "
                "VALUES (%s,%s,%s,%s,%s,TRUE)",
                (
                    actor,
                    f"synthetic-native-{actor}@abhirupghosh.com",
                    "Synthetic employee",
                    "disabled-local-test",
                    "member",
                ),
            )
            await token_repo.create(user_id=actor, raw_token=token, name="Native fixture")
        user_repo = UserRepository(pool)
        service = EmployeeSessionService(
            EmployeeSessionRepository(pool),
            user_repo,
            Fernet.generate_key().decode("ascii"),
            provider_validator=validate_provider_snapshot,
        )
        app = FastAPI()
        app.state.ctx = SimpleNamespace(
            db_pool=pool, user_repo=user_repo, employee_sessions_service=service
        )
        app.include_router(employee_sessions_router)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://native.test"
        ) as client:
            yield SimpleNamespace(
                client=client, pool=pool, service=service, actors=actors, tokens=tokens
            )
    finally:
        await pool.execute("TRUNCATE employee_session_audit, employee_session_snapshots")
        for actor in actors:
            await pool.execute("DELETE FROM user_api_tokens WHERE user_id=%s", (actor,))
            await pool.execute("DELETE FROM users WHERE id=%s", (actor,))
        await pool.disconnect()


def headers(token):
    return {"Authorization": f"Bearer {token}"}


async def test_real_personal_token_two_employee_encrypted_roundtrip_and_audit(server):
    client, value = server.client, snapshot()
    owner = headers(server.tokens[0])
    recipient = headers(server.tokens[1])
    uploaded = await client.post(
        "/api/employee/sessions/snapshots", headers=owner, json=value.model_dump(mode="json")
    )
    assert uploaded.status_code == 200, uploaded.text
    record = uploaded.json()
    assert record["owner_user_id"] == server.actors[0]
    assert "data_base64" not in uploaded.text
    retry = await client.post(
        "/api/employee/sessions/snapshots", headers=owner, json=value.model_dump(mode="json")
    )
    assert retry.json()["id"] == record["id"]
    found = await client.get("/api/employee/sessions", headers=recipient)
    assert found.status_code == 200 and found.json()["sessions"][0] == record
    assert "data_base64" not in found.text
    pulled = await client.post(f"/api/employee/sessions/{record['id']}/pull", headers=recipient)
    assert pulled.status_code == 200, pulled.text
    assert SessionSnapshot.model_validate(pulled.json()["snapshot"]) == value
    assert pulled.json()["provenance"]["source_owner_user_id"] == server.actors[0]
    prepared = await client.post(
        f"/api/employee/sessions/{record['id']}/prepare", headers=recipient
    )
    assert prepared.status_code == 200 and prepared.json()["mode"] == "fork"
    assert prepared.json()["requires_local_confirmation"] is True
    assert "data_base64" not in prepared.text
    rows = await server.pool.execute("SELECT encrypted_snapshot FROM employee_session_snapshots")
    assert b"synthetic native conversation" not in bytes(rows[0]["encrypted_snapshot"])
    audit = await server.pool.execute(
        "SELECT action,actor_user_id,owner_user_id FROM employee_session_audit ORDER BY created_at"
    )
    assert [row["action"] for row in audit] == ["upload", "upload", "pull", "prepare"]
    assert {row["owner_user_id"] for row in audit} == {server.actors[0]}
    assert audit[-1]["actor_user_id"] == server.actors[1]


async def test_inactive_and_shared_identity_cannot_read_native_state(server):
    value = snapshot()
    uploaded = await server.client.post(
        "/api/employee/sessions/snapshots",
        headers=headers(server.tokens[0]),
        json=value.model_dump(mode="json"),
    )
    assert uploaded.status_code == 200, uploaded.text
    target = f"/api/employee/sessions/{uploaded.json()['id']}/pull"
    denied = await server.client.post(target, headers=headers("synthetic-shared-token"))
    assert denied.status_code == 403 and "data_base64" not in denied.text
    await server.pool.execute("UPDATE users SET is_active=FALSE WHERE id=%s", (server.actors[1],))
    denied = await server.client.post(target, headers=headers(server.tokens[1]))
    assert denied.status_code in {401, 403} and "data_base64" not in denied.text
    rows = await server.pool.execute("SELECT action FROM employee_session_audit")
    assert [row["action"] for row in rows] == ["upload"]


async def test_postgres_rejects_snapshot_and_audit_mutation(server):
    value = snapshot()
    result = await server.client.post(
        "/api/employee/sessions/snapshots",
        headers=headers(server.tokens[0]),
        json=value.model_dump(mode="json"),
    )
    assert result.status_code == 200, result.text
    for query in (
        "UPDATE employee_session_snapshots SET metadata=metadata",
        "DELETE FROM employee_session_snapshots",
        "UPDATE employee_session_audit SET action=action",
        "DELETE FROM employee_session_audit",
    ):
        with pytest.raises(Exception, match="immutable"):
            await server.pool.execute(query)
