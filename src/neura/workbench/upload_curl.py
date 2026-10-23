"""Shell recipes for large evidence uploads.

MCP tool arguments cannot carry large binaries. Agents upload the file
with curl instead. Two recipes:

* **Presigned R2 PUT** — short-lived storage URL. No Neura bearer.
  The write token already authenticated ``create_evidence_upload``.
* **HTTP POST /api/evidence** — one-shot through Neura. Auth is the
  per-user write token read from a 0600 file or ``$NEURA_API_TOKEN``.

Never interpolate the raw token into these strings. Tool output is
logged in transcripts.
"""

from __future__ import annotations

import shlex
from typing import Any

TOKEN_FILE = "~/.config/neura/api-token"
TOKEN_FILE_ENV = "NEURA_API_TOKEN_FILE"
TOKEN_ENV_VARS = ("NEURA_API_TOKEN", "NEURA_BEARER")
DEFAULT_API_ORIGIN = "https://api.neura.abhirupghosh.com"
FILE_PLACEHOLDER = "${EVIDENCE_FILE}"
PENDING_PR_META_KEY = "_pending_github_pr"

_TOKEN_FILE_EXPAND = '"${NEURA_API_TOKEN_FILE:-$HOME/.config/neura/api-token}"'
_TOKEN_RESOLVE = (
    'NEURA_UPLOAD_TOKEN="${NEURA_API_TOKEN:-${NEURA_BEARER:-}}"; '
    'if [ -z "$NEURA_UPLOAD_TOKEN" ]; then '
    f"NEURA_UPLOAD_TOKEN=$(tr -d '\\n' < {_TOKEN_FILE_EXPAND}) || exit 1; fi; "
    '[ -n "$NEURA_UPLOAD_TOKEN" ] || '
    '{ printf "%s\\n" "A Neura API token is required." >&2; exit 1; }; '
)
_API_URL = '"${NEURA_API_ORIGIN:-' + DEFAULT_API_ORIGIN + '}/api/evidence/"'


def presign_curl_command(url: str, headers: dict[str, Any]) -> str:
    """Upload ``$EVIDENCE_FILE`` via PUT with the exact signed headers."""
    parts = ["curl", "-sS", "-f", "--globoff", "-X", "PUT", shlex.quote(url)]
    for key, value in headers.items():
        parts.extend(["-H", shlex.quote(f"{key}: {value}")])
    parts.extend(["--upload-file", f'"{FILE_PLACEHOLDER}"'])
    return " ".join(parts)


def http_upload_curl_command(
    *,
    kind: str,
    filename: str,
    content_type: str,
    repo: str | None = None,
    pr_number: int | None = None,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
) -> str:
    """Return a curl that POSTs the file to ``/api/evidence`` with runtime auth.

    Prefer nonempty ``NEURA_API_TOKEN``, then ``NEURA_BEARER``, then the
    configured token file. The raw secret is never in this string.
    """
    parts = [
        "curl",
        "-sS",
        "-f",
        "-X",
        "POST",
        _API_URL,
        "-H",
        '"Authorization: Bearer $NEURA_UPLOAD_TOKEN"',
        "--form-string",
        shlex.quote(f"kind={kind}"),
        "--form-string",
        shlex.quote(f"filename={filename}"),
        "--form-string",
        shlex.quote(f"content_type={content_type}"),
    ]
    for key, value in (("title", title), ("description", description)):
        if value is not None:
            parts.extend(["--form-string", shlex.quote(f"{key}={value}")])
    if tags is not None:
        parts.extend(["--form-string", shlex.quote(f"tags={','.join(tags)}")])
    if repo and pr_number is not None:
        parts.extend(["--form-string", shlex.quote(f"repo={repo}")])
        parts.extend(["--form-string", shlex.quote(f"pr_number={int(pr_number)}")])
    parts.extend(["-F", r'"file=@\"${NEURA_UPLOAD_FILE}\""'])
    escape_file = (
        r"""NEURA_UPLOAD_FILE=$(printf '%s' "$EVIDENCE_FILE" | sed 's/\\/\\\\/g; s/"/\\"/g'; """
        "printf '.'); NEURA_UPLOAD_FILE=${NEURA_UPLOAD_FILE%.}; "
    )
    return "( " + _TOKEN_RESOLVE + escape_file + " ".join(parts) + " )"


def token_persist_hint() -> dict[str, str]:
    """Document where agents should keep the write token. No secret values."""
    return {
        "token_file": TOKEN_FILE,
        "token_file_mode": "0600",
        "token_file_env": TOKEN_FILE_ENV,
        "token_env": TOKEN_ENV_VARS[0],
        "token_env_aliases": ",".join(TOKEN_ENV_VARS),
        "save_command": (
            "umask 077 && mkdir -p ~/.config/neura && "
            "printf '%s\\n' \"$NEURA_API_TOKEN\" > ~/.config/neura/api-token"
        ),
    }


def large_upload_next_steps(*, evidence_id: str) -> str:
    return (
        f"Set EVIDENCE_FILE to the local path and run curl_command "
        f"(PUTs the exact size_bytes requested, with signed Content-Length and "
        f"Content-Type, to a short-lived storage URL — do not add your Neura "
        f"API token). Then call complete_evidence_upload"
        f"(evidence_id={evidence_id}). For a one-shot HTTP upload "
        f"instead, run http_curl_command which reads the write token "
        f"from {TOKEN_FILE} or ${TOKEN_ENV_VARS[0]}."
    )
