"""Burst-aware agent attention over file and memory trees.

A *burst* is a cluster of touches to the same locator where each event
is within ``BURST_GAP_SECONDS`` of the previous one. Ten edits in thirty
seconds are one burst. Coming back to the same file later in the session
starts another burst and *does* increase weight.

Uniqueness across sessions amplifies files that show up in many
sessions, not files hammered in one sitting::

    weight = bursts * (1 + log2(sessions))
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

BURST_GAP_SECONDS = 90.0

SpaceKind = Literal["file", "memory"]
NodeKind = Literal["dir", "file"]


@dataclass(frozen=True)
class Touch:
    locator: str
    kind: SpaceKind
    action: str
    occurred_at: datetime
    session_id: str


@dataclass
class LeafStats:
    locator: str
    kind: SpaceKind
    bursts: int
    sessions: int
    weight: float
    reads: int
    edits: int
    injects: int
    writes: int


@dataclass
class SpaceNode:
    name: str
    path: str
    kind: NodeKind
    weight: float = 0.0
    bursts: int = 0
    sessions: int = 0
    reads: int = 0
    edits: int = 0
    injects: int = 0
    writes: int = 0
    children: list[SpaceNode] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "kind": self.kind,
            "weight": round(self.weight, 4),
            "bursts": self.bursts,
            "sessions": self.sessions,
            "reads": self.reads,
            "edits": self.edits,
            "injects": self.injects,
            "writes": self.writes,
            "children": [child.to_dict() for child in self.children],
        }


def count_bursts(times: Sequence[datetime], *, gap_seconds: float = BURST_GAP_SECONDS) -> int:
    """Number of time-separated clusters. Empty input is zero."""
    if not times:
        return 0
    ordered = sorted(times)
    gap = timedelta(seconds=gap_seconds)
    bursts = 1
    last = ordered[0]
    for stamp in ordered[1:]:
        if stamp - last > gap:
            bursts += 1
        last = stamp
    return bursts


def uniqueness_weight(bursts: int, sessions: int) -> float:
    if bursts <= 0:
        return 0.0
    return float(bursts) * (1.0 + math.log2(max(sessions, 1)))


def _action_bucket(action: str) -> str:
    if action in {"edit", "patch", "delete", "rename"}:
        return "edits"
    if action in {"write", "create"}:
        return "writes"
    if action == "inject":
        return "injects"
    return "reads"


def summarize_leaves(
    touches: Iterable[Touch], *, gap_seconds: float = BURST_GAP_SECONDS
) -> list[LeafStats]:
    grouped: dict[tuple[str, str], list[Touch]] = defaultdict(list)
    for touch in touches:
        locator = (touch.locator or "").strip().replace("\\", "/").lstrip("/")
        if not locator:
            continue
        kind: SpaceKind = "memory" if touch.kind == "memory" else "file"
        grouped[(kind, locator)].append(touch)

    leaves: list[LeafStats] = []
    for (kind, locator), rows in grouped.items():
        times = [row.occurred_at for row in rows if row.occurred_at is not None]
        session_ids = {row.session_id for row in rows if row.session_id}
        buckets = {"reads": 0, "edits": 0, "injects": 0, "writes": 0}
        for row in rows:
            buckets[_action_bucket(row.action)] += 1
        bursts = count_bursts(times, gap_seconds=gap_seconds)
        sessions = max(len(session_ids), 1 if bursts else 0)
        leaves.append(
            LeafStats(
                locator=locator,
                kind=kind,  # type: ignore[arg-type]
                bursts=bursts,
                sessions=sessions,
                weight=uniqueness_weight(bursts, sessions),
                reads=buckets["reads"],
                edits=buckets["edits"],
                injects=buckets["injects"],
                writes=buckets["writes"],
            )
        )
    leaves.sort(key=lambda leaf: (-leaf.weight, leaf.locator))
    return leaves


def _insert(root: SpaceNode, locator: str, stats: LeafStats) -> None:
    parts = [part for part in locator.split("/") if part]
    if not parts:
        return
    node = root
    prefix: list[str] = []
    for index, part in enumerate(parts):
        prefix.append(part)
        path = "/".join(prefix)
        is_leaf = index == len(parts) - 1
        child = next((item for item in node.children if item.name == part), None)
        if child is None:
            child = SpaceNode(
                name=part,
                path=path,
                kind="file" if is_leaf else "dir",
            )
            node.children.append(child)
        if is_leaf:
            child.kind = "file"
            child.weight = stats.weight
            child.bursts = stats.bursts
            child.sessions = stats.sessions
            child.reads = stats.reads
            child.edits = stats.edits
            child.injects = stats.injects
            child.writes = stats.writes
        node = child


def _rollup(node: SpaceNode) -> None:
    if node.kind == "file" and not node.children:
        return
    for child in node.children:
        _rollup(child)
    node.weight = sum(child.weight for child in node.children)
    node.bursts = sum(child.bursts for child in node.children)
    node.sessions = max((child.sessions for child in node.children), default=0)
    node.reads = sum(child.reads for child in node.children)
    node.edits = sum(child.edits for child in node.children)
    node.injects = sum(child.injects for child in node.children)
    node.writes = sum(child.writes for child in node.children)
    node.children.sort(key=lambda child: (-child.weight, child.name))


def build_space(touches: Iterable[Touch]) -> dict[str, Any]:
    """Return twin forests: codebase files and harness memory."""
    leaves = summarize_leaves(touches)
    code = SpaceNode(name="code", path="", kind="dir")
    memory = SpaceNode(name="memory", path="", kind="dir")
    for leaf in leaves:
        target = memory if leaf.kind == "memory" else code
        _insert(target, leaf.locator, leaf)
    _rollup(code)
    _rollup(memory)
    return {
        "burst_gap_seconds": BURST_GAP_SECONDS,
        "files": sum(1 for leaf in leaves if leaf.kind == "file"),
        "memory_files": sum(1 for leaf in leaves if leaf.kind == "memory"),
        "code": code.to_dict(),
        "memory": memory.to_dict(),
    }


def touches_from_rows(rows: Iterable[dict[str, Any]]) -> list[Touch]:
    out: list[Touch] = []
    for row in rows:
        locator = str(row.get("locator") or row.get("path_rel") or "")
        occurred = row.get("occurred_at")
        if not locator or occurred is None:
            continue
        kind: SpaceKind = "memory" if row.get("kind") == "memory" else "file"
        out.append(
            Touch(
                locator=locator,
                kind=kind,
                action=str(row.get("action") or row.get("access") or "read"),
                occurred_at=occurred,
                session_id=str(row.get("session_id") or ""),
            )
        )
    return out
