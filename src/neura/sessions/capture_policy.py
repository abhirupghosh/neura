"""Pinned Codex source-policy admission, including scanning excluded records.

Unknown keys are ACCEPTED (founder decision, 2026-10-10): Codex adds turn_context
fields between releases and rejecting them omitted whole sessions as
``unsupported_schema``. Known keys keep their type checks, and every value,
including unknown ones, still passes the structural ``_scan_native`` safety scan
(hooks/MCP/env/execution policy/backups). The record itself is never uploaded.
"""

from __future__ import annotations

from typing import Any

from neura.sessions.security import SnapshotError, _scan_native

# Known turn_context keys (documentation; unknown keys are accepted and scanned).
_CODEX_CONTEXT_KEYS = {
    "turn_id",
    "root_turn_id",
    "disabled_plugin_ids",
    "cwd",
    "workspace_roots",
    "current_date",
    "timezone",
    "approval_policy",
    "approvals_reviewer",
    "sandbox_policy",
    "permission_profile",
    "active_permission_profile",
    "network",
    "file_system_sandbox_policy",
    "model",
    "comp_hash",
    "personality",
    "collaboration_mode",
    "multi_agent_version",
    "multi_agent_mode",
    "realtime_active",
    "cyber_access_program",
    "effort",
    "summary",
}


_CODEX_EXCLUDED_POLICIES = {
    "approval_policy",
    "sandbox_policy",
    "permission_profile",
    "active_permission_profile",
    "file_system_sandbox_policy",
}


def _codex_context(row: dict[str, Any]) -> None:
    """Only the pinned, authorized source-policy record may be omitted whole."""
    # openai/codex 979011409d, rollout/src/recorder.rs load_rollout_items:
    # independent SessionMeta + ResponseItem history loads without TurnContext.
    payload = row.get("payload")
    if not isinstance(payload, dict) or not isinstance(row.get("timestamp"), str):
        raise SnapshotError("unsupported_schema")
    if (
        not isinstance(payload.get("cwd"), str)
        or not payload["cwd"].startswith("/")
        or not isinstance(payload.get("model"), str)
        or not payload["model"]
        or payload.get("summary") not in {"auto", "concise", "detailed", "none"}
        or payload.get("approval_policy") not in {"untrusted", "on-failure", "on-request", "never"}
        or not isinstance(payload.get("sandbox_policy"), dict)
        or payload["sandbox_policy"].get("type")
        not in {"read-only", "workspace-write", "danger-full-access", "external-sandbox"}
    ):
        raise SnapshotError("unsupported_schema")
    sandbox = payload["sandbox_policy"]
    sandbox_type = sandbox["type"]
    for key in ("exclude_tmpdir_env_var", "exclude_slash_tmp"):
        if key in sandbox and type(sandbox[key]) is not bool:
            raise SnapshotError("unsupported_schema")
    network = sandbox.get("network_access")
    if network is not None:
        if sandbox_type == "external-sandbox":
            if not isinstance(network, str) or network not in {"enabled", "restricted"}:
                raise SnapshotError("unsupported_schema")
        elif type(network) is not bool:
            raise SnapshotError("unsupported_schema")
    for value in (sandbox.get("writable_roots"), payload.get("workspace_roots")):
        if value is not None and (
            not isinstance(value, list)
            or any(not isinstance(p, str) or not p.startswith("/") for p in value)
        ):
            raise SnapshotError("unsupported_schema")
    for key in ("turn_id", "root_turn_id", "current_date", "timezone", "comp_hash", "personality"):
        if payload.get(key) is not None and not isinstance(payload[key], str):
            raise SnapshotError("unsupported_schema")
    if payload.get("realtime_active") is not None and type(payload["realtime_active"]) is not bool:
        raise SnapshotError("unsupported_schema")
    profile = payload.get("permission_profile")
    if profile is not None:
        if not isinstance(profile, dict) or profile.get("type") not in {
            "managed",
            "disabled",
            "external",
        }:
            raise SnapshotError("unsupported_schema")
        if profile["type"] != "disabled" and profile.get("network") not in {
            "enabled",
            "restricted",
        }:
            raise SnapshotError("unsupported_schema")
        if profile["type"] == "managed":
            system = profile.get("file_system")
            if not isinstance(system, dict) or system.get("type") not in {
                "restricted",
                "unrestricted",
            }:
                raise SnapshotError("unsupported_schema")
            if system["type"] == "restricted":
                if not isinstance(system.get("entries"), list):
                    raise SnapshotError("unsupported_schema")
                for entry in system["entries"]:
                    if (
                        not isinstance(entry, dict)
                        or not isinstance(entry.get("path"), (str, dict))
                        or entry.get("access") not in {"read", "write", "deny"}
                        or entry.get("missing_path_behavior") not in {None, "skip"}
                    ):
                        raise SnapshotError("unsupported_schema")
                depth = system.get("glob_scan_max_depth")
                if depth is not None and (type(depth) is not int or depth <= 0):
                    raise SnapshotError("unsupported_schema")
    for key in (
        "active_permission_profile",
        "network",
        "file_system_sandbox_policy",
        "collaboration_mode",
    ):
        if payload.get(key) is not None and not isinstance(payload[key], dict):
            raise SnapshotError("unsupported_schema")
    plugins = payload.get("disabled_plugin_ids")
    if plugins is not None and (
        not isinstance(plugins, list) or any(not isinstance(p, str) for p in plugins)
    ):
        raise SnapshotError("unsupported_schema")
    for key, value in payload.items():
        # Scan even excluded policy contents and UNKNOWN keys for unsafe embedded state.
        # Exempt only these OUTER policy names, not hooks/config/auth or nested policies.
        _scan_native(value if key in _CODEX_EXCLUDED_POLICIES else {key: value})
    for key, value in row.items():
        if key != "payload":
            _scan_native({key: value})
