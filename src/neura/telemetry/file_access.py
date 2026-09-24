"""Extract per-event file / knowledge-touch rows from a raw payload.

Pure and recomputable. The daemon never opens ``tool-results/*.txt``.
Codex terminal I/O is allowlisted argv only — no pipes, eval, or xargs.

Repo identity is taken from the *path* (``~/code/<x>/``,
``~/data/code/<x>/``, ``~/.t3/worktrees/<x>/``), not the session cwd,
so a file in clone B is attributed to B instead of being dropped.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from neura.telemetry.chat_network import extract_cwd_git, inner_payload
from neura.telemetry.memory_files import is_harness_memory_path
from neura.telemetry.repo_derivation import (
    modal_repo,
    relativize_repo_path,
    repo_locator_from_path,
)

AccessKind = Literal["read", "edit", "write", "search", "patch"]
KnowledgeAction = Literal[
    "read",
    "edit",
    "write",
    "search",
    "patch",
    "create",
    "delete",
    "rename",
    "inject",
]

_CLAUDE_ACCESS: dict[str, KnowledgeAction] = {
    "Read": "read",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Write": "write",
    "Glob": "search",
    "Grep": "search",
}
_GROK_ACCESS: dict[str, KnowledgeAction] = {
    "read_file": "read",
    "grep": "search",
    "search_replace": "edit",
    "str_replace": "edit",
    "write": "write",
}
_CODEX_ACCESS: dict[str, KnowledgeAction] = {
    "view_image": "read",
    "apply_patch": "patch",
}
_CMD_JSON_RE = re.compile(r'"cmd"\s*:\s*"((?:\\.|[^"\\])*)"')
_PATCH_FILE_RE = re.compile(
    r"^\*\*\* (?:Update|Add|Delete) File: (.+)$",
    re.MULTILINE,
)
_PATCH_KIND = {"update": "edit", "add": "create", "delete": "delete"}
_FILE_ACCESS_COMPAT: dict[str, AccessKind] = {
    "create": "write",
    "delete": "edit",
    "rename": "edit",
}
_SHELL_COMPOSITION_RE = re.compile(r"(\||&&|\|\||;|`|\$\(|\n|\r)")
_CODEX_EXEC_NAMES = frozenset({"exec_command", "exec", "shell"})
_CODEX_ARGV_ACTIONS: dict[str, KnowledgeAction] = {
    "cat": "read",
    "head": "read",
    "tail": "read",
    "rg": "search",
    "grep": "search",
    "sed": "edit",
    "tee": "write",
    "cp": "write",
    "mv": "rename",
    "rm": "delete",
}
_BLOCKED_ARGV = frozenset({"eval", "xargs"})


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


@dataclass(frozen=True)
class KnowledgeTouch:
    kind: str
    namespace: str
    locator: str
    action: KnowledgeAction
    via: str
    from_locator: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)
    repo_owner: str | None = None
    repo_name: str | None = None
    path_abs: str | None = None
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
    """Compatibility wrapper over :func:`extract_knowledge_touches`."""
    found: list[FileAccess] = []
    seen: set[tuple[str, str]] = set()
    for touch in extract_knowledge_touches(
        payload,
        provider=provider,
        repo_name=repo_name,
        repo_owner=repo_owner,
        cwd=cwd,
    ):
        if touch.kind != "file":
            continue
        access = _FILE_ACCESS_COMPAT.get(touch.action, touch.action)
        if access not in ("read", "edit", "write", "search", "patch"):
            continue
        key = (touch.locator, access)
        if key in seen:
            continue
        seen.add(key)
        found.append(
            FileAccess(
                path_rel=touch.locator,
                path_abs=touch.path_abs,
                access=access,  # type: ignore[arg-type]
                via=touch.via,
                repo_owner=touch.repo_owner,
                repo_name=touch.repo_name,
                lines_added=touch.lines_added,
                lines_removed=touch.lines_removed,
            )
        )
    return found


def space_rows_from_event_payloads(
    events: Iterable[dict[str, Any]],
    *,
    limit: int = 8000,
) -> list[dict[str, Any]]:
    """Turn stored transcript events into twin-city rows.

    Used when ``telemetry_fact_knowledge_touch`` was never backfilled.
    Each event needs ``payload``, ``occurred_at``, and ``session_id``;
    ``provider`` / ``repo_name`` / ``cwd`` come from the session join.
    """
    out: list[dict[str, Any]] = []
    for event in events:
        payload = event.get("payload")
        occurred_at = event.get("occurred_at")
        session_id = event.get("session_id")
        if not isinstance(payload, dict) or occurred_at is None or not session_id:
            continue
        try:
            touches = extract_knowledge_touches(
                payload,
                provider=str(event.get("provider") or ""),
                repo_name=event.get("repo_name"),
                cwd=event.get("cwd"),
            )
        except Exception:
            continue
        for touch in touches:
            if touch.kind not in ("file", "memory") or not touch.locator:
                continue
            out.append(
                {
                    "locator": touch.locator,
                    "kind": touch.kind,
                    "action": touch.action,
                    "occurred_at": occurred_at,
                    "session_id": str(session_id),
                }
            )
            if len(out) >= limit:
                return out
    return out


def extract_knowledge_touches(
    payload: dict[str, Any],
    *,
    provider: str,
    repo_name: str | None = None,
    repo_owner: str | None = None,
    cwd: str | None = None,
) -> list[KnowledgeTouch]:
    """Return zero or more knowledge-touch rows implied by one raw payload."""
    if not isinstance(payload, dict):
        return []
    git = extract_cwd_git(payload)
    session_owner = git.get("repo_owner") or repo_owner
    session_name = git.get("repo_name") or repo_name
    git_root = git.get("git_root")
    cwd = git.get("cwd") or cwd
    found: list[KnowledgeTouch] = []
    seen: set[tuple[str, str, str]] = set()

    def add(
        path: str | None,
        action: KnowledgeAction,
        via: str,
        *,
        added: int | None = None,
        removed: int | None = None,
        from_path: str | None = None,
        extra: dict[str, Any] | None = None,
        kind: str = "file",
    ) -> None:
        touch_kind = "memory" if is_harness_memory_path(path) else kind
        if touch_kind == "memory":
            extra = {**(extra or {}), "origin": (extra or {}).get("origin") or "memory_read"}
        touch = _resolve_touch(
            path,
            action,
            via,
            session_owner=session_owner,
            session_name=session_name,
            git_root=git_root,
            cwd=cwd,
            added=added,
            removed=removed,
            from_path=from_path,
            extra=extra,
            kind=touch_kind,
        )
        if touch is None:
            return
        key = (touch.namespace, touch.locator, touch.action)
        if key in seen:
            return
        seen.add(key)
        found.append(touch)

    if payload.get("kind") == "memory_file":
        touch = _memory_file_touch(payload, provider)
        return [touch] if touch is not None else []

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


def repo_from_payloads(
    payloads: Iterable[dict[str, Any]],
    *,
    provider: str,
    cwd: str | None = None,
) -> tuple[str | None, str | None]:
    """Last-resort ``(repo_owner, repo_name)`` read off touched file paths.

    The session's ``cwd`` told us nothing and its git remote told us
    nothing, but the files it read and edited usually sit under a
    recognisable clone prefix. Returns the modal repo across every file
    touch in *payloads*.

    ``repo_name`` is deliberately **not** passed down to the extractor:
    with no session repo to fall back on, only paths carrying a real
    clone prefix contribute a repo, so a stray ``/etc/hosts`` cannot
    invent one. Malformed payloads are skipped, never raised — this runs
    inside the ingest transaction.

    Shared by ingest
    (:meth:`neura.db.repositories.telemetry_repo.TelemetryEventRepository._repo_from_touched_paths`)
    and ``scripts/backfill_telemetry_repo_attribution.py`` so the two can
    never disagree about what a session's repo is.
    """
    candidates: list[tuple[str | None, str | None]] = []
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        try:
            touches = extract_knowledge_touches(payload, provider=provider, repo_name=None, cwd=cwd)
        except Exception:
            continue
        candidates.extend(
            (touch.repo_owner, touch.repo_name) for touch in touches if touch.kind == "file"
        )
    return modal_repo(candidates)


def file_namespace(repo_owner: str | None, repo_name: str | None) -> str:
    """Stable ``owner/repo`` (or bare repo) namespace for file touches."""
    name = (repo_name or "").strip()
    owner = (repo_owner or "").strip()
    if owner and name:
        return f"{owner}/{name}"
    return name


def _resolve_touch(
    path: str | None,
    action: KnowledgeAction,
    via: str,
    *,
    session_owner: str | None,
    session_name: str | None,
    git_root: str | None,
    cwd: str | None,
    added: int | None,
    removed: int | None,
    from_path: str | None,
    extra: dict[str, Any] | None = None,
    kind: str = "file",
) -> KnowledgeTouch | None:
    if not path or not isinstance(path, str):
        return None
    raw = path.strip()
    if not raw or _is_tool_result_sidecar(raw):
        return None
    abs_path = raw if raw.startswith("/") else None
    if kind == "memory" or is_harness_memory_path(raw):
        kind = "memory"
        locator = _memory_locator(raw)
        repo_name = None
        repo_owner = None
    else:
        prefixed = repo_locator_from_path(raw)
        if prefixed:
            repo_name, locator = prefixed
            repo_owner = session_owner if session_name == repo_name else None
        else:
            locator = relativize_repo_path(raw, git_root=git_root, cwd=cwd, repo_name=session_name)
            if not locator or _is_tool_result_sidecar(locator):
                return None
            repo_name = session_name
            repo_owner = session_owner
    if not locator:
        return None
    from_locator = None
    if from_path:
        from_touch = _resolve_touch(
            from_path,
            "read",
            via,
            session_owner=session_owner,
            session_name=session_name,
            git_root=git_root,
            cwd=cwd,
            added=None,
            removed=None,
            from_path=None,
        )
        from_locator = from_touch.locator if from_touch else None
    extras: dict[str, Any] = {}
    if abs_path:
        extras["path_abs"] = abs_path
    if added is not None:
        extras["lines_added"] = added
    if removed is not None:
        extras["lines_removed"] = removed
    if repo_owner:
        extras["repo_owner"] = repo_owner
    if repo_name:
        extras["repo_name"] = repo_name
    extras["depth"] = 0 if locator in {"CLAUDE.md", "AGENTS.md"} else locator.count("/")
    if extra:
        extras.update({k: v for k, v in extra.items() if v is not None})
    namespace = file_namespace(repo_owner, repo_name)
    if kind == "memory":
        via_provider = (via or "").split(".", 1)[0]
        namespace = (
            f"memory/{via_provider}"
            if via_provider in {"claude", "codex", "grok"}
            else "memory/harness"
        )
    return KnowledgeTouch(
        kind=kind,
        namespace=namespace,
        locator=locator,
        action=action,
        via=via,
        from_locator=from_locator,
        extras=extras,
        repo_owner=repo_owner,
        repo_name=repo_name,
        path_abs=abs_path,
        lines_added=added,
        lines_removed=removed,
    )


def _is_tool_result_sidecar(path: str) -> bool:
    normalized = path.replace("\\", "/")
    return "tool-results/" in normalized


def _memory_locator(path: str) -> str:
    """Stable locator: ``<project_key>/MEMORY.md`` or ExtraRoot-relative."""
    normalized = path.replace("\\", "/").rstrip("/")
    for marker in ("/memory/", "/memories/"):
        idx = normalized.rfind(marker)
        if idx < 0:
            continue
        rest = normalized[idx + len(marker) :]
        parent = normalized[:idx]
        project = parent.rsplit("/", 1)[-1] if parent else ""
        if project and project not in {"memory", "memories"}:
            return f"{project}/{rest}" if rest else project
        return rest or normalized.rsplit("/", 1)[-1]
    return normalized.rsplit("/", 1)[-1]


def _memory_file_touch(payload: dict[str, Any], provider: str) -> KnowledgeTouch | None:
    """Growth of a local harness memory store (not a repo file Read)."""
    rel = str(payload.get("rel") or payload.get("path") or "").strip()
    if not rel:
        return None
    locator = rel.replace("\\", "/").lstrip("/")
    extras: dict[str, Any] = {
        "origin": "memory_store",
        "scope": payload.get("scope"),
        "role": payload.get("role"),
        "project_key": payload.get("project_key"),
        "store": payload.get("store"),
        "bytes": payload.get("bytes"),
        "lines": payload.get("lines"),
        "sha256": payload.get("sha256"),
        "hash_capped": payload.get("hash_capped"),
    }
    abs_path = payload.get("path") if isinstance(payload.get("path"), str) else None
    if abs_path:
        extras["path_abs"] = abs_path
    via = f"{provider}.memory"
    return KnowledgeTouch(
        kind="memory",
        namespace=f"memory/{provider}",
        locator=locator,
        action="write",
        via=via,
        extras={k: v for k, v in extras.items() if v is not None},
        path_abs=abs_path,
    )


def _from_claude(payload: dict[str, Any], add: Any) -> None:
    att = payload.get("attachment") if payload.get("type") == "attachment" else None
    if isinstance(att, dict) and att.get("type") == "nested_memory":
        path = att.get("path") or att.get("filename")
        add(
            path,
            "inject",
            "claude.nested_memory",
            extra={"origin": "injected_nested"},
        )
        return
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
    amd = _codex_agents_md(payload, inner)
    if amd is not None:
        directory = str(amd.get("directory") or "").rstrip("/")
        text = amd.get("text") if isinstance(amd.get("text"), str) else ""
        path = f"{directory}/CLAUDE.md" if directory else "CLAUDE.md"
        extra: dict[str, Any] = {
            "origin": "injected_root",
            "bytes": len(text) if text else None,
            "content_hash": _sha256_text(text) if text else None,
        }
        add(path, "inject", "codex.world_state.agents_md", extra=extra)
        return
    if ptype == "patch_apply_end":
        changes = inner.get("changes")
        if isinstance(changes, dict):
            for path, spec in changes.items():
                kind: KnowledgeAction = "write"
                if isinstance(spec, dict) and spec.get("type") in _PATCH_KIND:
                    kind = _PATCH_KIND[str(spec["type"])]  # type: ignore[index]
                add(path, kind, "codex.patch_apply_end")
        return
    name = inner.get("name")
    if ptype in {"function_call", "custom_tool_call"} and name == "apply_patch":
        args = inner.get("arguments") or inner.get("input")
        text = args if isinstance(args, str) else json.dumps(args or "")
        for match in _PATCH_FILE_RE.finditer(text):
            add(match.group(1).strip(), "patch", "codex.apply_patch")
        return
    if ptype == "exec_command_begin" or (
        ptype in {"function_call", "custom_tool_call"} and name in _CODEX_EXEC_NAMES
    ):
        _from_codex_exec(inner, payload, add)
        return
    if ptype in {"function_call", "custom_tool_call"}:
        access = _CODEX_ACCESS.get(str(name or ""))
        if not access:
            return
        parsed = _parse_tool_args(inner.get("arguments") or inner.get("input"))
        if parsed:
            add(
                parsed.get("path") or parsed.get("file_path") or parsed.get("filename"),
                access,
                f"codex.{name}",
            )


def _from_codex_exec(inner: dict[str, Any], payload: dict[str, Any], add: Any) -> None:
    command = (
        inner.get("command") or inner.get("cmd") or payload.get("command") or payload.get("cmd")
    )
    if command is None:
        parsed = _parse_tool_args(inner.get("arguments") or inner.get("input"))
        if parsed:
            command = parsed.get("command") or parsed.get("cmd")
        elif isinstance(inner.get("input"), str) and "exec_command" in inner["input"]:
            for cmd_str in _CMD_JSON_RE.findall(inner["input"]):
                _from_codex_exec({**inner, "cmd": _decode_json_str(cmd_str)}, payload, add)
            return
    for path, action, from_path, cmd in _allowlisted_codex_paths(command):
        add(path, action, f"codex.exec.{cmd}", from_path=from_path)


def _from_grok(payload: dict[str, Any], add: Any) -> None:
    pack = payload.get("agents_md_files")
    if isinstance(pack, list) and pack:
        for doc in pack:
            if not isinstance(doc, dict):
                continue
            path = doc.get("file_path") or doc.get("file_name")
            content = doc.get("content") if isinstance(doc.get("content"), str) else ""
            add(
                path,
                "inject",
                "grok.agents_md_files",
                extra={
                    "origin": "injected_root",
                    "bytes": len(content) if content else None,
                    "content_hash": _sha256_text(content) if content else None,
                },
            )
        return
    if payload.get("hunkId") and payload.get("filePath"):
        event = str(payload.get("eventType") or "edit")
        access: KnowledgeAction = "create" if event == "added" else "edit"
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
        parsed = _parse_tool_args(call.get("arguments"))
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


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _decode_json_str(raw: str) -> str:
    try:
        decoded = json.loads(f'"{raw}"')
    except json.JSONDecodeError:
        return raw.replace('\\"', '"')
    return decoded if isinstance(decoded, str) else raw


def _codex_agents_md(payload: dict[str, Any], inner: dict[str, Any]) -> dict[str, Any] | None:
    if payload.get("type") != "world_state" and inner.get("type") != "world_state":
        return None
    state = inner.get("state") if isinstance(inner.get("state"), dict) else None
    if state is None and isinstance(payload.get("payload"), dict):
        nested = payload["payload"].get("state")
        state = nested if isinstance(nested, dict) else None
    if not isinstance(state, dict):
        return None
    amd = state.get("agents_md")
    return amd if isinstance(amd, dict) else None


def _parse_tool_args(args: Any) -> dict[str, Any] | None:
    if isinstance(args, dict):
        return args
    if isinstance(args, str):
        try:
            decoded = json.loads(args)
        except json.JSONDecodeError:
            return None
        if isinstance(decoded, dict):
            return decoded
    return None


def _allowlisted_codex_paths(
    command: Any,
) -> list[tuple[str, KnowledgeAction, str | None, str]]:
    tokens = _codex_argv_tokens(command)
    if not tokens:
        return []
    cmd = tokens[0]
    rest = tokens[1:]
    if cmd == "git":
        return _git_allowlisted_paths(rest)
    if cmd == "sed":
        inplace = any(token == "-i" or token.startswith("-i") for token in rest)
        files = [token for token in rest if _is_pathish(token)]
        action: KnowledgeAction = "edit" if inplace else "read"
        return [(path, action, None, cmd) for path in files[-1:]]
    if cmd == "mv":
        files = [token for token in rest if _is_pathish(token)]
        if len(files) >= 2:
            return [(files[-1], "rename", files[-2], cmd)]
        return []
    if cmd == "cp":
        files = [token for token in rest if _is_pathish(token)]
        rows: list[tuple[str, KnowledgeAction, str | None, str]] = []
        if len(files) >= 2:
            rows.append((files[-2], "read", None, cmd))
            rows.append((files[-1], "write", None, cmd))
        elif files:
            rows.append((files[-1], "write", None, cmd))
        return rows
    action = _CODEX_ARGV_ACTIONS.get(cmd)
    if action is None:
        return []
    files = _pathish_operands(cmd, rest)
    return [(path, action, None, cmd) for path in files]


def _git_allowlisted_paths(
    rest: list[str],
) -> list[tuple[str, KnowledgeAction, str | None, str]]:
    if not rest:
        return []
    sub = rest[0]
    if sub == "show":
        for token in rest[1:]:
            if token.startswith("-"):
                continue
            path = token.split(":", 1)[-1] if ":" in token else token
            if _is_pathish(path):
                return [(path, "read", None, "git")]
        return []
    if sub == "diff":
        if "--" not in rest:
            return []
        after = rest[rest.index("--") + 1 :]
        return [(token, "read", None, "git") for token in after if _is_pathish(token)]
    if sub == "add":
        return [(token, "edit", None, "git") for token in rest[1:] if _is_pathish(token)]
    return []


def _pathish_operands(cmd: str, rest: list[str]) -> list[str]:
    if cmd in {"rg", "grep"}:
        non_flags = [token for token in rest if not token.startswith("-")]
        if len(non_flags) >= 2:
            return [non_flags[-1]]
        if len(non_flags) == 1 and ("/" in non_flags[0] or "." in non_flags[0]):
            return [non_flags[0]]
        return []
    return [token for token in rest if _is_pathish(token)]


def _codex_argv_tokens(command: Any) -> list[str] | None:
    tokens: list[str]
    if isinstance(command, list):
        tokens = [str(item) for item in command if isinstance(item, (str, int))]
    elif isinstance(command, str):
        if _SHELL_COMPOSITION_RE.search(command):
            return None
        try:
            tokens = shlex.split(command, posix=True)
        except ValueError:
            return None
    else:
        return None
    while tokens and "=" in tokens[0] and not tokens[0].startswith("-"):
        tokens = tokens[1:]
    if not tokens:
        return None
    if any(token in {"|", ";", "&&", "||"} for token in tokens):
        return None
    heads = [token.rsplit("/", 1)[-1] for token in tokens]
    if any(head in _BLOCKED_ARGV for head in heads):
        return None
    tokens[0] = tokens[0].rsplit("/", 1)[-1]
    return tokens


def _is_pathish(token: str) -> bool:
    if not token or token.startswith("-") or token == "--":
        return False
    return not _is_tool_result_sidecar(token)
