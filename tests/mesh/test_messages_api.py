"""Message API behavior against an in-memory pool. Postgres is not required."""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.mesh.deps import require_mesh_enabled
from neura.server.api_agent_mesh_messages import agent_mesh_messages_router
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

_SCHEMA = """
CREATE TABLE agent_mesh_hosts (
    id TEXT PRIMARY KEY, tenant_id TEXT, user_id TEXT, last_seen_at TEXT
);
CREATE TABLE agent_mesh_sessions (
    id TEXT PRIMARY KEY, tenant_id TEXT, host_id TEXT, user_id TEXT, tool TEXT,
    external_session_id TEXT, state TEXT, reach TEXT, ticket_id TEXT, last_seen_at TEXT
);
CREATE TABLE agent_mesh_messages (
    id TEXT PRIMARY KEY, tenant_id TEXT, thread_id TEXT, reply_to TEXT, depth INTEGER,
    kind TEXT, body TEXT, from_type TEXT, from_user_id TEXT, from_session_id TEXT,
    to_type TEXT, to_ref TEXT, wake_requested INTEGER, idempotency_key TEXT, created_at TEXT,
    UNIQUE (tenant_id, from_user_id, idempotency_key)
);
CREATE TABLE agent_mesh_deliveries (
    id TEXT PRIMARY KEY, tenant_id TEXT, message_id TEXT, recipient_user_id TEXT,
    session_id TEXT, host_id TEXT, route TEXT, status TEXT, via TEXT, detail TEXT,
    dispatched_at TEXT, delivered_at TEXT, escalated_at TEXT, created_at TEXT
);
CREATE TABLE agent_mesh_prefs (
    tenant_id TEXT, user_id TEXT, dnd_until TEXT, updated_at TEXT,
    PRIMARY KEY (tenant_id, user_id)
);
"""


def _bind(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bool):
        return int(value)
    return value


def _translate(query: str, args: tuple) -> tuple[str, tuple]:
    sql = re.sub(r"FOR UPDATE OF \w+(?: SKIP LOCKED)?", "", query, flags=re.I)
    ordered: list = []

    def repl(match: re.Match) -> str:
        ordered.append(args[int(match.group(1)) - 1])
        return "?"

    return re.sub(r"\$(\d+)", repl, sql), tuple(_bind(item) for item in ordered)


class _Conn:
    def __init__(self, raw: sqlite3.Connection) -> None:
        self.raw, self.tx = raw, False

    def is_in_transaction(self) -> bool:
        return self.tx

    def transaction(self) -> _Conn:
        return self

    async def __aenter__(self) -> _Conn:
        self.tx = True
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        self.tx = False
        self.raw.rollback() if exc_type else self.raw.commit()
        return False

    async def fetchval(self, query: str, *args):
        if "set_config" in query:
            return args[0] if args else None
        row = await self.fetchrow(query, *args)
        return None if row is None else next(iter(row.values()))

    async def fetchrow(self, query: str, *args):
        rows = await self.fetch(query, *args)
        return rows[0] if rows else None

    async def fetch(self, query: str, *args):
        sql, bound = _translate(query, args)
        cur = self.raw.execute(sql, bound)
        if cur.description is None:
            return []
        cols = [item[0] for item in cur.description]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    async def execute(self, query: str, *args) -> None:
        await self.fetch(query, *args)


class _Pool:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn

    def acquire(self) -> _Pool:
        return self

    async def __aenter__(self) -> _Conn:
        return self.conn

    async def __aexit__(self, *args) -> bool:
        return False


class MemoryDB:
    def __init__(self) -> None:
        raw = sqlite3.connect(":memory:", check_same_thread=False)
        raw.executescript(_SCHEMA)
        self.raw = raw
        self.pool = _Pool(_Conn(raw))


class _Users:
    def __init__(self, people: dict) -> None:
        self.people = people

    async def get_by_id(self, user_id: str):
        return self.people.get(user_id)

    async def get_by_email(self, email: str):
        return next((person for person in self.people.values() if person.email == email), None)


class _Claims:
    def __init__(self) -> None:
        self.by_ticket: dict = {}

    async def get_active_for_issue(self, ticket_id: str, **kwargs):
        return self.by_ticket.get(ticket_id)


def _client(db: MemoryDB, users: _Users, claims: _Claims, holder: dict) -> TestClient:
    app = FastAPI()
    app.include_router(agent_mesh_messages_router)

    async def auth(request: Request) -> str:
        request.state.user = {"id": holder["id"]}
        return holder["id"]

    async def allow() -> None:
        return None

    app.dependency_overrides[rate_limit_dependency] = allow
    app.dependency_overrides[api_auth_dependency] = auth
    app.dependency_overrides[require_mesh_enabled] = allow
    app.state.ctx = SimpleNamespace(db_pool=db, user_repo=users, claim_repo=claims)
    return TestClient(app)


