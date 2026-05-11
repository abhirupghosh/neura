"""Tests for Linear GraphQL client."""

from __future__ import annotations

import httpx
import pytest
import respx

from neura.linear.client import LinearGraphQLClient
from neura.linear.errors import LinearAPIError, LinearAuthError, LinearRateLimitError


@pytest.fixture
def client() -> LinearGraphQLClient:
    return LinearGraphQLClient("test-token", base_url="https://mock.linear.app/graphql")


class TestQuery:
    @respx.mock
    async def test_uses_bearer_authorization_header_by_default(
        self, client: LinearGraphQLClient
    ) -> None:
        route = respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"viewer": {"id": "u1", "name": "Test"}}},
            )
        )

        await client.query("query { viewer { id name } }")

        assert route.calls.last.request.headers["Authorization"] == "Bearer test-token"

    @respx.mock
    async def test_uses_raw_linear_api_key_authorization_header(self) -> None:
        client = LinearGraphQLClient(
            "test-token",
            base_url="https://mock.linear.app/graphql",
            authorization_scheme="raw",
        )
        route = respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"viewer": {"id": "u1", "name": "Test"}}},
            )
        )

        await client.query("query { viewer { id name } }")

        assert route.calls.last.request.headers["Authorization"] == "test-token"
        await client.close()

    @respx.mock
    async def test_successful_query(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"viewer": {"id": "u1", "name": "Test"}}},
            )
        )
        result = await client.query("query { viewer { id name } }")
        assert result == {"viewer": {"id": "u1", "name": "Test"}}

    @respx.mock
    async def test_graphql_error(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"errors": [{"message": "Bad query"}]},
            )
        )
        with pytest.raises(LinearAPIError, match="GraphQL error: Bad query"):
            await client.query("query { bad }")

    @respx.mock
    async def test_auth_error(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(401, text="Unauthorized")
        )
        with pytest.raises(LinearAuthError):
            await client.query("query { viewer { id } }")

    @respx.mock
    async def test_rate_limit(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                429,
                text="Rate limited",
                headers={"Retry-After": "1"},
            )
        )
        with pytest.raises(LinearRateLimitError):
            await client.query("query { viewer { id } }")

    @respx.mock
    async def test_http_error(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(500, text="Internal Server Error")
        )
        with pytest.raises(LinearAPIError, match="Linear API error"):
            await client.query("query { viewer { id } }")


class TestMutate:
    @respx.mock
    async def test_successful_mutation(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "issueCreate": {
                            "success": True,
                            "issue": {"id": "i1", "identifier": "ENG-1"},
                        }
                    }
                },
            )
        )
        result = await client.mutate(
            "mutation { issueCreate(input: {}) { success } }",
            {"input": {"title": "Test"}},
        )
        assert result["issueCreate"]["success"] is True


class TestPaginate:
    @respx.mock
    async def test_single_page(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "issues": {
                            "nodes": [{"id": "i1"}, {"id": "i2"}],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        }
                    }
                },
            )
        )
        pages = []
        async for page in client.paginate("query { issues { nodes { id } } }"):
            pages.append(page)
        assert len(pages) == 1
        assert len(pages[0]) == 2

    @respx.mock
    async def test_multi_page(self, client: LinearGraphQLClient) -> None:
        route = respx.post("https://mock.linear.app/graphql")
        route.side_effect = [
            httpx.Response(
                200,
                json={
                    "data": {
                        "issues": {
                            "nodes": [{"id": "i1"}],
                            "pageInfo": {"hasNextPage": True, "endCursor": "cursor1"},
                        }
                    }
                },
            ),
            httpx.Response(
                200,
                json={
                    "data": {
                        "issues": {
                            "nodes": [{"id": "i2"}],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        }
                    }
                },
            ),
        ]
        all_nodes = []
        async for page in client.paginate("query { issues { nodes { id } } }"):
            all_nodes.extend(page)
        assert len(all_nodes) == 2


