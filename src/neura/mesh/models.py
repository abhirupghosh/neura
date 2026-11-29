"""Pydantic models for Agent Mesh wire contracts v1.

Field names and enumerations match docs/projects/036-agent-mesh/contracts.md
sections 1, 3 and 4. This module has no routes and no database access.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Tool = Literal["claude", "codex", "grok", "gemini", "antigravity", "t3", "devin"]
Surface = Literal["terminal", "background", "t3", "app_server", "hosted"]
LiveState = Literal["busy", "idle", "waiting", "unknown"]
State = Literal["busy", "idle", "waiting", "unknown", "gone"]
Reach = Literal["wake", "next_turn", "notify_only"]
Kind = Literal["question", "announcement", "request", "handoff", "note", "reply"]
FromType = Literal["agent", "human", "system"]
ToType = Literal["session", "ticket", "user"]
Route = Literal["wake", "hook", "slack"]
InboxRoute = Literal["wake", "hook"]
Status = Literal["pending", "dispatched", "delivered", "failed", "expired"]
Trust = Literal["owner", "peer"]
HostKind = Literal["daemon", "hosted"]
DaemonStatus = Literal["online", "stale"]
AckStatus = Literal["delivered", "failed"]
AckVia = Literal[
    "hook",
    "wake:t3",
    "wake:claude-bg",
    "wake:claude-rewake",
    "wake:codex",
    "wake:tmux",
    "wake:devin",
]

Repo = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", max_length=255)]
TicketId = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[0-9]+$", max_length=255)
]
ExternalSessionId = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]
Body = Annotated[str, Field(min_length=1, max_length=8000)]
Capability = Annotated[str, Field(min_length=1, max_length=64)]


class MeshModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionReport(MeshModel):
    tool: Tool
    external_session_id: ExternalSessionId
    surface: Surface
    state: LiveState
    reach: Reach
    name: str | None = Field(default=None, max_length=255)
    repo: Repo | None = None
    branch: str | None = Field(default=None, max_length=255)
    ticket_id: TicketId | None = None
    started_at: AwareDatetime | None = None
    last_activity_at: AwareDatetime | None = None


class HostReportRequest(MeshModel):
    contract: Literal[1]
    hostname: str = Field(min_length=1, max_length=255)
    os: str | None = Field(default=None, max_length=64)
    daemon_version: str | None = Field(default=None, max_length=64)
    capabilities: list[Capability] = Field(max_length=32)
    sessions: list[SessionReport] = Field(max_length=200)

    @model_validator(mode="after")
    def unique_sessions(self) -> HostReportRequest:
        seen: set[tuple[str, str]] = set()
        for session in self.sessions:
            key = (session.tool, session.external_session_id)
            if key in seen:
                raise ValueError(f"duplicate session {session.tool}/{session.external_session_id}")
            seen.add(key)
        return self


class ReportedSessionId(MeshModel):
    tool: Tool
    external_session_id: ExternalSessionId
    session_id: UUID


class HostReportResponse(MeshModel):
    host_id: UUID
    sessions: list[ReportedSessionId]
    poll_after_seconds: int


class SessionView(MeshModel):
    session_id: UUID
    tool: Tool
    external_session_id: ExternalSessionId
    surface: Surface
    state: State
    reach: Reach
    name: str | None = None
    repo: str | None = None
    branch: str | None = None
    ticket_id: TicketId | None = None
    started_at: AwareDatetime | None = None
    last_activity_at: AwareDatetime | None = None
    pending_messages: int


class HostOwner(MeshModel):
    user_id: str
    email: str
    name: str


class HostView(MeshModel):
    host_id: UUID
    hostname: str
    kind: HostKind
    os: str | None = None
    owner: HostOwner
    daemon_status: DaemonStatus
    last_seen_at: AwareDatetime
    capabilities: list[str]
    sessions: list[SessionView]


class SessionsResponse(MeshModel):
    hosts: list[HostView]


class MessageTo(MeshModel):
    session_id: UUID | None = None
    ticket_id: TicketId | None = None
    user: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def exactly_one_target(self) -> MessageTo:
        present = [self.session_id is not None, self.ticket_id is not None, self.user is not None]
        if sum(present) != 1:
            raise ValueError("exactly one of session_id, ticket_id, user")
        return self


class FromSession(MeshModel):
    tool: Tool
    external_session_id: ExternalSessionId


class SendMessageRequest(MeshModel):
    to: MessageTo | None = None
    kind: Kind
    body: Body
    reply_to: UUID | None = None
    wake: bool = True
    from_session: FromSession | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def to_required_without_reply(self) -> SendMessageRequest:
        if self.to is None and self.reply_to is None:
            raise ValueError("to may be omitted only when reply_to is set")
        return self


class DeliveryView(MeshModel):
    delivery_id: UUID
    recipient_user_id: str
    session_id: UUID | None = None
    route: Route
    status: Status
    escalated_at: AwareDatetime | None = None


class SendMessageResponse(MeshModel):
    message_id: UUID
    thread_id: UUID
    deliveries: list[DeliveryView]


class MessageView(MeshModel):
    id: UUID
    tenant_id: str
    thread_id: UUID
    reply_to: UUID | None = None
    depth: int
    kind: Kind
    body: Body
    from_type: FromType
    from_user_id: str
    from_session_id: UUID | None = None
    to_type: ToType
    to_ref: str
    wake_requested: bool
    idempotency_key: str | None = None
    created_at: AwareDatetime
    deliveries: list[DeliveryView]


class MessagesResponse(MeshModel):
    messages: list[MessageView]


class EnvelopeFrom(MeshModel):
    type: FromType
    user_id: str
    display_name: str
    tool: Tool | None = None
    session_id: UUID | None = None
    ticket_id: TicketId | None = None


class Envelope(MeshModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    delivery_id: UUID
    message_id: UUID
    thread_id: UUID
    kind: Kind
    trust: Trust
    from_: EnvelopeFrom = Field(alias="from")
    body: Body
    sent_at: AwareDatetime


class InboxDelivery(MeshModel):
    delivery_id: UUID
    route: InboxRoute
    session: FromSession
    envelope: Envelope


class InboxResponse(MeshModel):
    deliveries: list[InboxDelivery]


class AckItem(MeshModel):
    delivery_id: UUID
    status: AckStatus
    via: AckVia
    detail: str | None = Field(default=None, max_length=2000)


class AckRequest(MeshModel):
    acks: list[AckItem] = Field(max_length=200)


class AckResponse(MeshModel):
    accepted: int


class DndRequest(MeshModel):
    minutes: int = Field(ge=0, le=1440)


class DndResponse(MeshModel):
    dnd_until: AwareDatetime | None