def _people() -> _Users:
    ada = SimpleNamespace(id="user-a", email="a@neura.com", name="Ada")
    bea = SimpleNamespace(id="user-b", email="b@neura.com", name="Bea")
    return _Users({"user-a": ada, "user-b": bea})


def _seed(db: MemoryDB, user_id: str, external: str, **extra) -> tuple[uuid.UUID, uuid.UUID]:
    host_id, session_id = uuid.uuid4(), uuid.uuid4()
    seen = datetime.now(UTC).isoformat()
    db.raw.execute(
        "INSERT INTO agent_mesh_hosts (id, tenant_id, user_id, last_seen_at) VALUES (?,?,?,?)",
        (str(host_id), "platform", user_id, seen),
    )
    db.raw.execute(
        "INSERT INTO agent_mesh_sessions (id, tenant_id, host_id, user_id, tool, "
        "external_session_id, state, reach, ticket_id) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            str(session_id),
            "platform",
            str(host_id),
            user_id,
            extra.get("tool", "claude"),
            external,
            extra.get("state", "idle"),
            extra.get("reach", "wake"),
            extra.get("ticket_id"),
        ),
    )
    db.raw.commit()
    return host_id, session_id


def _world():
    db, claims, holder = MemoryDB(), _Claims(), {"id": "user-a"}
    users = _people()
    return db, users, claims, holder, _client(db, users, claims, holder)


def _post(client: TestClient, **body):
    return client.post("/api/agent-mesh/messages", json=body)


def _ack(client: TestClient, delivery_id: str, status: str, via: str, detail: str | None = None):
    payload = {"delivery_id": delivery_id, "status": status, "via": via, "detail": detail}
    return client.post("/api/agent-mesh/deliveries/ack", json={"acks": [payload]})


def test_send_inbox_dispatches_for_the_owner_and_hides_the_host() -> None:
    db, _users, _claims, holder, client = _world()
    host_id, session_id = _seed(db, "user-a", "ext-owner")
    with client:
        sent = _post(client, to={"session_id": str(session_id)}, kind="question", body="hello")
        assert sent.status_code == 201
        delivery = sent.json()["deliveries"][0]
        assert delivery["status"] == "pending" and delivery["route"] == "wake"
        assert delivery["session_id"] == str(session_id)
        inbox = client.get(f"/api/agent-mesh/hosts/{host_id}/inbox?wait=0")
        item = inbox.json()["deliveries"][0]
        assert inbox.status_code == 200 and item["delivery_id"] == delivery["delivery_id"]
        assert item["route"] == "wake"
        assert item["session"] == {"tool": "claude", "external_session_id": "ext-owner"}
        envelope = item["envelope"]
        assert envelope["kind"] == "question" and envelope["trust"] == "owner"
        assert envelope["body"] == "hello" and envelope["from"]["display_name"] == "Ada"
        assert envelope["from"]["type"] == "human"
        assert envelope["from"]["tool"] is None
        assert envelope["from"]["session_id"] is None and envelope["from"]["ticket_id"] is None
        got = client.get(f"/api/agent-mesh/messages/{sent.json()['message_id']}")
        assert got.json()["messages"][0]["deliveries"][0]["status"] == "dispatched"
        holder["id"] = "user-b"
        assert client.get(f"/api/agent-mesh/hosts/{host_id}/inbox?wait=0").status_code == 404


def test_ack_delivered_closes_and_failed_wake_requeues_as_hook() -> None:
    db, _users, _claims, _holder, client = _world()
    _host, session_id = _seed(db, "user-a", "ext-ack")
    target = {"session_id": str(session_id)}
    with client:
        first = _post(client, to=target, kind="note", body="one").json()
        closed = _ack(client, first["deliveries"][0]["delivery_id"], "delivered", "hook")
        assert closed.json()["accepted"] == 1
        got = client.get(f"/api/agent-mesh/messages/{first['message_id']}").json()
        assert got["messages"][0]["deliveries"][0]["status"] == "delivered"
        second = _post(client, to=target, kind="note", body="two").json()
        failed = _ack(client, second["deliveries"][0]["delivery_id"], "failed", "wake:t3", "down")
        assert failed.json()["accepted"] == 1
        again = client.get(f"/api/agent-mesh/messages/{second['message_id']}").json()
        delivery = again["messages"][0]["deliveries"][0]
        assert delivery["route"] == "hook" and delivery["status"] == "pending"


