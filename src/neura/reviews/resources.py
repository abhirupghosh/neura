"""Process headroom of the review worker's container (2026-11-20 outage).

The worker ran out of process slots: every ``fork()`` failed with EAGAIN and each review died at
its first ``git fetch``, for hours, until a restart. :func:`snapshot` reads what the kernel
reports (processes, zombies, this process's threads, the cgroup ``pids`` limit and
``RLIMIT_NPROC``) so the worker can log it and drain before the limit; :func:`is_exhaustion`
recognises a failure that came from that limit, so the job is retried by a fresh worker instead
of failing. Linux only; every field is None where the kernel does not say.
"""

from __future__ import annotations

import errno
import os
import resource
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

PROC = Path("/proc")
CGROUP_PIDS = (
    (Path("/sys/fs/cgroup/pids.current"), Path("/sys/fs/cgroup/pids.max")),
    (Path("/sys/fs/cgroup/pids/pids.current"), Path("/sys/fs/cgroup/pids/pids.max")),
)

# Drain once this share of the tightest limit is used: running jobs finish, then a restart.
PRESSURE_RATIO = 0.8
# Zombies are reaped by the container's init; this many means nothing is reaping them.
ZOMBIE_LIMIT = 200

# Fork and thread-start failures only. Memory errors are left out: one job's large repo can
# exhaust memory every time, and a restart would not help it.
_MARKERS = (
    "cannot fork",
    "resource temporarily unavailable",
    "can't start new thread",
)


@dataclass(frozen=True)
class Snapshot:
    processes: int | None
    zombies: int | None
    threads: int | None
    pids_current: int | None
    pids_max: int | None
    nproc_limit: int | None

    def limit(self) -> tuple[int, int] | None:
        """(used, limit) for the tightest known limit, or None when none is known."""
        pairs = []
        if self.pids_current is not None and self.pids_max:
            pairs.append((self.pids_current, self.pids_max))
        if self.processes is not None and self.threads is not None and self.nproc_limit:
            # RLIMIT_NPROC counts every thread of the user; the worker's threads dominate.
            pairs.append((max(self.processes, self.threads), self.nproc_limit))
        return max(pairs, key=lambda p: p[0] / p[1]) if pairs else None

    def pressure(self) -> str | None:
        """Why the worker should drain now, or None."""
        if self.zombies is not None and self.zombies >= ZOMBIE_LIMIT:
            return "zombies"
        tight = self.limit()
        if tight is not None and tight[0] >= PRESSURE_RATIO * tight[1]:
            return "process_limit"
        return None

    def fields(self) -> dict[str, int | None]:
        return asdict(self)


def _read_int(path: Path) -> int | None:
    try:
        text = path.read_text().strip()
    except OSError:
        return None
    return int(text) if text.isdigit() else None


def _proc_counts(proc: Path) -> tuple[int | None, int | None]:
    try:
        pids = [p for p in proc.iterdir() if p.name.isdigit()]
    except OSError:
        return None, None
    zombies = 0
    for p in pids:
        try:
            stat = (p / "stat").read_text()
        except OSError:
            continue
        # "pid (comm) S ...": the state follows the last ')' (comm may contain spaces).
        if stat[stat.rfind(")") + 2 : stat.rfind(")") + 3] == "Z":
            zombies += 1
    return len(pids), zombies


def _threads(proc: Path) -> int | None:
    try:
        for line in (proc / "self" / "status").read_text().splitlines():
            if line.startswith("Threads:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None
    return None


def _nproc() -> int | None:
    try:
        soft, _hard = resource.getrlimit(resource.RLIMIT_NPROC)
    except (OSError, ValueError):
        return None
    return None if soft == resource.RLIM_INFINITY or soft <= 0 else soft


def snapshot(proc: Path = PROC, cgroups: tuple[tuple[Path, Path], ...] = CGROUP_PIDS) -> Snapshot:
    processes, zombies = _proc_counts(proc)
    current = limit = None
    for cur_path, max_path in cgroups:
        current = _read_int(cur_path)
        if current is not None:
            limit = _read_int(max_path)  # "max" (no limit) reads as None
            break
    return Snapshot(
        processes=processes,
        zombies=zombies,
        threads=_threads(proc),
        pids_current=current,
        pids_max=limit,
        nproc_limit=_nproc() if os.name == "posix" else None,
    )


def is_exhaustion(exc: BaseException) -> bool:
    """True when ``exc`` (or anything in its cause/context chain) is a failure to fork or to
    start a thread, the signature of a container out of process slots."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, OSError) and cur.errno == errno.EAGAIN:
            return True
        text = str(cur)
        if isinstance(cur, subprocess.CalledProcessError) and cur.stderr:
            err = cur.stderr
            text += " " + (err.decode("utf-8", "replace") if isinstance(err, bytes) else str(err))
        lowered = text.lower()
        if any(m in lowered for m in _MARKERS):
            return True
        cur = cur.__cause__ or cur.__context__
    return False
