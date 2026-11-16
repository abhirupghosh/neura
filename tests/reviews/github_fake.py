"""A fake GitHub that enforces installation-token permissions, as the real one does.

The 2026-11-15 production miss: the worker read ``GET /repos/{repo}/pulls/{n}`` with a
``contents: read`` token, which GitHub answers with 403 ("Resource not accessible by
integration"). Unit tests faked the token and the fetch together, so they could not see
it. This fake mints tokens through the real ``/app/installations/{id}/access_tokens``
request shape and checks each token's granted permissions on every call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import respx

API = "https://api.github.com"


@dataclass
class FakeGitHub:
    """``prs`` maps ``(repo, number)`` to the pull request JSON GitHub would return."""

    prs: dict[tuple[str, int], dict[str, Any]] = field(default_factory=dict)
    app_permissions: frozenset[str] = frozenset({"contents", "metadata", "pull_requests"})
    """What the App installation itself is granted; asking for more fails the mint (422)."""
    tokens: dict[str, dict[str, str]] = field(default_factory=dict)
    pull_reads: list[tuple[str, int]] = field(default_factory=list)
    """Every pulls request, with the token's permission set, for assertions."""
    pull_statuses: list[int] = field(default_factory=list)

    def install(self, router: respx.MockRouter, monkeypatch: Any) -> None:
        from neura.github import app_auth

        async def creds() -> tuple[str, str]:
            return "1", "unused-key"

        monkeypatch.setattr(app_auth, "load_app_credentials", creds)
        monkeypatch.setattr(app_auth, "mint_app_jwt", lambda **kw: "app-jwt")
        router.post(url__regex=rf"{API}/app/installations/\d+/access_tokens").mock(
            side_effect=self._mint
        )
        router.get(url__regex=rf"{API}/repos/[^/]+/[^/]+/pulls/\d+$").mock(side_effect=self._pull)

    def _mint(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != "Bearer app-jwt":
            return httpx.Response(401, json={"message": "Bad credentials"})
        body = json.loads(request.content or b"{}")
        wanted = dict(body.get("permissions") or {})
        if not set(wanted) <= self.app_permissions:
            return httpx.Response(422, json={"message": "permissions not granted to the app"})
        token = f"ghs_fake_{len(self.tokens) + 1}"
        self.tokens[token] = wanted
        return httpx.Response(201, json={"token": token, "permissions": wanted})

    def _pull(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.strip("/").split("/")  # repos/<owner>/<name>/pulls/<n>
        repo, number = f"{parts[1]}/{parts[2]}".lower(), int(parts[4])
        token = (request.headers.get("Authorization") or "").removeprefix("Bearer ")
        granted = self.tokens.get(token)
        self.pull_reads.append((repo, number))
        if granted is None:
            status, body = 401, {"message": "Bad credentials"}
        elif granted.get("pull_requests") not in ("read", "write"):
            status, body = 403, {"message": "Resource not accessible by integration"}
        elif (repo, number) not in self.prs:
            status, body = 404, {"message": "Not Found"}
        else:
            status, body = 200, self.prs[(repo, number)]
        self.pull_statuses.append(status)
        return httpx.Response(status, json=body)
