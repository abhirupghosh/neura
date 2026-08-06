"""Legacy Linear webhook tests removed in Phase D.

``POST /webhook/linear`` and the Linear product surface are gone; GitHub
Issues is the tracker. Project-scoped task CRUD lives in
``tests/test_api_projects_tasks.py``.
"""

from __future__ import annotations


def test_linear_webhook_route_removed() -> None:
    from fastapi.testclient import TestClient

    from neura.main import app

    client = TestClient(app)
    resp = client.post(
        "/webhook/linear",
        json={"action": "create", "type": "Issue", "data": {}},
    )
    assert resp.status_code == 404
