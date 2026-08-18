from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _load_module():
    path = Path(__file__).resolve().parents[2] / "scripts" / "railway_preview_wire.py"
    spec = importlib.util.spec_from_file_location("railway_preview_wire", path)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


wire = _load_module()
BACKEND_URL_REF = wire.BACKEND_URL_REF
FRONTEND_URL_REF = wire.FRONTEND_URL_REF
WIRE_VARS = wire.WIRE_VARS
expected_resolved = wire.expected_resolved


def test_preview_templates_expand_to_in_environment_hosts() -> None:
    assert (
        expected_resolved(
            BACKEND_URL_REF,
            "neura-api-pr-344.up.railway.app",
            "neura-frontend-pr-344.up.railway.app",
        )
        == "https://neura-api-pr-344.up.railway.app"
    )
    assert (
        expected_resolved(
            FRONTEND_URL_REF,
            "neura-api-pr-344.up.railway.app",
            "neura-frontend-pr-344.up.railway.app",
        )
        == "https://neura-frontend-pr-344.up.railway.app"
    )


def test_production_templates_keep_custom_domains() -> None:
    assert (
        expected_resolved(BACKEND_URL_REF, "api.neura.abhirupghosh.com", "neura.abhirupghosh.com")
        == "https://api.neura.abhirupghosh.com"
    )
    assert (
        expected_resolved(FRONTEND_URL_REF, "api.neura.abhirupghosh.com", "neura.abhirupghosh.com")
        == "https://neura.abhirupghosh.com"
    )


def test_wire_table_covers_frontend_api_and_worker() -> None:
    assert set(WIRE_VARS) == {"neura-frontend", "neura-api", "neura-worker"}
    assert WIRE_VARS["neura-frontend"]["BACKEND_URL"] == BACKEND_URL_REF
    assert "AUTH_SERVER_URL" not in WIRE_VARS["neura-frontend"]
    assert "AUTH_SERVER_URL" not in WIRE_VARS["neura-api"]
