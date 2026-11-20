"""Child processes of the review worker: bounded, reaped, and readable when they fail.

``subprocess.run(timeout=...)`` kills only the direct child. ``git fetch`` forks
``git-remote-https`` and ``index-pack``; the packer forks git too. A killed parent leaves those
behind, reparented to the container's init, where they hold process slots until the container
hits its limit and every fork fails (2026-11-20: ``cannot fork() for remote-https``).
:func:`run` starts each command in its own session and kills the whole group on a timeout or an
interrupted wait, so nothing outlives the call.

:class:`ProcessFailed` is a :class:`subprocess.CalledProcessError` (existing ``except`` clauses
keep working) whose message carries the tail of stderr with credentials redacted, so a failure
names its cause in the log instead of only an exit status.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

STDERR_TAIL = 600

_SECRETS = (
    re.compile(r"(gh[opsu]_|github_pat_)[A-Za-z0-9_]{8,}"),
    re.compile(r"(?i)(x-access-token:|bearer\s+|token[=:]\s*)[^\s@'\"]+"),
    re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"),
)


def redact(text: str) -> str:
    """``text`` with GitHub tokens, bearer values and URL credentials replaced."""
    text = _SECRETS[0].sub(r"\1***", text)
    text = _SECRETS[1].sub(r"\1***", text)
    return _SECRETS[2].sub(r"\1***@", text)


def stderr_tail(stderr: bytes | str | None, limit: int = STDERR_TAIL) -> str:
    if not stderr:
        return ""
    text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else stderr
    return redact(text.strip())[-limit:]


class ProcessFailed(subprocess.CalledProcessError):
    """A non-zero exit whose ``str()`` includes the redacted stderr tail."""

    def __str__(self) -> str:
        argv = self.cmd if isinstance(self.cmd, (list, tuple)) else [str(self.cmd)]
        head = redact(" ".join(str(a) for a in argv[:3]))[:200]
        tail = stderr_tail(self.stderr)
        return f"{head} exited {self.returncode}" + (f": {tail}" if tail else "")


def _kill_group(proc: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.kill()


def run(
    argv: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Run ``argv`` capturing output; on timeout or interruption kill its whole process group.

    Raises :class:`ProcessFailed` on a non-zero exit when ``check`` is set and
    :class:`subprocess.TimeoutExpired` on a timeout, after the group is gone and reaped.
    """
    proc = subprocess.Popen(  # noqa: S603 - callers pass fixed argv
        list(argv),
        cwd=cwd,
        env=dict(env) if env is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except BaseException:
        # The leader is not reaped yet, so its pid (the group id) cannot have been reused.
        _kill_group(proc)
        proc.communicate()
        raise
    if check and proc.returncode:
        raise ProcessFailed(proc.returncode, list(argv), out, err)
    return subprocess.CompletedProcess(list(argv), proc.returncode, out, err)
