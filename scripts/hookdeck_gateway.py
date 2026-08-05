"""Provision and operate the Hookdeck event-gateway topology.

Project 028 phase 2: a declarative provider registry (``PROVIDERS``) drives
everything Hookdeck-side — the standing topology (one source per provider,
one prod connection each) and the per-PR preview fan-out. Adding a webhook
provider is a registry entry, not new plumbing.

Actions:
    provision                 upsert sources + prod connections for every
                              registry provider; prints each source URL
                              (the URL webhook providers must POST to)
    provision --set-verification
                              additionally (re)apply source-auth configs for
                              providers whose verification secret env is set
    preview-upsert --pr N     fan events out to the PR's Railway preview for
                              every provider with preview_fanout=True
    preview-delete --pr N     tear down the PR's preview connections
    fish-token --provider P   scan the source's recent requests for a
                              provider handshake token (Notion posts its
                              one-time verification_token to the source URL;
                              this digs it out of Hookdeck's request log)

Runs from GitHub Actions (`.github/workflows/preview-webhooks.yml`) on the
runner's stock python3 — stdlib only, no dependencies.

Environment:
    HOOKDECK_API_KEY       required (unset = exit 0 with a skip notice, so
                           the workflow stays green before the account exists)
    HOOKDECK_SOURCE_NAME   overrides the github source name (default "github")
    NEURA_PROD_URL         default "https://api.neura.abhirupghosh.com"
    RAILWAY_API_TOKEN      required for preview-upsert
    RAILWAY_PROJECT_ID     required for preview-upsert
    RAILWAY_SERVICE_NAME   default "neura-api"
    NOTION_WEBHOOK_SECRET  Notion's verification_token; when set, provision
                           --set-verification enables edge HMAC auth on the
                           notion source (Hookdeck accepts Notion's
                           "sha256=<hex>" signature format — verified
                           empirically 2026-08-04)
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
from dataclasses import dataclass, field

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
# comments, Slack posts). Enforced on these services BEFORE any preview
# connection is created; failure aborts the run rather than wiring an unsafe
# preview.
PREVIEW_ENV_VARS = {"OUTBOUND_DRY_RUN": "true"}
PREVIEW_VAR_SERVICES = ("neura-api", "neura-worker")

PROD_RETRY_RULE = {"type": "retry", "strategy": "exponential", "count": 5, "interval": 30000}
PREVIEW_RETRY_RULE = {"type": "retry", "strategy": "linear", "count": 3, "interval": 30000}


@dataclass(frozen=True)
class Provider:
    """One webhook provider routed through the gateway.

    ``verification_env`` names the env var holding the provider's signing
    secret; ``auth_config`` builds the Hookdeck source-auth payload from it.
    Sources are always created WITHOUT auth (handshake requests arrive
    unsigned) — auth is applied afterwards via ``provision
    --set-verification`` once the secret exists.
    """

    key: str
    source_type: str
    webhook_path: str
    preview_prefix: str
    preview_fanout: bool
    source_name_env: str | None = None
    preview_filter: dict | None = None
    verification_env: str | None = None
    auth_type: str | None = None
    auth_extra: dict = field(default_factory=dict)

    @property
    def source_name(self) -> str:
        if self.source_name_env:
            return os.environ.get(self.source_name_env) or self.key
        return self.key

    @property
    def prod_connection_name(self) -> str:
        return f"{self.key}-prod"

    def preview_connection_name(self, pr_number: int) -> str:
        return f"{self.preview_prefix}-preview-pr-{pr_number}"

    def auth_config(self) -> dict | None:
        """Source-auth payload for this provider, or None if no secret set."""
        if not (self.verification_env and self.auth_type):
            return None
        secret = os.environ.get(self.verification_env, "")
        if not secret:
            return None
        return {
            "auth_type": self.auth_type,
            "auth": {**self.auth_extra, "webhook_secret_key": secret},
        }


PROVIDERS: tuple[Provider, ...] = (
    # github: source pre-dates the registry; the provider signature
    # (x-hub-signature-256) passes through and is verified in-app, so no
    # edge auth is configured here.
    Provider(
        key="github",
        source_type="GITHUB",
        webhook_path="/webhook/github",
        preview_prefix="gh",
        preview_fanout=True,
        source_name_env="HOOKDECK_SOURCE_NAME",
        preview_filter={"headers": {"x-github-event": {"$in": PREVIEW_GITHUB_EVENTS}}},
    ),
    # notion: no native Hookdeck source type exists — generic WEBHOOK source
    # with HMAC edge auth keyed by the subscription's verification_token
    # (X-Notion-Signature: sha256=<hex over raw body>). The app never checks
    # Notion's signature; the Hookdeck trust root covers /webhook/notion.
    # Linear is deliberately absent: frozen out in favor of GitHub Issues.
    Provider(
        key="notion",
        source_type="WEBHOOK",
        webhook_path="/webhook/notion",
        preview_prefix="notion",
        preview_fanout=False,
        verification_env="NOTION_WEBHOOK_SECRET",
        auth_type="HMAC",
        auth_extra={
            "algorithm": "sha256",
            "encoding": "hex",
            "header_key": "X-Notion-Signature",
        },
    ),
)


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


def _find_source(name: str) -> dict | None:
    result = _hookdeck(f"/sources?name={urllib.parse.quote(name)}")
    models = result.get("models", [])
    return models[0] if models else None


def _require_source(provider: Provider) -> dict:
    source = _find_source(provider.source_name)
    if source is None:
        raise SystemExit(
            f"Hookdeck source {provider.source_name!r} not found — run "
            "`python3 scripts/hookdeck_gateway.py provision` first"
        )
    return source


def _find_connection(name: str, source_id: str) -> dict | None:
    result = _hookdeck(
        f"/connections?name={urllib.parse.quote(name)}&source_id={urllib.parse.quote(source_id)}"
    )
    models = result.get("models", [])
    return models[0] if models else None


def provision(set_verification: bool = False) -> None:
    """Upsert the standing topology: one source + one prod connection per provider."""
    prod_url = os.environ.get("NEURA_PROD_URL", "https://api.neura.abhirupghosh.com")
    for provider in PROVIDERS:
        source = _find_source(provider.source_name)
        if source is None:
            # Created WITHOUT auth: provider handshakes (e.g. Notion's
            # verification_token POST) arrive unsigned and must get through.
            source = _hookdeck(
                "/sources",
                method="POST",
                payload={"name": provider.source_name, "type": provider.source_type},
            )
            print(f"Created source {provider.source_name} ({provider.source_type})")
        else:
            print(f"Source {provider.source_name} exists")
        print(f"  URL: {source.get('url', '?')}")

        if set_verification:
            auth = provider.auth_config()
            if auth is not None:
                config = dict(source.get("config") or {})
                config.update(auth)
                _hookdeck(
                    f"/sources/{source['id']}",
                    method="PUT",
                    payload={
                        "name": provider.source_name,
                        "type": provider.source_type,
                        "config": config,
                    },
                )
                print(f"  Applied {auth['auth_type']} edge auth to {provider.source_name}")
            elif provider.verification_env:
                print(f"  {provider.verification_env} not set — edge auth unchanged")

        conn_name = provider.prod_connection_name
        if _find_connection(conn_name, source["id"]) is not None:
            print(f"  Connection {conn_name} exists")
            continue
        destination_url = f"{prod_url}{provider.webhook_path}"
        _hookdeck(
            "/connections",
            method="POST",
            payload={
                "name": conn_name,
                "source_id": source["id"],
                "destination": {
                    "name": f"neura-prod-{provider.key}",
                    "type": "HTTP",
                    "config": {"url": destination_url},
                },
                "rules": [PROD_RETRY_RULE],
            },
        )
        print(f"  Created {conn_name} -> {destination_url}")


def preview_upsert(pr_number: int) -> None:
    fanout = [p for p in PROVIDERS if p.preview_fanout]
    if not fanout:
        print("No providers with preview fan-out enabled")
        return
    preview_url, environment_id, service_ids = _discover_preview_url(pr_number)
    # Safety gate first: never point events at a preview that could act on
    # the world. A failure here aborts before any connection exists.
    _ensure_preview_dry_run(os.environ["RAILWAY_PROJECT_ID"], environment_id, service_ids)

    for provider in fanout:
        source = _require_source(provider)
        destination_url = f"{preview_url}{provider.webhook_path}"
        name = provider.preview_connection_name(pr_number)

        existing = _find_connection(name, source["id"])
        if existing is not None:
            _hookdeck(
                f"/destinations/{existing['destination']['id']}",
                method="PUT",
                payload={"config": {"url": destination_url}},
            )
            print(f"Updated {name}: destination -> {destination_url}")
            continue

        rules: list[dict] = []
        if provider.preview_filter is not None:
            rules.append({"type": "filter", **provider.preview_filter})
        rules.append(PREVIEW_RETRY_RULE)
        _hookdeck(
            "/connections",
            method="POST",
            payload={
                "name": name,
                "source_id": source["id"],
                "destination": {
                    "name": name,
                    "type": "HTTP",
                    "config": {"url": destination_url},
                },
                "rules": rules,
            },
        )
        print(f"Created {name} -> {destination_url}")


def preview_delete(pr_number: int) -> None:
    # Sweep every provider, not just current fan-out ones, so flipping a
    # provider's preview_fanout off doesn't strand its open-PR connections.
    for provider in PROVIDERS:
        source = _find_source(provider.source_name)
        if source is None:
            continue
        name = provider.preview_connection_name(pr_number)
        existing = _find_connection(name, source["id"])
        if existing is None:
            print(f"Connection {name} not found — nothing to delete")
            continue
        _hookdeck(f"/connections/{existing['id']}", method="DELETE")
        destination_id = (existing.get("destination") or {}).get("id")
        if destination_id:
            _hookdeck(f"/destinations/{destination_id}", method="DELETE")
        print(f"Deleted {name}")


def fish_token(provider_key: str, limit: int = 25) -> None:
    """Scan a source's recent requests for a handshake verification token."""
    provider = next((p for p in PROVIDERS if p.key == provider_key), None)
    if provider is None:
        raise SystemExit(f"Unknown provider {provider_key!r}")
    source = _require_source(provider)
    result = _hookdeck(f"/requests?source_id={source['id']}&limit={limit}")
    hits = 0
    for model in result.get("models", []):
        request_id = model.get("id", "?")
        detail = _hookdeck(f"/requests/{request_id}")
        if "verification_token" not in json.dumps(detail):
            continue
        data = detail.get("data") or {}
        body = data.get("body") if isinstance(data, dict) else None
        token = None
        if isinstance(body, dict):
            token = body.get("verification_token")
        elif isinstance(body, str):
            try:
                token = json.loads(body).get("verification_token")
            except (json.JSONDecodeError, AttributeError):
                token = None
        print(f"Request {request_id}: verification_token = {token or '(inspect manually)'}")
        hits += 1
    if not hits:
        print(
            f"No verification_token in the last {limit} requests on "
            f"{provider.source_name!r}. Trigger 'Resend token' in the provider UI, "
            "or inspect the Requests log in the Hookdeck dashboard."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["provision", "preview-upsert", "preview-delete", "fish-token"],
    )
    parser.add_argument("--pr", type=int, help="Pull request number (preview-* actions)")
    parser.add_argument("--provider", help="Provider key (fish-token)")
    parser.add_argument(
        "--set-verification",
        action="store_true",
        help="Apply source edge-auth configs for providers whose secret env is set",
    )
    args = parser.parse_args()

    if not os.environ.get("HOOKDECK_API_KEY"):
        print("HOOKDECK_API_KEY not set — skipping Hookdeck gateway action")
        return 0

    if args.action in ("preview-upsert", "preview-delete") and args.pr is None:
        parser.error(f"{args.action} requires --pr")
    if args.action == "preview-upsert" and not (
        os.environ.get("RAILWAY_API_TOKEN") and os.environ.get("RAILWAY_PROJECT_ID")
    ):
        print("RAILWAY_API_TOKEN/RAILWAY_PROJECT_ID not set — skipping preview webhook wiring")
        return 0
    if args.action == "fish-token" and not args.provider:
        parser.error("fish-token requires --provider")

    if args.action == "provision":
        provision(set_verification=args.set_verification)
    elif args.action == "preview-upsert":
        preview_upsert(args.pr)
    elif args.action == "preview-delete":
        preview_delete(args.pr)
    else:
        fish_token(args.provider)
    return 0


if __name__ == "__main__":
    sys.exit(main())
