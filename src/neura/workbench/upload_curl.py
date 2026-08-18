"""Shell recipes for large evidence uploads.

MCP tool arguments cannot carry large binaries. Agents POST the file
with curl instead. Two recipes:

* **Presigned R2 POST** — short-lived storage URL. No Neura bearer.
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
_TOKEN_SUBSHELL = f"$(tr -d '\\n' < {_TOKEN_FILE_EXPAND})"
_API_URL = '"${NEURA_API_ORIGIN:-' + DEFAULT_API_ORIGIN + '}/api/evidence/"'


def presign_curl_command(url: str, fields: dict[str, Any]) -> str:
    """Return a curl that POSTs ``$EVIDENCE_FILE`` to a presigned R2 URL.

    Field order is the signed policy first, then ``file=@…`` last — S3/R2
    reject the POST if ``file`` is not the final multipart part.
    """
    parts = ["curl", "-sS", "-f", "-X", "POST", shlex.quote(url)]
    for key, value in fields.items():
        parts.extend(["-F", shlex.quote(f"{key}={value}")])
    parts.extend(["-F", f'file=@"{FILE_PLACEHOLDER}"'])
    return " ".join(parts)


def http_upload_curl_command(
    *,
    kind: str,
    filename: str,
    content_type: str,
    repo: str | None = None,
    pr_number: int | None = None,
    title: str | None = None,
) -> str:
    """Return a curl that POSTs the file to ``/api/evidence`` with a file-backed bearer.

    The Authorization header reads the token from disk (or
    ``$NEURA_API_TOKEN_FILE``). The raw secret is never in this string.
    """
    parts = [
        "curl",
        "-sS",
        "-f",
        "-X",
        "POST",
        _API_URL,
        "-H",
        f'"Authorization: Bearer {_TOKEN_SUBSHELL}"',
        "-F",
        shlex.quote(f"kind={kind}"),
        "-F",
        shlex.quote(f"filename={filename}"),
        "-F",
        shlex.quote(f"content_type={content_type}"),
    ]
    if title:
        parts.extend(["-F", shlex.quote(f"title={title}")])
    if repo and pr_number is not None:
        parts.extend(["-F", shlex.quote(f"repo={repo}")])
        parts.extend(["-F", shlex.quote(f"pr_number={int(pr_number)}")])
    parts.extend(["-F", f'file=@"{FILE_PLACEHOLDER}"'])
    return " ".join(parts)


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
        f"(posts to a short-lived storage URL — do not add your Neura "
        f"API token). Then call complete_evidence_upload"
        f"(evidence_id={evidence_id}). For a one-shot HTTP upload "
        f"instead, run http_curl_command which reads the write token "
        f"from {TOKEN_FILE} or ${TOKEN_ENV_VARS[0]}."
    )
