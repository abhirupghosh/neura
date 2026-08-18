"""Infer a copy-paste command to resume a telemetry session in its source CLI.

Default is the local command (the user is already on the session host).
SSH wrappers use the Neura tailnet MagicDNS names so someone on
another machine can hop over and resume there.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

# Org tailnet MagicDNS names (tail000000). Used as `ssh <name>` targets.
# iOS / phones are omitted — they cannot resume a CLI session.
# When a new machine joins, it still works: unknown hostnames pass through
# as their own ssh target and are appended to this roster for that session.
TAILNET_ROSTER: tuple[str, ...] = (
    "dev-linux-1",
    "devbox",
    "dev-laptop",
    "dev-ubuntu",
    "team-laptop",
    "devbox-2",
    "dev-work-laptop",
    "devbox-1",
)

# telemetry_devices.hostname values that are not already MagicDNS names.
_TAILNET_SUFFIX = ".tail000000.ts.net"
HOSTNAME_ALIASES: dict[str, str] = {
    "hil": "dev-linux-1",
    "neura-hermes": "dev-linux-1",
    "mac.attlocal.net": "dev-laptop",
    "dev-mbp": "dev-laptop",
    "dev-laptop.local": "dev-laptop",
    "box": "dev-ubuntu",
}


@dataclass(frozen=True, slots=True)
class ResumeSource:
    tailnet: str
    is_session_host: bool
    command: str


@dataclass(frozen=True, slots=True)
class SessionResume:
    available: bool
    reason: str | None = None
    tool: str | None = None
    resume_id: str | None = None
    hostname: str | None = None
    tailnet: str | None = None
    command: str | None = None
    sources: tuple[ResumeSource, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "available": self.available,
            "reason": self.reason,
            "tool": self.tool,
            "resume_id": self.resume_id,
            "hostname": self.hostname,
            "tailnet": self.tailnet,
            "command": self.command,
            "sources": [
                {
                    "tailnet": src.tailnet,
                    "is_session_host": src.is_session_host,
                    "command": src.command,
                }
                for src in self.sources
            ],
        }


def resolve_tailnet(hostname: str | None) -> str | None:
    """Map a telemetry hostname onto a tailnet MagicDNS ssh target.

    Known aliases remap (``Mac.attlocal.net`` → ``dev-laptop``).
    Anything else is used as-is so a new laptop on the tailnet does not
    need a code change.
    """
    if not hostname:
        return None
    key = hostname.strip().lower()
    if not key:
        return None
    if key.endswith(_TAILNET_SUFFIX):
        key = key[: -len(_TAILNET_SUFFIX)]
    if key in HOSTNAME_ALIASES:
        return HOSTNAME_ALIASES[key]
    if key in TAILNET_ROSTER:
        return key
    if re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,62}", key):
        return key
    return None


def _source_names(session_tailnet: str | None) -> tuple[str, ...]:
    names = list(TAILNET_ROSTER)
    if session_tailnet and session_tailnet not in names:
        names.append(session_tailnet)
    return tuple(names)


def _id_shape(external_session_id: str) -> str:
    if external_session_id.startswith("%2F") or external_session_id.startswith("/"):
        return "path"
    if _UUID_RE.match(external_session_id):
        return "uuid"
    if re.fullmatch(r"[0-9a-f]{8,32}", external_session_id, re.IGNORECASE):
        return "short_hex"
    return "other"


def _inner_command(tool: str, resume_id: str, cwd: str | None) -> str:
    if tool == "grok":
        cmd = f"grok --resume {resume_id}"
    elif tool == "codex":
        cmd = f"codex resume {resume_id}"
    elif tool == "claude":
        cmd = f"claude --resume {resume_id}"
    else:
        raise ValueError(f"unsupported tool {tool}")
    if cwd:
        return f"cd {shlex.quote(cwd)} && {cmd}"
    return cmd


def _ssh_command(tailnet: str, local_command: str) -> str:
    return f"ssh {tailnet} -t {shlex.quote(local_command)}"


def infer_session_resume(
    *,
    tool: str,
    external_session_id: str | None,
    cwd: str | None = None,
    parent_external_id: str | None = None,
    hostname: str | None = None,
) -> SessionResume:
    """Build the default (on-host) resume command plus tailnet SSH copies."""
    tailnet = resolve_tailnet(hostname)
    if tool not in {"grok", "claude", "codex"}:
        return SessionResume(
            available=False,
            reason=f"no resume command for tool {tool!r}",
            tool=tool,
            hostname=hostname,
            tailnet=tailnet,
        )
    ext = (external_session_id or "").strip()
    if not ext:
        return SessionResume(
            available=False,
            reason="session has no external_session_id",
            tool=tool,
            hostname=hostname,
            tailnet=tailnet,
        )

    shape = _id_shape(ext)
    resume_id = ext
    reason: str | None = None
    if tool == "grok" and shape != "uuid":
        return SessionResume(
            available=False,
            reason="grok id is not a session UUID (old daemon used the cwd path)",
            tool=tool,
            resume_id=ext,
            hostname=hostname,
            tailnet=tailnet,
        )
    if tool == "codex" and shape != "uuid":
        return SessionResume(
            available=False,
            reason="codex id is not a session UUID",
            tool=tool,
            resume_id=ext,
            hostname=hostname,
            tailnet=tailnet,
        )
    if tool == "claude" and shape == "short_hex":
        if not parent_external_id:
            return SessionResume(
                available=False,
                reason="claude agent id has no parent session to resume",
                tool=tool,
                resume_id=ext,
                hostname=hostname,
                tailnet=tailnet,
            )
        resume_id = parent_external_id
        reason = "resumes the parent Claude session (this row is a subagent)"
    elif tool == "claude" and shape not in {"uuid", "short_hex"}:
        return SessionResume(
            available=False,
            reason="claude id is not a session UUID",
            tool=tool,
            resume_id=ext,
            hostname=hostname,
            tailnet=tailnet,
        )

    local = _inner_command(tool, resume_id, cwd)
    sources = tuple(
        ResumeSource(
            tailnet=name,
            is_session_host=name == tailnet,
            command=_ssh_command(name, local),
        )
        for name in _source_names(tailnet)
    )
    return SessionResume(
        available=True,
        reason=reason,
        tool=tool,
        resume_id=resume_id,
        hostname=hostname,
        tailnet=tailnet,
        command=local,
        sources=sources,
    )
