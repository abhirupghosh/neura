"""Manage the per-PR Hookdeck connection for Railway preview environments.

Project 028 phase 1: when a PR opens, fan GitHub webhook traffic out to
the PR's Railway preview environment by upserting a Hookdeck connection
(`gh-preview-pr-<N>`) from the shared `github` source to the preview's
`/webhook/github` endpoint; delete it when the PR closes. Before wiring
the connection, `OUTBOUND_DRY_RUN=true` is enforced on the preview's
neura-api/neura-worker services (previews inherit prod credentials, so
without it a preview receiving real events would perform real
writebacks).

Runs from GitHub Actions (`.github/workflows/preview-webhooks.yml`) on
the runner's stock python3 — stdlib only, no dependencies.

Usage:
    python3 scripts/hookdeck_preview_connection.py upsert --pr 123
    python3 scripts/hookdeck_preview_connection.py delete --pr 123

Environment:
    HOOKDECK_API_KEY       required (unset = exit 0 with a skip notice, so
                           the workflow stays green before the account exists)
    HOOKDECK_SOURCE_NAME   default "github"
    RAILWAY_API_TOKEN      required for upsert
    RAILWAY_PROJECT_ID     required for upsert
    RAILWAY_SERVICE_NAME   default "neura-api"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HOOKDECK_API = "https://api.hookdeck.com/2025-07-01"
RAILWAY_API = "https://backboard.railway.com/graphql/v2"

# Only the events preview environments exercise — keeps fan-out billing
# bounded (every delivered event is billed per connection).
PREVIEW_GITHUB_EVENTS = [
    "pull_request",
    "push",
    "issue_comment",
    "pull_request_review",
    "pull_request_review_comment",
    "check_suite",
    "workflow_run",
]

# Railway preview environments take a couple of minutes to provision.
ENV_DISCOVERY_ATTEMPTS = 20
ENV_DISCOVERY_DELAY_S = 30

# Safety: previews replicate prod variables (Infisical sync), so without this
# flag a preview receiving real events would perform real writebacks (PR
# comments, Slack posts). Enforced on these services BEFORE the Hookdeck
# connection is created; failure aborts the run rather than wiring an unsafe
# preview.
PREVIEW_ENV_VARS = {"OUTBOUND_DRY_RUN": "true"}
PREVIEW_VAR_SERVICES = ("neura-api", "neura-worker")


def _request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    # Cloudflare in front of api.hookdeck.com rejects urllib's default
    # Python-urllib/3.x agent from CI runners (403, error code 1010).
    req.add_header("User-Agent", "neura-preview-webhooks/1.0")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode() or "{}"
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise SystemExit(f"{method} {url} failed: HTTP {exc.code}: {detail[:500]}") from exc


def _hookdeck(path: str, *, method: str = "GET", payload: dict | None = None) -> dict:
    api_key = os.environ["HOOKDECK_API_KEY"]
    return _request(
        f"{HOOKDECK_API}{path}",
        method=method,
        headers={"Authorization": f"Bearer {api_key}"},
        payload=payload,
    )


def _railway(query: str, variables: dict) -> dict:
    token = os.environ["RAILWAY_API_TOKEN"]
    result = _request(
        RAILWAY_API,
        method="POST",
        headers={"Authorization": f"Bearer {token}"},
        payload={"query": query, "variables": variables},
    )
    if result.get("errors"):
        raise SystemExit(f"Railway GraphQL errors: {json.dumps(result['errors'])[:500]}")
    return result["data"]


def _find_preview_environment(project_id: str, pr_number: int) -> dict | None:
    data = _railway(
        """
        query($projectId: String!) {
          environments(projectId: $projectId) {
            edges { node { id name } }
          }
        }
        """,
        {"projectId": project_id},
    )
    suffix = f"pr-{pr_number}"
    for edge in data["environments"]["edges"]:
        node = edge["node"]
        if node["name"] == suffix or node["name"].endswith(f"-{suffix}"):
            return node
    return None


def _project_service_ids(project_id: str) -> dict[str, str]:
    data = _railway(
        """
        query($projectId: String!) {
          project(id: $projectId) {
            services { edges { node { id name } } }
          }
        }
        """,
        {"projectId": project_id},
    )
    return {
        edge["node"]["name"]: edge["node"]["id"] for edge in data["project"]["services"]["edges"]
    }


def _resolve_preview_domain(project_id: str, environment_id: str, service_id: str) -> str | None:
    data = _railway(
        """
        query($projectId: String!, $environmentId: String!, $serviceId: String!) {
          domains(projectId: $projectId, environmentId: $environmentId, serviceId: $serviceId) {
            serviceDomains { domain }
          }
        }
        """,
        {"projectId": project_id, "environmentId": environment_id, "serviceId": service_id},
    )
    service_domains = data["domains"]["serviceDomains"]
    if service_domains:
        return service_domains[0]["domain"]

    data = _railway(
        """
        mutation($input: ServiceDomainCreateInput!) {
          serviceDomainCreate(input: $input) { domain }
        }
        """,
        {"input": {"environmentId": environment_id, "serviceId": service_id}},
    )
    return data["serviceDomainCreate"]["domain"]


def _discover_preview_url(pr_number: int) -> tuple[str, str, dict[str, str]]:
    """Return (preview url, environment id, service name -> id map)."""
    project_id = os.environ["RAILWAY_PROJECT_ID"]
    service_name = os.environ.get("RAILWAY_SERVICE_NAME", "neura-api")
    service_ids = _project_service_ids(project_id)
    if service_name not in service_ids:
        raise SystemExit(f"Railway service {service_name!r} not found in project")
    for attempt in range(1, ENV_DISCOVERY_ATTEMPTS + 1):
        env = _find_preview_environment(project_id, pr_number)
        if env is not None:
            domain = _resolve_preview_domain(project_id, env["id"], service_ids[service_name])
            if domain:
                print(f"Preview environment {env['name']!r} -> https://{domain}")
                return f"https://{domain}", env["id"], service_ids
        print(
            f"Preview environment for pr-{pr_number} not ready "
            f"(attempt {attempt}/{ENV_DISCOVERY_ATTEMPTS}); retrying in {ENV_DISCOVERY_DELAY_S}s"
        )
        time.sleep(ENV_DISCOVERY_DELAY_S)
    raise SystemExit(f"No Railway preview environment found for pr-{pr_number}")


def _ensure_preview_dry_run(
    project_id: str, environment_id: str, service_ids: dict[str, str]
) -> None:
    """Set the preview-safety variables, redeploying services whose values changed."""
    for service_name in PREVIEW_VAR_SERVICES:
        service_id = service_ids.get(service_name)
        if service_id is None:
            print(f"Service {service_name!r} not found — skipping its dry-run variable")
            continue
        current = _railway(
            """
            query($projectId: String!, $environmentId: String!, $serviceId: String!) {
              variables(projectId: $projectId, environmentId: $environmentId, serviceId: $serviceId)
            }
            """,
            {
                "projectId": project_id,
                "environmentId": environment_id,
                "serviceId": service_id,
            },
        )["variables"]
        changed = False
        for name, value in PREVIEW_ENV_VARS.items():
            if current.get(name) != value:
                _railway(
                    """
                    mutation($input: VariableUpsertInput!) {
                      variableUpsert(input: $input)
                    }
                    """,
                    {
                        "input": {
                            "projectId": project_id,
                            "environmentId": environment_id,
                            "serviceId": service_id,
                            "name": name,
                            "value": value,
                        }
                    },
                )
                changed = True
        if changed:
            _railway(
                """
                mutation($environmentId: String!, $serviceId: String!) {
                  serviceInstanceRedeploy(environmentId: $environmentId, serviceId: $serviceId)
                }
                """,
                {"environmentId": environment_id, "serviceId": service_id},
            )
            print(f"Set {', '.join(PREVIEW_ENV_VARS)} on {service_name} and redeployed")
        else:
            print(f"Dry-run variables already set on {service_name}")


def _connection_name(pr_number: int) -> str:
    return f"gh-preview-pr-{pr_number}"


def _find_source(name: str) -> dict:
    result = _hookdeck(f"/sources?name={urllib.parse.quote(name)}")
    models = result.get("models", [])
    if not models:
        raise SystemExit(
            f"Hookdeck source {name!r} not found — create it once in the dashboard "
            "(source type GITHUB) before enabling preview fan-out"
        )
    return models[0]


def _find_connection(name: str, source_id: str) -> dict | None:
    result = _hookdeck(
        f"/connections?name={urllib.parse.quote(name)}&source_id={urllib.parse.quote(source_id)}"
    )
    models = result.get("models", [])
    return models[0] if models else None


def upsert(pr_number: int) -> None:
    preview_url, environment_id, service_ids = _discover_preview_url(pr_number)
    # Safety gate first: never point events at a preview that could act on
    # the world. A failure here aborts before the connection exists.
    _ensure_preview_dry_run(os.environ["RAILWAY_PROJECT_ID"], environment_id, service_ids)
    destination_url = f"{preview_url}/webhook/github"
    source = _find_source(os.environ.get("HOOKDECK_SOURCE_NAME", "github"))
    name = _connection_name(pr_number)

    existing = _find_connection(name, source["id"])
    if existing is not None:
        _hookdeck(
            f"/destinations/{existing['destination']['id']}",
            method="PUT",
            payload={"config": {"url": destination_url}},
        )
        print(f"Updated {name}: destination -> {destination_url}")
        return

    _hookdeck(
        "/connections",
        method="POST",
        payload={
            "name": name,
            "source_id": source["id"],
            "destination": {
                "name": f"neura-preview-pr-{pr_number}",
                "type": "HTTP",
                "config": {"url": destination_url},
            },
            "rules": [
                {
                    "type": "filter",
                    "headers": {"x-github-event": {"$in": PREVIEW_GITHUB_EVENTS}},
                },
                {"type": "retry", "strategy": "linear", "count": 3, "interval": 30000},
            ],
        },
    )
    print(f"Created {name} -> {destination_url}")


def delete(pr_number: int) -> None:
    source = _find_source(os.environ.get("HOOKDECK_SOURCE_NAME", "github"))
    name = _connection_name(pr_number)
    existing = _find_connection(name, source["id"])
    if existing is None:
        print(f"Connection {name} not found — nothing to delete")
        return
    _hookdeck(f"/connections/{existing['id']}", method="DELETE")
    destination_id = (existing.get("destination") or {}).get("id")
    if destination_id:
        _hookdeck(f"/destinations/{destination_id}", method="DELETE")
    print(f"Deleted {name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["upsert", "delete"])
    parser.add_argument("--pr", type=int, required=True, help="Pull request number")
    args = parser.parse_args()

    if not os.environ.get("HOOKDECK_API_KEY"):
        print("HOOKDECK_API_KEY not set — skipping preview webhook wiring")
        return 0
    if args.action == "upsert" and not (
        os.environ.get("RAILWAY_API_TOKEN") and os.environ.get("RAILWAY_PROJECT_ID")
    ):
        print("RAILWAY_API_TOKEN/RAILWAY_PROJECT_ID not set — skipping preview webhook wiring")
        return 0

    if args.action == "upsert":
        upsert(args.pr)
    else:
        delete(args.pr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
