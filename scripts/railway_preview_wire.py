"""Point Railway PR preview services at each other, not at production.

Preview environments clone production variables, so hardcoded
``https://api.neura.abhirupghosh.com`` / ``https://neura.abhirupghosh.com`` leak
into every PR. This script upserts Railway reference variables that
resolve inside the *current* environment:

    BACKEND_URL=https://${{neura-api.RAILWAY_PUBLIC_DOMAIN}}
    FRONTEND_URL=https://${{neura-frontend.RAILWAY_PUBLIC_DOMAIN}}
    APP_PUBLIC_BASE_URL=https://${{neura-frontend.RAILWAY_PUBLIC_DOMAIN}}

``AUTH_SERVER_URL`` is left alone — previews share production Better Auth
on purpose (see ``docs/runbooks/railway-preview-envs.md``).

Actions:
    --pr N            wire one preview env (``neura-pr-N``)
    --all-previews    wire every ``*-pr-*`` environment
    --production      store the same references on production (new PRs inherit)

Environment:
    RAILWAY_API_TOKEN     required (account token; same as preview-webhooks)
    RAILWAY_PROJECT_ID    required
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

RAILWAY_API = "https://backboard.railway.com/graphql/v2"
ENV_DISCOVERY_ATTEMPTS = 20
ENV_DISCOVERY_DELAY_S = 30
RAILWAY_NOT_READY_MESSAGES = ("ServiceInstance not found",)

# Templates, not resolved URLs. Railway expands them per environment.
BACKEND_URL_REF = "https://${{neura-api.RAILWAY_PUBLIC_DOMAIN}}"
FRONTEND_URL_REF = "https://${{neura-frontend.RAILWAY_PUBLIC_DOMAIN}}"

# service_name -> {var: template}
WIRE_VARS: dict[str, dict[str, str]] = {
    "neura-frontend": {
        "BACKEND_URL": BACKEND_URL_REF,
        "FRONTEND_URL": FRONTEND_URL_REF,
    },
    "neura-api": {
        "FRONTEND_URL": FRONTEND_URL_REF,
        "APP_PUBLIC_BASE_URL": FRONTEND_URL_REF,
    },
    "neura-worker": {
        "BACKEND_URL": BACKEND_URL_REF,
        "FRONTEND_URL": FRONTEND_URL_REF,
    },
}


class RailwayNotReadyError(RuntimeError):
    pass


def _railway(query: str, variables: dict) -> dict:
    token = os.environ["RAILWAY_API_TOKEN"]
    req = urllib.request.Request(
        RAILWAY_API,
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "neura-preview-wire/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Railway HTTP {exc.code}: {exc.read()[:400]!r}") from exc
    errors = result.get("errors")
    if errors:
        entries = errors if isinstance(errors, list) else []
        messages = [str(error.get("message", "")) for error in entries if isinstance(error, dict)]
        if messages and all(
            any(marker in message for marker in RAILWAY_NOT_READY_MESSAGES)
            for message in messages
        ):
            raise RailwayNotReadyError(json.dumps(errors)[:500])
        raise SystemExit(f"Railway GraphQL errors: {json.dumps(errors)[:500]}")
    return result["data"]


def _project_service_ids(project_id: str) -> tuple[dict[str, str], list[dict]]:
    data = _railway(
        """
        query($projectId: String!) {
          project(id: $projectId) {
            services { edges { node { id name } } }
            environments { edges { node { id name } } }
          }
        }
        """,
        {"projectId": project_id},
    )
    services = {
        edge["node"]["name"]: edge["node"]["id"]
        for edge in data["project"]["services"]["edges"]
    }
    environments = [edge["node"] for edge in data["project"]["environments"]["edges"]]
    return services, environments


def _resolve_domain(project_id: str, environment_id: str, service_id: str) -> str | None:
    data = _railway(
        """
        query($projectId: String!, $environmentId: String!, $serviceId: String!) {
          domains(projectId: $projectId, environmentId: $environmentId, serviceId: $serviceId) {
            serviceDomains { domain }
            customDomains { domain }
          }
        }
        """,
        {
            "projectId": project_id,
            "environmentId": environment_id,
            "serviceId": service_id,
        },
    )
    custom = data["domains"].get("customDomains") or []
    if custom:
        return custom[0]["domain"]
    service_domains = data["domains"].get("serviceDomains") or []
    if service_domains:
        return service_domains[0]["domain"]
    return None


def _variables(project_id: str, environment_id: str, service_id: str) -> dict:
    return _railway(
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


def _upsert(
    project_id: str, environment_id: str, service_id: str, name: str, value: str
) -> None:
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


def _redeploy(environment_id: str, service_id: str) -> None:
    _railway(
        """
        mutation($environmentId: String!, $serviceId: String!) {
          serviceInstanceRedeploy(environmentId: $environmentId, serviceId: $serviceId)
        }
        """,
        {"environmentId": environment_id, "serviceId": service_id},
    )


def expected_resolved(template: str, api_domain: str, frontend_domain: str) -> str:
    """Expand the two templates we write so we can compare against Railway's resolved values."""
    return (
        template.replace("${{neura-api.RAILWAY_PUBLIC_DOMAIN}}", api_domain)
        .replace("${{neura-frontend.RAILWAY_PUBLIC_DOMAIN}}", frontend_domain)
    )


