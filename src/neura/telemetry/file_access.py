"""Extract per-event file / knowledge-touch rows from a raw payload.

Pure and recomputable. The daemon never opens ``tool-results/*.txt``.
Codex terminal I/O is allowlisted argv only — no pipes, eval, or xargs.

Repo identity is taken from the *path* (``~/code/<x>/``,
``~/data/code/<x>/``, ``~/.t3/worktrees/<x>/``), not the session cwd,
so a file in clone B is attributed to B instead of being dropped.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from typing import Any, Literal

from neura.telemetry.chat_network import extract_cwd_git, inner_payload
from neura.telemetry.repo_derivation import relativize_repo_path, repo_locator_from_path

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
}
_CODEX_ACCESS: dict[str, KnowledgeAction] = {
    "view_image": "read",
    "apply_patch": "patch",
}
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
        access = _FILE_ACCESS_COMPAT.get(touch.action, touch.action)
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
    ) -> None:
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
        )
        if touch is None:
            return
        key = (touch.namespace, touch.locator, touch.action)
        if key in seen:
            return
        seen.add(key)
        found.append(touch)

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
) -> KnowledgeTouch | None:
    if not path or not isinstance(path, str):
        return None
    raw = path.strip()
    if not raw or _is_tool_result_sidecar(raw):
        return None
    abs_path = raw if raw.startswith("/") else None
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
    return KnowledgeTouch(
        kind="file",
        namespace=file_namespace(repo_owner, repo_name),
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
    for path, action, from_path, cmd in _allowlisted_codex_paths(command):
        add(path, action, f"codex.exec.{cmd}", from_path=from_path)


def _from_grok(payload: dict[str, Any], add: Any) -> None:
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
        if not any(token == "-i" or token.startswith("-i") for token in rest):
            return []
        files = [token for token in rest if _is_pathish(token)]
        return [(path, "edit", None, cmd) for path in files[-1:]]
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
