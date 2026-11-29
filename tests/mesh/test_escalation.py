"""Escalation tick: Slack delivery, 5-minute escalation, 7-day expiry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from neura.mesh.escalation import run_escalation_tick
from neura.mesh.slack import mesh_dm_blocks


def _user(user_id: str, email: str, name: str = "Jordan") -> SimpleNamespace:
    return SimpleNamespace(id=user_id, email=email, name=name)


class Users:
    def __init__(self, rows: dict[str, SimpleNamespace]) -> None:
        self.rows = rows

    async def get_by_id(self, user_id: str) -> SimpleNamespace | None:
        return self.rows.get(user_id)


class Slack:
    def __init__(self, known: dict[str, str]) -> None:
        self.known = known
        self.posts: list[dict] = []

    async def lookup_user_by_email(self, email: str) -> str | None:
        return self.known.get(email)

    async def open_dm(self, user_id: str) -> str:
        return f"D{user_id}"

    async def post_blocks(self, channel: str, text: str, blocks: list[dict]) -> dict[str, str]:
        self.posts.append({"channel": channel, "text": text, "blocks": blocks})
        return {"ts": f"1700000000.000{len(self.posts)}"}


class Repo:
    """In-memory stand-in. Time windows are applied by the tick, not here."""

    def __init__(self) -> None:
        self.deliveries: list[dict] = []
        self.messages: dict = {}
        self.sessions: dict = {}
        self.dnd: dict[str, datetime] = {}

    def add(
        self,
        *,
        route: str,
        status: str,
        age: timedelta,
        now: datetime,
        recipient: str,
        sender: str,
        session: dict | None = None,
        escalated_at: datetime | None = None,
    ) -> dict:
        message_id = uuid4()
        delivery_id = uuid4()
        self.messages[message_id] = {
            "id": message_id,
            "kind": "question",
            "body": "Need a look at the migration.",
            "from_user_id": sender,
            "to_type": "user" if session is None else "session",
        }
        if session is not None:
            self.sessions[session["id"]] = session
        row = {
            "id": delivery_id,
            "message_id": message_id,
            "recipient_user_id": recipient,
            "session_id": None if session is None else session["id"],
            "route": route,
            "status": status,
            "created_at": now - age,
            "escalated_at": escalated_at,
            "delivered_at": None,
            "via": None,
            "detail": None,
            "slack_message_ts": None,
        }
        self.deliveries.append(row)
        return row

    def _view(self, delivery: dict) -> dict:
        message = self.messages[delivery["message_id"]]
        session = self.sessions.get(delivery["session_id"])
        return {
            "delivery_id": delivery["id"],
            "message_id": delivery["message_id"],
            "recipient_user_id": delivery["recipient_user_id"],
            "session_id": delivery["session_id"],
            "route": delivery["route"],
            "status": delivery["status"],
            "created_at": delivery["created_at"],
            "escalated_at": delivery["escalated_at"],
            "kind": message["kind"],
            "body": message["body"],
            "from_user_id": message["from_user_id"],
            "to_type": message["to_type"],
            "session_tool": None if session is None else session.get("tool"),
            "session_repo": None if session is None else session.get("repo"),
            "dnd_until": self.dnd.get(delivery["recipient_user_id"]),
        }

    def _find(self, delivery_id: object) -> dict:
        for row in self.deliveries:
            if row["id"] == delivery_id:
                return row
        raise AssertionError(delivery_id)

    async def list_pending_slack_deliveries(self) -> list[dict]:
        return [
            self._view(row)
            for row in self.deliveries
            if row["route"] == "slack" and row["status"] == "pending"
        ]

    async def list_unescalated_deliveries(
        self, older_than: datetime, not_before: datetime
    ) -> list[dict]:
        del older_than, not_before
        return [
            self._view(row)
            for row in self.deliveries
            if row["route"] in ("wake", "hook")
            and row["status"] in ("pending", "dispatched")
            and row["escalated_at"] is None
        ]

    async def mark_slack_delivered(
        self, delivery_id: object, *, delivered_at: datetime, slack_message_ts: str
    ) -> None:
        row = self._find(delivery_id)
        row["status"] = "delivered"
        row["delivered_at"] = delivered_at
        row["via"] = "slack"
        row["slack_message_ts"] = slack_message_ts

    async def mark_slack_failed(self, delivery_id: object, *, detail: str) -> None:
        row = self._find(delivery_id)
        row["status"] = "failed"
        row["detail"] = detail

    async def mark_escalated(self, delivery_id: object, escalated_at: datetime) -> None:
        row = self._find(delivery_id)
        if row["escalated_at"] is None:
            row["escalated_at"] = escalated_at

    async def expire_open_deliveries(self, older_than: datetime) -> int:
        count = 0
        for row in self.deliveries:
            if row["status"] in ("pending", "dispatched") and row["created_at"] < older_than:
                row["status"] = "expired"
                count += 1
        return count


def _session(owner: str) -> dict:
    return {
        "id": uuid4(),
        "user_id": owner,
        "tool": "codex",
        "repo": "neura",
        "state": "idle",
    }


def test_mesh_dm_blocks_truncate_the_body() -> None:
    blocks = mesh_dm_blocks(
        message={"kind": "note", "body": "x" * 3000},
        sender_name="Jordan",
        reason="to you",
        message_id="abc",
    )
    text = blocks[0]["text"]["text"]
    assert text.startswith("*Jordan* sent a *note* to you\n")
    assert text.endswith("x" * 2500)
    assert "x" * 2501 not in text
    button = blocks[1]["elements"][0]
    assert button["action_id"] == "mesh_open_reply_modal"
    assert button["value"] == "abc"
    assert button["text"]["text"] == "Reply"


async def test_pending_slack_delivery_is_delivered() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    recipient, sender = "user-recipient", "user-sender"
    repo = Repo()
    delivery = repo.add(
        route="slack",
        status="pending",
        age=timedelta(seconds=30),
        now=now,
        recipient=recipient,
        sender=sender,
    )
    slack = Slack({"owner@example.com": "U1"})
    users = Users(
        {
            recipient: _user(recipient, "owner@example.com", "Mina"),
            sender: _user(sender, "jordan@example.com", "Jordan"),
        }
    )
    result = await run_escalation_tick(repo, users, slack, now=now)
    assert result["delivered"] == 1
    assert delivery["status"] == "delivered"
    assert delivery["delivered_at"] == now
    assert delivery["via"] == "slack"
    assert delivery["slack_message_ts"] == "1700000000.0001"
    text = slack.posts[0]["blocks"][0]["text"]["text"]
    assert text.startswith("*Jordan* sent a *question* to you\n")
    assert slack.posts[0]["blocks"][1]["elements"][0]["value"] == str(delivery["message_id"])


async def test_unresolvable_slack_user_fails_the_delivery() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    recipient, sender = "user-recipient", "user-sender"
    repo = Repo()
    delivery = repo.add(
        route="slack",
        status="pending",
        age=timedelta(seconds=30),
        now=now,
        recipient=recipient,
        sender=sender,
    )
    slack = Slack({})
    users = Users(
        {
            recipient: _user(recipient, "missing@example.com"),
            sender: _user(sender, "jordan@example.com"),
        }
    )
    result = await run_escalation_tick(repo, users, slack, now=now)
    assert result["failed"] == 1
    assert delivery["status"] == "failed"
    assert delivery["detail"] == "slack_user_not_found"
    assert slack.posts == []


async def test_six_minute_hook_escalates_once() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    owner, sender = "user-owner", "user-sender"
    repo = Repo()
    delivery = repo.add(
        route="hook",
        status="pending",
        age=timedelta(minutes=6),
        now=now,
        recipient=owner,
        sender=sender,
        session=_session(owner),
    )
    slack = Slack({"owner@example.com": "U1"})
    users = Users(
        {
            owner: _user(owner, "owner@example.com", "Mina"),
            sender: _user(sender, "jordan@example.com", "Jordan"),
        }
    )
    first = await run_escalation_tick(repo, users, slack, now=now)
    assert first["escalated"] == 1
    assert delivery["escalated_at"] == now
    assert delivery["status"] == "pending"
    assert len(slack.posts) == 1
    text = slack.posts[0]["blocks"][0]["text"]["text"]
    assert "to your codex session on neura (not delivered yet)" in text
    second = await run_escalation_tick(repo, users, slack, now=now + timedelta(minutes=1))
    assert second["escalated"] == 0
    assert len(slack.posts) == 1


async def test_four_minute_delivery_is_untouched() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    owner, sender = "user-owner", "user-sender"
    repo = Repo()
    delivery = repo.add(
        route="hook",
        status="pending",
        age=timedelta(minutes=4),
        now=now,
        recipient=owner,
        sender=sender,
        session=_session(owner),
    )
    slack = Slack({"owner@example.com": "U1"})
    users = Users(
        {owner: _user(owner, "owner@example.com"), sender: _user(sender, "a@example.com")}
    )
    result = await run_escalation_tick(repo, users, slack, now=now)
    assert result["escalated"] == 0
    assert result["expired"] == 0
    assert delivery["status"] == "pending"
    assert delivery["escalated_at"] is None
    assert slack.posts == []


async def test_do_not_disturb_suppresses_escalation() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    owner, sender = "user-owner", "user-sender"
    repo = Repo()
    repo.dnd[owner] = now + timedelta(hours=1)
    delivery = repo.add(
        route="wake",
        status="dispatched",
        age=timedelta(minutes=6),
        now=now,
        recipient=owner,
        sender=sender,
        session=_session(owner),
    )
    slack = Slack({"owner@example.com": "U1"})
    users = Users(
        {owner: _user(owner, "owner@example.com"), sender: _user(sender, "a@example.com")}
    )
    result = await run_escalation_tick(repo, users, slack, now=now)
    assert result["escalated"] == 0
    assert delivery["escalated_at"] is None
    assert delivery["status"] == "dispatched"
    assert slack.posts == []


async def test_eight_day_delivery_expires() -> None:
    now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    owner, sender = "user-owner", "user-sender"
    repo = Repo()
    delivery = repo.add(
        route="hook",
        status="pending",
        age=timedelta(days=8),
        now=now,
        recipient=owner,
        sender=sender,
        session=_session(owner),
    )
    slack = Slack({"owner@example.com": "U1"})
    users = Users(
        {owner: _user(owner, "owner@example.com"), sender: _user(sender, "a@example.com")}
    )
    result = await run_escalation_tick(repo, users, slack, now=now)
    assert result["expired"] == 1
    assert result["escalated"] == 0
    assert delivery["status"] == "expired"
    assert delivery["escalated_at"] is None
    assert slack.posts == []
