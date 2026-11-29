"""Workbench send and read call the mesh service, not HTTP."""

from __future__ import annotations

from types import SimpleNamespace

from neura.server import mcp_auth
from neura.workbench import workbench_mcp
from tests.mesh.test_messages_api import MemoryDB, _Claims, _people, _seed
from tests.workbench.conftest import get_tool_fn

_CALLER = "11111111-1111-1111-1111-111111111111"


def _scope(db: MemoryDB) -> dict[str, object]:
    return {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": f"user:{_CALLER}",
            "user_id": _CALLER,
            "email": "tester@abhirupghosh.com",
        },
        mcp_auth.SCOPE_KEY_CTX: SimpleNamespace(
            db_pool=db, user_repo=_people(), claim_repo=_Claims()
        ),
    }


async def test_send_then_read_and_missing_recipient() -> None:
    db = MemoryDB()
    _host, session_id = _seed(db, "user-b", "ext-b")
    token = mcp_auth.current_scope_var.set(_scope(db))
    try:
        mcp = workbench_mcp._build_mcp()
        send = get_tool_fn(mcp, "send_agent_message")
        sent = await send(body="hello mesh", to_session_id=str(session_id), kind="question")
        found = await get_tool_fn(mcp, "read_agent_messages")(message_id=sent["message_id"])
        missing = await send(body="nobody", to_ticket_id="abhirupghosh/neura#543")
    finally:
        mcp_auth.current_scope_var.reset(token)
    assert sent["deliveries"][0]["session_id"] == str(session_id)
    message = found["messages"][0]
    assert message["body"] == "hello mesh" and message["kind"] == "question"
    assert missing["error"]["category"] == "client"
    assert missing["error"]["code"] == "mesh:no_recipient"