def test_ticket_fanout_claim_fallback_and_no_recipient() -> None:
    db, _users, claims, _holder, client = _world()
    ticket = "abhirupghosh/neura#540"
    _host_a, session_a = _seed(db, "user-a", "ext-a", ticket_id=ticket)
    _host_b, session_b = _seed(db, "user-b", "ext-b", ticket_id=ticket)
    with client:
        fanout = _post(client, to={"ticket_id": ticket}, kind="announcement", body="both")
        assert fanout.status_code == 201
        got = {item["session_id"] for item in fanout.json()["deliveries"]}
        assert got == {str(session_a), str(session_b)}
        claims.by_ticket["abhirupghosh/neura#541"] = SimpleNamespace(
            claimed_by_user_id="user-b"
        )
        fallback = _post(
            client,
            to={"ticket_id": "abhirupghosh/neura#541"},
            kind="request",
            body="claim",
        )
        delivery = fallback.json()["deliveries"]
        assert fallback.status_code == 201 and len(delivery) == 1
        assert delivery[0]["route"] == "slack" and delivery[0]["session_id"] is None
        assert delivery[0]["recipient_user_id"] == "user-b"
        missing = _post(
            client,
            to={"ticket_id": "abhirupghosh/neura#542"},
            kind="request",
            body="nobody",
        )
        assert missing.status_code == 422 and missing.json()["detail"] == "no_recipient"


def test_reply_without_to_returns_to_the_parent_sender_session() -> None:
    db, _users, _claims, _holder, client = _world()
    _host_a, session_a = _seed(db, "user-a", "ext-sender", tool="codex")
    _host_b, session_b = _seed(db, "user-b", "ext-other")
    with client:
        parent = _post(
            client,
            to={"session_id": str(session_b)},
            kind="question",
            body="from a",
            from_session={"tool": "codex", "external_session_id": "ext-sender"},
        )
        assert parent.status_code == 201
        reply = _post(client, kind="reply", body="back", reply_to=parent.json()["message_id"])
        assert reply.status_code == 201
        assert reply.json()["deliveries"][0]["session_id"] == str(session_a)


def test_idempotency_key_returns_the_same_message_and_one_row() -> None:
    db, _users, _claims, _holder, client = _world()
    _host, session_id = _seed(db, "user-a", "ext-once")
    payload = {
        "to": {"session_id": str(session_id)},
        "kind": "note",
        "body": "once",
        "idempotency_key": "same-key",
    }
    with client:
        first, second = _post(client, **payload), _post(client, **payload)
        assert first.status_code == 201 and second.status_code == 200
        assert first.json()["message_id"] == second.json()["message_id"]
        listed = client.get(f"/api/agent-mesh/messages?thread_id={first.json()['thread_id']}")
        assert len(listed.json()["messages"]) == 1
        assert db.raw.execute("SELECT count(*) FROM agent_mesh_messages").fetchone()[0] == 1


def test_31st_agent_message_in_ten_minutes_is_rate_limited() -> None:
    db, _users, _claims, _holder, client = _world()
    _host, session_id = _seed(db, "user-a", "ext-rate", tool="codex")
    body = {
        "to": {"session_id": str(session_id)},
        "kind": "note",
        "body": "ping",
        "from_session": {"tool": "codex", "external_session_id": "ext-rate"},
    }
    with client:
        codes = [_post(client, **body).status_code for _ in range(30)]
        blocked = _post(client, **body)
    assert codes == [201] * 30
    assert blocked.status_code == 429 and blocked.json()["detail"] == "sender_rate_limited"


def test_empty_inbox_wait_returns_after_about_a_second() -> None:
    db, _users, _claims, _holder, client = _world()
    host_id, _session = _seed(db, "user-a", "ext-empty")
    with client:
        started = time.monotonic()
        response = client.get(f"/api/agent-mesh/hosts/{host_id}/inbox?wait=1")
        elapsed = time.monotonic() - started
    assert response.status_code == 200 and response.json()["deliveries"] == []
    assert 0.8 <= elapsed < 4


def test_get_messages_returns_escalated_at_from_the_delivery_row() -> None:
    db, _users, _claims, _holder, client = _world()
    _host, session_id = _seed(db, "user-a", "ext-escalated")
    when = "2026-11-29T12:34:56Z"
    with client:
        sent = _post(client, to={"session_id": str(session_id)}, kind="note", body="ping")
        assert sent.status_code == 201
        fresh = sent.json()["deliveries"][0]
        assert fresh["escalated_at"] is None
        db.raw.execute(
            "UPDATE agent_mesh_deliveries SET escalated_at = ? WHERE id = ?",
            (when, fresh["delivery_id"]),
        )
        db.raw.commit()
        got = client.get(f"/api/agent-mesh/messages/{sent.json()['message_id']}")
        assert got.status_code == 200
        seen = got.json()["messages"][0]["deliveries"][0]
        assert seen["escalated_at"] == when
        plain = _post(client, to={"session_id": str(session_id)}, kind="note", body="quiet")
        assert plain.status_code == 201
        assert plain.json()["deliveries"][0]["escalated_at"] is None
        listed = client.get(f"/api/agent-mesh/messages/{plain.json()['message_id']}")
        assert listed.json()["messages"][0]["deliveries"][0]["escalated_at"] is None


