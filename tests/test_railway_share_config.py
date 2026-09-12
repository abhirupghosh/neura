"""Regression tests for Railway config-as-code files."""

from __future__ import annotations

import shlex
import tomllib
from pathlib import Path

_VALID_BUILDERS = {"NIXPACKS", "DOCKERFILE", "RAILPACK", "HEROKU", "PAKETO"}
_VALID_RESTART_POLICIES = {"ON_FAILURE", "ALWAYS", "NEVER"}


def _config(path: str) -> dict:
    return tomllib.loads(Path(path).read_text())


def test_railway_configs_use_schema_enum_values() -> None:
    for path in ("railway.toml", "railway.worker.toml", "railway.share.toml"):
        config = _config(path)

        assert config["build"]["builder"] in _VALID_BUILDERS
        assert config["deploy"]["restartPolicyType"] in _VALID_RESTART_POLICIES


def test_share_railway_config_uses_share_app_start_command() -> None:
    config = _config("railway.share.toml")
    start_command = config["deploy"]["startCommand"]
    start_tokens = shlex.split(start_command)

    assert config["build"]["builder"] == "DOCKERFILE"
    assert config["build"]["dockerfilePath"] == "Dockerfile.share"
    assert start_tokens[:2] == ["sh", "-c"]
    assert start_tokens[2].startswith("exec python -m uvicorn neura.share.app:app ")
    assert '--port "${PORT:-8080}"' in start_tokens[2]
    assert '--forwarded-allow-ips "*"' in start_tokens[2]
    assert config["deploy"]["healthcheckPath"] == "/health"
    assert config["deploy"]["restartPolicyType"] == "ON_FAILURE"


def test_share_railway_config_limits_watch_patterns() -> None:
    config = _config("railway.share.toml")
    watch_patterns = set(config["build"]["watchPatterns"])

    assert "src/neura/share/**" in watch_patterns
    assert "src/neura/security_headers.py" in watch_patterns
    assert "Dockerfile.share" in watch_patterns
    assert "requirements-share.txt" in watch_patterns
    assert "src/neura/documents/**" in watch_patterns
    assert "src/neura/db/repositories/base.py" in watch_patterns
    assert "src/neura/db/repositories/document_repo.py" in watch_patterns
    assert "Dockerfile" not in watch_patterns
    assert "docs/**" not in watch_patterns
    assert "frontend/**" not in watch_patterns


def test_share_dockerfile_uses_share_dependency_group_without_private_harness() -> None:
    dockerfile = Path("Dockerfile.share").read_text()

    assert "requirements-share.txt" in dockerfile
    assert "uv pip install" in dockerfile
    assert 'PYTHONPATH="/app/src"' in dockerfile
    assert "USER neura" in dockerfile
    assert "EXPOSE 8080" in dockerfile
    assert "pyproject.toml" not in dockerfile
    assert "uv.lock" not in dockerfile
    assert "axon-harness" not in dockerfile
    assert "GH_TOKEN" not in dockerfile
