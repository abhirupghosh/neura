"""Tests for Linear GraphQL query strings."""

from __future__ import annotations

from neura.linear.queries import (
    ISSUE_CREATE_MUTATION,
    ISSUE_DETAIL_QUERY,
    ISSUE_UPDATE_MUTATION,
    ISSUES_QUERY,
    LABELS_QUERY,
    PROJECT_DETAIL_QUERY,
    PROJECTS_QUERY,
    TEAMS_QUERY,
    USERS_QUERY,
    VIEWER_QUERY,
    WORKFLOW_STATES_QUERY,
    build_issues_query,
)


class TestQueryStrings:
    def test_viewer_query_contains_id(self) -> None:
        assert "viewer" in VIEWER_QUERY
        assert "id" in VIEWER_QUERY

    def test_teams_query_contains_nodes(self) -> None:
        assert "teams" in TEAMS_QUERY
        assert "nodes" in TEAMS_QUERY

    def test_projects_query_has_pagination(self) -> None:
        assert "$first" in PROJECTS_QUERY
        assert "$after" in PROJECTS_QUERY
        assert "pageInfo" in PROJECTS_QUERY

    def test_workflow_states_query_has_team_filter(self) -> None:
        assert "$teamId" in WORKFLOW_STATES_QUERY
        assert "$teamId: ID!" in WORKFLOW_STATES_QUERY

    def test_issues_query_default_has_no_filters(self) -> None:
        # Default query omits team/project filters to avoid `eq: null` matching
        assert "$teamId" not in ISSUES_QUERY
        assert "$projectId" not in ISSUES_QUERY
        assert "state" in ISSUES_QUERY
        assert "assignee" in ISSUES_QUERY

    def test_build_issues_query_with_team(self) -> None:
        q = build_issues_query(team_id=True)
        assert "$teamId: ID!" in q
        assert "$projectId" not in q

    def test_build_issues_query_with_both(self) -> None:
        q = build_issues_query(team_id=True, project_id=True)
        assert "$teamId: ID!" in q
        assert "$projectId: ID!" in q

    def test_build_issues_query_can_omit_description(self) -> None:
        q = build_issues_query(team_id=True, project_id=True, include_description=False)
        assert "$teamId: ID!" in q
        assert "$projectId: ID!" in q
        assert "description" not in q
        assert "identifier" in q
        assert "title" in q

    def test_project_detail_query_uses_string_variable(self) -> None:
        assert "$projectId: String!" in PROJECT_DETAIL_QUERY

    def test_issue_detail_query(self) -> None:
        assert "$issueId" in ISSUE_DETAIL_QUERY
        assert "description" in ISSUE_DETAIL_QUERY

    def test_labels_query(self) -> None:
        assert "$teamId" in LABELS_QUERY
        assert "$teamId: ID!" in LABELS_QUERY
        assert "issueLabels" in LABELS_QUERY

    def test_users_query(self) -> None:
        assert "users" in USERS_QUERY

    def test_issue_create_mutation(self) -> None:
        assert "issueCreate" in ISSUE_CREATE_MUTATION
        assert "$input" in ISSUE_CREATE_MUTATION

    def test_issue_update_mutation(self) -> None:
        assert "issueUpdate" in ISSUE_UPDATE_MUTATION
        assert "$id" in ISSUE_UPDATE_MUTATION
