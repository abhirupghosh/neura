"""Extract per-event file accesses from a raw transcript payload.

Pure and recomputable. The daemon never opens ``tool-results/*.txt`` or
parses shell command lines — those are high-footprint / high-noise.
Callers persist one row per (path, access) on *newly accepted* events
only so existing sessions append instead of being rewritten.

Add a new extractor when a provider changes shape. Tag it with ``via``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from neura.telemetry.chat_network import extract_cwd_git, inner_payload
from neura.telemetry.repo_derivation import relativize_repo_path

AccessKind = Literal["read", "edit", "write", "search", "patch"]

_CLAUDE_ACCESS = {
    "Read": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "write",
    "Glob": "search",
    "Grep": "search",
}
_GROK_ACCESS = {
    "read_file": "read",
    "grep": "search",
}
_CODEX_ACCESS = {
    "view_image": "read",
    "apply_patch": "patch",
}
_PATCH_FILE_RE = re.compile(
    r"^\*\*\* (?:Update|Add|Delete) File: (.+)$",
    re.MULTILINE,
)


@dataclass(frozen=True)
class FileAccess:
    path_rel: str
    path_abs: str | None
    access: AccessKind
    via: str
    repo_owner: str | None = None
    repo_name: str | None = None
    lines_added: int | None = None
    lines_removed: int | None = None


def extract_file_accesses(
    payload: dict[str, Any],
    *,
    provider: str,
    repo_name: str | None = None,
    repo_owner: str | None = None,
    cwd: str | None = None,
) -> list[FileAccess]:
    """Return zero or more file accesses implied by one raw payload."""
    if not isinstance(payload, dict):
        return []
    git = extract_cwd_git(payload)
    owner = git.get("repo_owner") or repo_owner
    name = git.get("repo_name") or repo_name
    git_root = git.get("git_root")
    cwd = git.get("cwd") or cwd
    found: list[FileAccess] = []
    seen: set[tuple[str, str]] = set()

    def add(
        path: str | None,
        access: AccessKind,
        via: str,
        *,
        added: int | None = None,
        removed: int | None = None,
    ) -> None:
        if not path or not isinstance(path, str):
            return
        abs_path = path if path.startswith("/") else None
        rel = relativize_repo_path(path, git_root=git_root, cwd=cwd, repo_name=name)
        if not rel:
            return
        key = (rel, access)
        if key in seen:
            return
        seen.add(key)
        found.append(
            FileAccess(
                path_rel=rel,
                path_abs=abs_path,
                access=access,
                via=via,
                repo_owner=owner,
                repo_name=name,
                lines_added=added,
                lines_removed=removed,
            )
        )

    if provider == "claude":
        _from_claude(payload, add)
    elif provider == "codex":
        _from_codex(payload, add)
    elif provider == "grok":
        _from_grok(payload, add)
    else:
        _from_claude(payload, add)
        _from_codex(payload, add)
        _from_grok(payload, add)
    return found


def _from_claude(payload: dict[str, Any], add: Any) -> None:
    message = payload.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = block.get("name")
            access = _CLAUDE_ACCESS.get(str(name or ""))
            if not access:
                continue
            inp = block.get("input") if isinstance(block.get("input"), dict) else {}
            add(
                inp.get("file_path") or inp.get("path"),
                access,
                f"claude.{name}",
            )
    if payload.get("hunkId") and payload.get("filePath"):
        add(payload.get("filePath"), "edit", "claude.hunk")


def _from_codex(payload: dict[str, Any], add: Any) -> None:
    inner = inner_payload(payload)
    ptype = inner.get("type") or payload.get("type")
    if ptype == "patch_apply_end":
        changes = inner.get("changes")
        if isinstance(changes, dict):
            for path, spec in changes.items():
                kind = "write"
                if isinstance(spec, dict) and spec.get("type") in {"update", "add", "delete"}:
                    kind = (
                        "edit"
                        if spec["type"] == "update"
                        else ("write" if spec["type"] == "add" else "edit")
                    )
                add(path, kind, "codex.patch_apply_end")  # type: ignore[arg-type]
        return
    name = inner.get("name")
    if ptype in {"function_call", "custom_tool_call"} and name == "apply_patch":
        args = inner.get("arguments") or inner.get("input")
        text = args if isinstance(args, str) else json.dumps(args or "")
        for match in _PATCH_FILE_RE.finditer(text):
            add(match.group(1).strip(), "patch", "codex.apply_patch")
        return
    if ptype in {"function_call", "custom_tool_call"}:
        access = _CODEX_ACCESS.get(str(name or ""))
        if not access:
            return
        args = inner.get("arguments") or inner.get("input")
        parsed: dict[str, Any] | None = None
        if isinstance(args, dict):
            parsed = args
        elif isinstance(args, str):
            try:
                decoded = json.loads(args)
            except json.JSONDecodeError:
                decoded = None
            if isinstance(decoded, dict):
                parsed = decoded
        if parsed:
            add(
                parsed.get("path") or parsed.get("file_path") or parsed.get("filename"),
                access,
                f"codex.{name}",
            )


def _from_grok(payload: dict[str, Any], add: Any) -> None:
    if payload.get("hunkId") and payload.get("filePath"):
        event = str(payload.get("eventType") or "edit")
        access: AccessKind = "write" if event == "added" else "edit"
        added = payload.get("linesAdded")
        removed = payload.get("linesRemoved")
        add(
            payload.get("filePath"),
            access,
            "grok.hunk_records",
            added=added if isinstance(added, int) else None,
            removed=removed if isinstance(removed, int) else None,
        )
        return
    for call in payload.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        name = call.get("name")
        access = _GROK_ACCESS.get(str(name or ""))
        if not access:
            continue
        args = call.get("arguments")
        parsed: dict[str, Any] | None = None
        if isinstance(args, dict):
            parsed = args
        elif isinstance(args, str):
            try:
                decoded = json.loads(args)
            except json.JSONDecodeError:
                decoded = None
            if isinstance(decoded, dict):
                parsed = decoded
        if not parsed:
            continue
        add(
            parsed.get("target_file") or parsed.get("file_path") or parsed.get("path"),
            access,
            f"grok.{name}",
        )
    if payload.get("type") == "tool_started" and payload.get("tool_name") == "read_file":
        # events.jsonl only has the name; the path is on chat_history.
        return
