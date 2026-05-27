"""Per-process registry of :class:`AutomationKind` subclasses.

Per ADR-0020 §2: a kind registers itself at import-time via the
``@register`` decorator. The runner resolves ``(kind_name, kind_version)``
to the class at execution time. ``kinds/__init__.py`` imports each kind
module explicitly so registration fires when the FastAPI app or the
arq worker boots — relying on side-effecting glob imports would be
fragile.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from neura.automations.base import AutomationKind

KIND_REGISTRY: dict[tuple[str, int], type[AutomationKind]] = {}


def register(kind: type[AutomationKind]) -> type[AutomationKind]:
    """Register an :class:`AutomationKind` subclass.

    Raises :class:`ValueError` on duplicate ``(name, version)`` so the
    boot-time error is loud (a silent collision would mean one of two
    kinds gets routed to depending on import order — impossible to
    debug). Re-registration of the same class object is treated as a
    no-op: hot-reloading test fixtures import kinds modules twice and
    we don't want that to crash.
    """
    key = (kind.name, kind.version)
    existing = KIND_REGISTRY.get(key)
    if existing is not None and existing is not kind:
        raise ValueError(f"Duplicate AutomationKind registration: {key}")
    KIND_REGISTRY[key] = kind
    return kind


def resolve(name: str, version: int) -> type[AutomationKind]:
    """Return the :class:`AutomationKind` class for ``(name, version)``.

    Raises :class:`KeyError` if the pair is not registered. The runner
    catches this and marks the run ``failed`` with a structured error
    so an admin who hand-rolled a row with an unknown kind doesn't
    silently sit in ``queued``.
    """
    try:
        return KIND_REGISTRY[(name, version)]
    except KeyError as exc:
        raise KeyError(f"No AutomationKind registered for {(name, version)!r}") from exc


def list_kinds() -> list[tuple[str, int]]:
    """Return all registered ``(name, version)`` keys, deterministic order."""
    return sorted(KIND_REGISTRY.keys())
