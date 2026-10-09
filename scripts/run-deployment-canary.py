"""One opt-in isolated canary, never a scheduler or external deployment tool.

Run through Infisical/injected environment; NEVER use an env file. Inputs:
  DEPLOYMENT_CANARY_DEFINITION_JSON: versioned CanaryDefinition JSON, no credentials
  DEPLOYMENT_CANARY_PROJECT_ID / DEPLOYMENT_CANARY_ACTOR_ID / DEPLOYMENT_CANARY_RELEASE_ID
  DEPLOYMENT_PLANE_COLLECTION_ENABLED=true: process-level opt-in (defaults OFF)
  DATABASE_URL: existing foundation database with active member owner/admin actor
  Credentials: only the environment variable names selected in the definition

Stored project collection_enabled, service bindings and isolated identity/fixture
references must match. Production requires independent operator identity/fixture
approval before calling this CLI; nothing here authorizes scheduled activation.
Python Playwright and Chromium must be provisioned separately by the integrator.
No artifacts, screenshots, traces, HARs, provider credentials or env files are read.
stdout is bounded normalized evidence JSON only; failures never echo raw exceptions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import structlog

from neura.db.connection import DatabasePool
from neura.db.repositories.deployment_plane_repo import DeploymentPlaneRepository
from neura.deployment_plane.canary import CanaryDefinition, collect_canary


async def run() -> int:
    if os.environ.get("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "").lower() != "true":
        print(json.dumps({"availability": "disabled", "reason_code": "collection_disabled"}))
        return 0
    raw = os.environ["DEPLOYMENT_CANARY_DEFINITION_JSON"]
    if len(raw.encode()) > 65536:
        raise ValueError("definition_too_large")
    definition = CanaryDefinition.model_validate_json(raw)
    if not definition.enabled:
        print(json.dumps({"availability": "disabled", "reason_code": "definition_disabled"}))
        return 0
    dsn = urlsplit(os.environ["DATABASE_URL"])
    if (
        dsn.scheme not in ("postgres", "postgresql")
        or not dsn.hostname
        or dsn.query
        or dsn.fragment
    ):
        raise ValueError("postgres_url_required")
    pool = DatabasePool(
        host=dsn.hostname,
        port=dsn.port or 5432,
        user=unquote(dsn.username or ""),
        password=unquote(dsn.password or ""),
        db=unquote(dsn.path.lstrip("/")),
        ssl="verify-full",
        minsize=1,
        maxsize=2,
    )
    await asyncio.wait_for(pool.connect(), timeout=30)
    try:
        result = await collect_canary(
            DeploymentPlaneRepository(pool),
            os.environ["DEPLOYMENT_CANARY_PROJECT_ID"],
            os.environ["DEPLOYMENT_CANARY_ACTOR_ID"],
            UUID(os.environ["DEPLOYMENT_CANARY_RELEASE_ID"]),
            definition,
            run_id=uuid4(),
            process_enabled=True,
        )
        print(result.model_dump_json())
        return (
            0
            if (
                result.availability == "available"
                and result.journey_verdict == "pass"
                and result.version_verdict == "pass"
            )
            else 2
        )
    finally:
        await asyncio.wait_for(pool.disconnect(), timeout=10)


def main() -> int:
    previous_logging = logging.root.manager.disable
    previous_structlog = structlog.get_config()
    logging.disable(logging.CRITICAL)
    structlog.configure(
        logger_factory=structlog.ReturnLoggerFactory(), cache_logger_on_first_use=False
    )
    try:
        return asyncio.run(run())
    except Exception:
        print(
            json.dumps(
                {"availability": "unavailable", "reason_code": "configuration_or_ingestion_error"}
            )
        )
        return 2
    finally:
        logging.disable(previous_logging)
        structlog.configure(**previous_structlog)


if __name__ == "__main__":
    raise SystemExit(main())