def wire_environment(
    project_id: str,
    environment: dict,
    service_ids: dict[str, str],
    *,
    skip_redeploy: bool = False,
) -> bool:
    env_id = environment["id"]
    env_name = environment["name"]
    api_id = service_ids.get("neura-api")
    fe_id = service_ids.get("neura-frontend")
    if not api_id or not fe_id:
        print(f"{env_name}: missing neura-api or neura-frontend — skip")
        return False
    api_domain = _resolve_domain(project_id, env_id, api_id)
    fe_domain = _resolve_domain(project_id, env_id, fe_id)
    if not api_domain or not fe_domain:
        print(f"{env_name}: no public domains yet (api={api_domain} frontend={fe_domain})")
        return False

    any_changed = False
    for service_name, desired in WIRE_VARS.items():
        service_id = service_ids.get(service_name)
        if service_id is None:
            print(f"{env_name}: service {service_name!r} missing — skip")
            continue
        current = _variables(project_id, env_id, service_id)
        changed_names: list[str] = []
        for name, template in desired.items():
            want = expected_resolved(template, api_domain, fe_domain)
            have = current.get(name)
            if have == want:
                continue
            _upsert(project_id, env_id, service_id, name, template)
            changed_names.append(name)
            print(f"{env_name} {service_name}.{name}: {have!r} -> {want!r}")
        if changed_names:
            any_changed = True
            if skip_redeploy:
                names = ", ".join(changed_names)
                print(f"{env_name} {service_name}: upserted {names} (no redeploy)")
            else:
                _redeploy(env_id, service_id)
                print(f"{env_name} {service_name}: redeployed")
        else:
            print(f"{env_name} {service_name}: already wired")
    return any_changed


def _wait_env(project_id: str, pr_number: int) -> dict:
    suffix = f"pr-{pr_number}"
    last_envs: list[str] = []
    for attempt in range(1, ENV_DISCOVERY_ATTEMPTS + 1):
        _services, environments = _project_service_ids(project_id)
        last_envs = [env["name"] for env in environments]
        for env in environments:
            if env["name"] == suffix or env["name"].endswith(f"-{suffix}"):
                return env
        print(
            f"Preview env for pr-{pr_number} not ready "
            f"(attempt {attempt}/{ENV_DISCOVERY_ATTEMPTS}); "
            f"have {last_envs}"
        )
        time.sleep(ENV_DISCOVERY_DELAY_S)
    raise SystemExit(f"No Railway preview environment found for pr-{pr_number}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pr", type=int, help="PR number whose preview env to wire")
    group.add_argument(
        "--all-previews",
        action="store_true",
        help="Wire every environment whose name contains -pr-",
    )
    group.add_argument(
        "--production",
        action="store_true",
        help="Store the same reference templates on production",
    )
    parser.add_argument(
        "--skip-redeploy",
        action="store_true",
        help="Upsert variables but do not redeploy",
    )
    args = parser.parse_args(argv)

    if not os.environ.get("RAILWAY_API_TOKEN"):
        print("RAILWAY_API_TOKEN unset — skip (preview wire is inert without it)")
        return 0
    project_id = os.environ.get("RAILWAY_PROJECT_ID")
    if not project_id:
        raise SystemExit("RAILWAY_PROJECT_ID is required")

    service_ids, environments = _project_service_ids(project_id)
    targets: list[dict]
    if args.pr is not None:
        targets = [_wait_env(project_id, args.pr)]
        # refresh ids after wait
        service_ids, _ = _project_service_ids(project_id)
    elif args.all_previews:
        targets = [env for env in environments if "-pr-" in env["name"]]
        if not targets:
            print("No preview environments found")
            return 0
    else:
        targets = [env for env in environments if env["name"] == "production"]
        if not targets:
            raise SystemExit("No production environment found")

    skip = args.skip_redeploy or args.production
    # Production: write templates so new PR clones inherit them. Only
    # skip redeploy when the resolved URL is already correct.
    if args.production:
        skip = args.skip_redeploy

    for env in targets:
        try:
            wire_environment(project_id, env, service_ids, skip_redeploy=skip)
        except RailwayNotReadyError as exc:
            print(f"{env['name']}: not ready: {exc}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
