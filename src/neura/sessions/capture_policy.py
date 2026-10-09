"""Pinned Codex source-policy admission, including scanning excluded records."""

from __future__ import annotations

from typing import Any

from neura.sessions.security import SnapshotError, _scan_native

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
    if (
        not isinstance(payload, dict)
        or not isinstance(row.get("timestamp"), str)
        or set(row) - {"type", "timestamp", "payload"}
    ):
        raise SnapshotError("unsupported_schema")
    if set(payload) - _CODEX_CONTEXT_KEYS:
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
    allowed = {"type"}
    if sandbox_type != "danger-full-access":
        allowed.add("network_access")
    if sandbox_type == "workspace-write":
        allowed.update({"writable_roots", "exclude_tmpdir_env_var", "exclude_slash_tmp"})
    if set(sandbox) - allowed:
        raise SnapshotError("unsupported_schema")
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
        keys = {"type"}
        if profile["type"] != "disabled":
            keys.add("network")
            if profile.get("network") not in {"enabled", "restricted"}:
                raise SnapshotError("unsupported_schema")
        if profile["type"] == "managed":
            keys.add("file_system")
            system = profile.get("file_system")
            if not isinstance(system, dict) or system.get("type") not in {
                "restricted",
                "unrestricted",
            }:
                raise SnapshotError("unsupported_schema")
            system_keys = {"type"}
            if system["type"] == "restricted":
                system_keys.update({"entries", "glob_scan_max_depth"})
                if not isinstance(system.get("entries"), list):
                    raise SnapshotError("unsupported_schema")
                for entry in system["entries"]:
                    if (
                        not isinstance(entry, dict)
                        or set(entry) - {"path", "access", "missing_path_behavior"}
                        or not isinstance(entry.get("path"), (str, dict))
                        or entry.get("access") not in {"read", "write", "deny"}
                        or entry.get("missing_path_behavior") not in {None, "skip"}
                    ):
                        raise SnapshotError("unsupported_schema")
                depth = system.get("glob_scan_max_depth")
                if depth is not None and (type(depth) is not int or depth <= 0):
                    raise SnapshotError("unsupported_schema")
            if set(system) - system_keys:
                raise SnapshotError("unsupported_schema")
        if set(profile) - keys:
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
        # Scan even excluded policy contents for secrets/unsafe embedded dependencies.
        # Exempt only these OUTER policy names, not hooks/config/auth or nested policies.
        _scan_native(value if key in _CODEX_EXCLUDED_POLICIES else {key: value})
    _scan_native({"timestamp": row.get("timestamp")})
