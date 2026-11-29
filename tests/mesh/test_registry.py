"""Registry rules on an in-memory pool that applies the repository SQL."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from structlog.testing import capture_logs

from neura.db.repositories.agent_mesh_repo import AgentMeshRepository
from neura.db.repositories.user_repo import UserRepository
from neura.mesh.models import HostReportRequest, SessionReport
from neura.mesh.registry import list_directory

USER_A, USER_B = "user-a", "user-b"
TICKET_A = "abhirupghosh/neura#418"
TICKET_B = "abhirupghosh/neura#419"
REPO_A, REPO_B = "abhirupghosh/neura", "abhirupghosh/platform"
_FIELDS = (*SessionReport.model_fields, "ended_at")


def session(sid: str, **over: Any) -> SessionReport:
    base = {"tool": "claude", "external_session_id": sid, "surface": "terminal"}
    base.update(state="idle", reach="next_turn")
    return SessionReport(**(base | over))


def report(hostname: str, sessions: list[SessionReport]) -> HostReportRequest:
    payload = {"contract": 1, "hostname": hostname, "os": "linux", "sessions": sessions}
    payload.update(daemon_version="0.10.0", capabilities=["hook-inbox"])
    return HostReportRequest(**payload)


def _fresh(now: datetime, **fields: Any) -> dict[str, Any]:
    row = {"id": uuid4(), "first_seen_at": now}
    row.update(fields)
    return row


class MeshStore:
    def __init__(self) -> None:
        self.hosts: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.sessions: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.profiles: dict[str, dict[str, str]] = {}
        self.in_tx = False

    def is_in_transaction(self) -> bool:
        return self.in_tx

    @asynccontextmanager
    async def transaction(self):
        self.in_tx = True
        try:
            yield
        finally:
            self.in_tx = False

    async def fetchval(self, *_args: Any) -> str:
        return "ok"

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        rows = self.apply(query, args)
        return rows[0] if rows else None

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        return self.apply(query, args)

    def apply(self, query: str, args: tuple) -> list[dict[str, Any]]:
        sql, now = " ".join(query.split()), datetime.now(UTC)
        if sql.startswith("INSERT INTO agent_mesh_hosts"):
            return [self._host(args, now)]
        if sql.startswith("INSERT INTO agent_mesh_sessions"):
            return self._sessions_batch(args, now)
        if sql.startswith("UPDATE"):
            return self._gone(args, now)
        if "FROM agent_mesh_deliveries" in sql:
            return []
        if "user_id = $2" in sql:
            return self._one_host(args)
        return self._list(args, now)

    def _host(self, args: tuple, now: datetime) -> dict[str, Any]:
        tenant, user, hostname, os_name, version, caps = args
        key = (tenant, user, hostname)
        if key not in self.hosts:
            self.hosts[key] = _fresh(now, tenant_id=tenant, user_id=user, kind="daemon")
            self.hosts[key]["hostname"] = hostname
        row = self.hosts[key]
        row.update(os=os_name, daemon_version=version, last_seen_at=now)
        row["capabilities"] = list(caps)
        return dict(row)

    def _sessions_batch(self, args: tuple, now: datetime) -> list[dict[str, Any]]:
        tenant, host_id, user = args[:3]
        columns = args[3:]
        out: list[dict[str, Any]] = []
        for values in zip(*columns, strict=True):
            (
                tool,
                ext,
                surface,
                state,
                reach,
                name,
                repo,
                branch,
                ticket,
                started,
                activity,
            ) = values
            key = (host_id, tool, ext)
            if key not in self.sessions:
                self.sessions[key] = _fresh(now, tenant_id=tenant, host_id=host_id, user_id=user)
                self.sessions[key]["tool"] = tool
                self.sessions[key]["external_session_id"] = ext
            row = self.sessions[key]
            row.update(surface=surface, state=state, reach=reach, name=name, repo=repo)
            row.update(branch=branch, ticket_id=ticket, started_at=started)
            row.update(last_activity_at=activity, ended_at=None, last_seen_at=now)
            out.append({"id": row["id"], "tool": tool, "external_session_id": ext})
        return out

    def _gone(self, args: tuple, now: datetime) -> list[dict[str, Any]]:
        host_id, tools, sids = args
        keep, gone = set(zip(tools, sids, strict=True)), []
        for row in self.sessions.values():
            pair = (row["tool"], row["external_session_id"])
            if row["host_id"] == host_id and row["state"] != "gone" and pair not in keep:
                row.update(state="gone", ended_at=now)
                gone.append({"id": row["id"]})
        return gone

    def _one_host(self, args: tuple) -> list[dict[str, Any]]:
        host_id, user_id = args
        found = []
        for host in self.hosts.values():
            if str(host["id"]) == str(host_id) and host["user_id"] == user_id:
                found.append(dict(host))
        return found

    def _list(self, args: tuple, now: datetime) -> list[dict[str, Any]]:
        include, ticket, repo_name, user, tool, state = args
        cutoff = now - timedelta(hours=24)
        hosts = {row["id"]: row for row in self.hosts.values()}
        found = []
        for item in self.sessions.values():
            ended, host = item["ended_at"], hosts[item["host_id"]]
            old = item["state"] == "gone" and (not include or ended is None or ended < cutoff)
            same = ticket is None or item["ticket_id"] == ticket
            same = same and (repo_name is None or item["repo"] == repo_name)
            same = same and (user is None or host["user_id"] == user)
            same = same and (tool is None or item["tool"] == tool)
            same = same and (state is None or item["state"] == state)
            if old or not same:
                continue
            listed = {key: item[key] for key in _FIELDS}
            listed.update(host_id=host["id"], user_id=host["user_id"], kind=host["kind"])
            listed.update(hostname=host["hostname"], os=host["os"], session_id=item["id"])
            listed["host_last_seen_at"] = host["last_seen_at"]
            listed["capabilities"] = list(host["capabilities"])
            found.append(listed)
        found.sort(key=lambda row: (row["hostname"], row["tool"], row["external_session_id"]))
        return found


class _Pool:
    def __init__(self, store: MeshStore) -> None:
        self.store, self.acquires = store, 0

    @asynccontextmanager
    async def acquire(self):
        self.acquires += 1
        yield self.store


class FakeDatabase:
    dialect = "postgres"

    def __init__(self, store: MeshStore | None = None) -> None:
        self.store = store or MeshStore()
        self.pool = _Pool(self.store)

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        if "FROM users" not in query:
            return []
        wanted = set(args[0])
        rows = []
        for uid, row in self.store.profiles.items():
            if uid in wanted:
                rows.append({"id": uid, "name": row["name"], "email": row["email"]})
        return rows


def _repo(store: MeshStore | None = None) -> tuple[AgentMeshRepository, MeshStore]:
    db = FakeDatabase(store)
    return AgentMeshRepository(db), db.store


def _ids(hosts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["external_session_id"]: item for host in hosts for item in host["sessions"]}


async def test_report_upserts_revives_and_splits_users() -> None:
    repo, store = _repo()
    body = report("shared-box", [session("keep"), session("drop", state="busy")])
    with capture_logs() as logs:
        host, first = await repo.report_host(user_id=USER_A, report=body)
        again_host, again = await repo.report_host(user_id=USER_A, report=body)
    assert again_host["id"] == host["id"]
    assert [row["id"] for row in again] == [row["id"] for row in first]
    assert len(store.hosts) == 1 and len(store.sessions) == 2 and repo._db.pool.acquires == 2
    event = next(row for row in logs if row["event"] == "agent_mesh.host_report")
    assert event["host_id"] == str(host["id"])
    assert (event["session_count"], event["gone_count"]) == (2, 0)
    ids = {row["external_session_id"]: row["id"] for row in first}
    await repo.report_host(user_id=USER_A, report=report("shared-box", [session("keep")]))
    assert set(_ids(await repo.list_hosts())) == {"keep"}
    gone = _ids(await repo.list_hosts(include_gone=True))["drop"]
    assert gone["state"] == "gone" and gone["ended_at"] is not None
    await repo.report_host(user_id=USER_A, report=body)
    revived = _ids(await repo.list_hosts())["drop"]
    assert revived["id"] == ids["drop"] and revived["ended_at"] is None
    assert revived["state"] == "busy"
    other, _rows = await repo.report_host(
        user_id=USER_B, report=report("shared-box", [session("keep")])
    )
    assert other["id"] != host["id"]
    assert {row["user_id"] for row in await repo.list_hosts()} == {USER_A, USER_B}
    assert await repo.get_host_for_user(host_id=host["id"], user_id=USER_B) is None


async def test_each_filter_narrows_and_old_gone_sessions_drop() -> None:
    repo, store = _repo()
    left = session("idle-a", ticket_id=TICKET_A, repo=REPO_A)
    right = session("busy-a", tool="codex", ticket_id=TICKET_B, repo=REPO_B, state="busy")
    await repo.report_host(user_id=USER_A, report=report("box-a", [left, right]))
    idle_b = session("idle-b", ticket_id=TICKET_A, repo=REPO_A)
    await repo.report_host(user_id=USER_B, report=report("box-b", [idle_b]))
    await repo.report_host(user_id=USER_B, report=report("box-b", []))
    assert set(_ids(await repo.list_hosts())) == {"idle-a", "busy-a"}
    assert _ids(await repo.list_hosts(include_gone=True))["idle-b"]["state"] == "gone"
    expected = {
        "ticket_id": (TICKET_A, {"idle-a"}),
        "repo": (REPO_B, {"busy-a"}),
        "user_id": (USER_A, {"idle-a", "busy-a"}),
        "tool": ("codex", {"busy-a"}),
        "state": ("busy", {"busy-a"}),
    }
    for key, (value, want) in expected.items():
        assert set(_ids(await repo.list_hosts(**{key: value}))) == want
    gone = next(row for row in store.sessions.values() if row["external_session_id"] == "idle-b")
    gone["ended_at"] = datetime.now(UTC) - timedelta(hours=25)
    assert "idle-b" not in _ids(await repo.list_hosts(include_gone=True))


async def test_stale_host_sessions_read_unknown() -> None:
    now = datetime(2026, 11, 28, 12, tzinfo=UTC)
    repo, store = _repo()
    store.profiles[USER_A] = {"name": "Ada", "email": "a@abhirupghosh.com"}
    await repo.report_host(user_id=USER_A, report=report("box", [session("sess-1")]))
    db = FakeDatabase(store)
    host = next(iter(store.hosts.values()))
    host["last_seen_at"] = now - timedelta(seconds=120)
    fresh = await list_directory(AgentMeshRepository(db), UserRepository(db), now=now)
    assert fresh.hosts[0].daemon_status == "online"
    assert fresh.hosts[0].sessions[0].state == "idle"
    assert fresh.hosts[0].owner.email == "a@abhirupghosh.com"
    assert fresh.hosts[0].sessions[0].pending_messages == 0
    host["last_seen_at"] = now - timedelta(seconds=121)
    stale = await list_directory(AgentMeshRepository(db), UserRepository(db), now=now)
    assert stale.hosts[0].daemon_status == "stale"
    assert stale.hosts[0].sessions[0].state == "unknown"
    # Filtering by state happens after stale override:
    idle_filtered = await list_directory(
        AgentMeshRepository(db), UserRepository(db), state="idle", now=now
    )
    assert idle_filtered.hosts == []
    unknown_filtered = await list_directory(
        AgentMeshRepository(db), UserRepository(db), state="unknown", now=now
    )
    assert len(unknown_filtered.hosts) == 1
    assert unknown_filtered.hosts[0].sessions[0].state == "unknown"