class TestConvenienceMethods:
    @respx.mock
    async def test_get_viewer(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"viewer": {"id": "u1", "name": "Test"}}},
            )
        )
        viewer = await client.get_viewer()
        assert viewer["id"] == "u1"

    @respx.mock
    async def test_get_teams(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"teams": {"nodes": [{"id": "t1", "name": "Eng", "key": "ENG"}]}}},
            )
        )
        teams = await client.get_teams()
        assert len(teams) == 1
        assert teams[0]["name"] == "Eng"

    @respx.mock
    async def test_get_projects(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "projects": {
                            "nodes": [{"id": "p1", "name": "Alpha"}],
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                        }
                    }
                },
            )
        )
        projects = await client.get_projects()
        assert len(projects) == 1
        assert projects[0]["name"] == "Alpha"

    @respx.mock
    async def test_get_project(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"project": {"id": "p1", "name": "Alpha"}}},
            )
        )
        project = await client.get_project("p1")
        assert project["name"] == "Alpha"

    @respx.mock
    async def test_get_workflow_states(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "workflowStates": {
                            "nodes": [{"id": "s1", "name": "Todo", "type": "unstarted"}]
                        }
                    }
                },
            )
        )
        states = await client.get_workflow_states("t1")
        assert len(states) == 1

    @respx.mock
    async def test_get_users(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {"users": {"nodes": [{"id": "u1", "name": "Alice", "active": True}]}}
                },
            )
        )
        users = await client.get_users()
        assert len(users) == 1
        assert users[0]["name"] == "Alice"

    @respx.mock
    async def test_get_labels(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "issueLabels": {"nodes": [{"id": "l1", "name": "Bug", "color": "#f00"}]}
                    }
                },
            )
        )
        labels = await client.get_labels("t1")
        assert len(labels) == 1
        assert labels[0]["name"] == "Bug"

    @respx.mock
    async def test_get_issue(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"issue": {"id": "i1", "identifier": "ENG-42", "title": "Fix bug"}}},
            )
        )
        issue = await client.get_issue("i1")
        assert issue["identifier"] == "ENG-42"

    @respx.mock
    async def test_create_issue(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "issueCreate": {
                            "success": True,
                            "issue": {"id": "i1", "identifier": "ENG-1"},
                        }
                    }
                },
            )
        )
        result = await client.create_issue({"title": "New", "teamId": "t1"})
        assert result["success"] is True

    @respx.mock
    async def test_create_project(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "projectCreate": {
                            "success": True,
                            "project": {"id": "p1", "name": "Alpha"},
                        }
                    }
                },
            )
        )
        result = await client.create_project({"name": "Alpha", "teamIds": ["t1"]})
        assert result["success"] is True

    @respx.mock
    async def test_create_project_retries_with_team_id(self, client: LinearGraphQLClient) -> None:
        route = respx.post("https://mock.linear.app/graphql")
        route.side_effect = [
            httpx.Response(
                200,
                json={"errors": [{"message": "Field teamIds is not defined"}]},
            ),
            httpx.Response(
                200,
                json={
                    "data": {
                        "projectCreate": {
                            "success": True,
                            "project": {"id": "p1", "name": "Alpha"},
                        }
                    }
                },
            ),
        ]
        result = await client.create_project({"name": "Alpha", "teamIds": ["t1"]})
        assert result["success"] is True

    @respx.mock
    async def test_update_issue(self, client: LinearGraphQLClient) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "issueUpdate": {
                            "success": True,
                            "issue": {"id": "i1"},
                        }
                    }
                },
            )
        )
        result = await client.update_issue("i1", {"title": "Updated"})
        assert result["success"] is True

    @respx.mock
    async def test_create_comment(self, client: LinearGraphQLClient) -> None:
        route = respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "commentCreate": {
                            "success": True,
                            "comment": {
                                "id": "comment-1",
                                "body": "PR #42 opens against this ticket.",
                                "issue": {"id": "issue-1", "identifier": "ENG-42"},
                            },
                        }
                    }
                },
            )
        )
        result = await client.create_comment("issue-1", "PR #42 opens against this ticket.")
        request_payload = route.calls[0].request.content

        assert result["success"] is True
        assert b"commentCreate" in request_payload
        assert b'"issueId":"issue-1"' in request_payload
        assert b"PR #42 opens against this ticket." in request_payload


class TestContextManager:
    @respx.mock
    async def test_async_context_manager(self) -> None:
        respx.post("https://mock.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={"data": {"viewer": {"id": "u1"}}},
            )
        )
        async with LinearGraphQLClient(
            "test", base_url="https://mock.linear.app/graphql"
        ) as client:
            result = await client.get_viewer()
            assert result["id"] == "u1"
