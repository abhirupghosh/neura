"""Tests for Linear Pydantic models."""

from __future__ import annotations

from neura.linear.models import (
    LinearIssue,
    LinearLabel,
    LinearProject,
    LinearTeam,
    LinearUser,
    LinearWorkflowState,
)


class TestLinearUser:
    def test_from_dict(self) -> None:
        user = LinearUser(id="u1", name="Test", email="test@example.com")
        assert user.id == "u1"
        assert user.name == "Test"

    def test_with_alias(self) -> None:
        user = LinearUser.model_validate(
            {"id": "u1", "displayName": "Display", "avatarUrl": "http://img"},
        )
        assert user.display_name == "Display"
        assert user.avatar_url == "http://img"


class TestLinearWorkflowState:
    def test_from_dict(self) -> None:
        state = LinearWorkflowState(id="s1", name="In Progress", type="started")
        assert state.type == "started"

    def test_with_alias(self) -> None:
        state = LinearWorkflowState.model_validate(
            {"id": "s1", "name": "Todo", "teamId": "t1"}
        )
        assert state.team_id == "t1"


class TestLinearTeam:
    def test_basic(self) -> None:
        team = LinearTeam(id="t1", name="Engineering", key="ENG")
        assert team.key == "ENG"


class TestLinearProject:
    def test_basic(self) -> None:
        project = LinearProject(id="p1", name="My Project")
        assert project.name == "My Project"


class TestLinearLabel:
    def test_basic(self) -> None:
        label = LinearLabel(id="l1", name="Bug", color="#ff0000")
        assert label.color == "#ff0000"


class TestLinearIssue:
    def test_basic(self) -> None:
        issue = LinearIssue(id="i1", identifier="ENG-42", title="Fix bug")
        assert issue.identifier == "ENG-42"

    def test_with_nested(self) -> None:
        issue = LinearIssue(
            id="i1",
            title="Test",
            state=LinearWorkflowState(id="s1", name="Todo"),
            assignee=LinearUser(id="u1", name="Alice"),
            labels=[LinearLabel(id="l1", name="Feature")],
        )
        assert issue.state is not None
        assert issue.state.name == "Todo"
        assert issue.assignee is not None
        assert issue.assignee.name == "Alice"
        assert len(issue.labels) == 1

    def test_with_alias(self) -> None:
        issue = LinearIssue.model_validate(
            {"id": "i1", "sortOrder": 1.5, "createdAt": "2026-01-01T00:00:00Z"}
        )
        assert issue.sort_order == 1.5
        assert issue.created_at is not None