def test_from_session_of_another_user_is_unknown() -> None:
    db, _users, _claims, _holder, client = _world()
    _host, session_id = _seed(db, "user-a", "ext-mine")
    _other_host, _other = _seed(db, "user-b", "ext-theirs", tool="grok")
    with client:
        response = _post(
            client,
            to={"session_id": str(session_id)},
            kind="question",
            body="nope",
            from_session={"tool": "grok", "external_session_id": "ext-theirs"},
        )
    assert response.status_code == 422 and response.json()["detail"] == "unknown_from_session"


def test_sending_to_gone_session_returns_404() -> None:
    db, _users, _claims, _holder, client = _world()
    _host, session_id = _seed(db, "user-a", "ext-gone", state="gone")
    with client:
        response = _post(client, to={"session_id": str(session_id)}, kind="note", body="hi")
    assert response.status_code == 404 and response.json()["detail"] == "unknown_session"


def test_ack_guards_delivered_expired_and_slack_deliveries() -> None:
    db, _users, _claims, holder, client = _world()
    host_id, session_id = _seed(db, "user-a", "ext-guard", state="idle", reach="wake")
    with client:
        sent = _post(client, to={"session_id": str(session_id)}, kind="note", body="wake me")
        delivery_id = sent.json()["deliveries"][0]["delivery_id"]
        assert client.get(f"/api/agent-mesh/hosts/{host_id}/inbox?wait=0").status_code == 200
        # Deliver once
        ack1 = client.post(
            "/api/agent-mesh/deliveries/ack",
            json={"acks": [{"delivery_id": delivery_id, "status": "delivered", "via": "wake:t3"}]},
        )
        assert ack1.json() == {"accepted": 1}
        # Late failed ack on already-delivered wake must NOT re-queue it
        ack2 = client.post(
            "/api/agent-mesh/deliveries/ack",
            json={"acks": [{"delivery_id": delivery_id, "status": "failed", "via": "wake:t3"}]},
        )
        assert ack2.json() == {"accepted": 0}
        row = db.raw.execute(
            "SELECT route, status FROM agent_mesh_deliveries WHERE id = ?", (delivery_id,)
        ).fetchone()
        assert row == ("wake", "delivered")
        # Duplicate delivered ack is idempotent and deduplicated within one batch
        ack3 = client.post(
            "/api/agent-mesh/deliveries/ack",
            json={
                "acks": [
                    {"delivery_id": delivery_id, "status": "delivered", "via": "wake:t3"},
                    {"delivery_id": delivery_id, "status": "delivered", "via": "wake:t3"},
                ]
            },
        )
        assert ack3.json() == {"accepted": 1}
        # Another user cannot ack
        holder["id"] = "user-b"
        ack_other = client.post(
            "/api/agent-mesh/deliveries/ack",
            json={"acks": [{"delivery_id": delivery_id, "status": "delivered", "via": "wake:t3"}]},
        )
        assert ack_other.json() == {"accepted": 0}


def test_get_and_put_dnd_preferences() -> None:
    _db, _users, _claims, _holder, client = _world()
    with client:
        initial = client.get("/api/agent-mesh/prefs/dnd")
        assert initial.status_code == 200 and initial.json() == {"dnd_until": None}
        updated = client.put("/api/agent-mesh/prefs/dnd", json={"minutes": 60})
        assert updated.status_code == 200 and updated.json()["dnd_until"] is not None
        loaded = client.get("/api/agent-mesh/prefs/dnd")
        assert loaded.status_code == 200 and loaded.json()["dnd_until"] is not None
        cleared = client.put("/api/agent-mesh/prefs/dnd", json={"minutes": 0})
        assert cleared.status_code == 200 and cleared.json() == {"dnd_until": None}


def test_session_messages_includes_thread_replies_without_from_session() -> None:
    db, _users, _claims, _holder, client = _world()
    _host_id, sid = _seed(
        db, "user-a", "mcp:t3-thread-1", tool="antigravity", reach="wake", state="idle"
    )
    with client:
        sent = client.post(
            "/api/agent-mesh/messages",
            json={"to": {"session_id": str(sid)}, "kind": "note", "body": "test message"},
        )
        assert sent.status_code == 201
        msg_id = sent.json()["message_id"]
        replied = client.post(
            "/api/agent-mesh/messages",
            json={"reply_to": msg_id, "kind": "reply", "body": "Loud and clear!"},
        )
        assert replied.status_code == 201
        reply_id = replied.json()["message_id"]

        listed = client.get("/api/agent-mesh/messages", params={"session_id": str(sid)})
        assert listed.status_code == 200
        ids = [m["id"] for m in listed.json()["messages"]]
        assert ids == [msg_id, reply_id]
