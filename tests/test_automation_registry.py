"""Tests for :mod:`neura.automations.registry`.

Covers the boot-time `(name, version)` registration contract documented
in ADR-0020 §2 and ``src/neura/automations/registry.py``.
"""

from __future__ import annotations

from typing import ClassVar

import pytest
from pydantic import BaseModel

from neura.automations.base import AutomationKind, BriefBlock
from neura.automations.registry import KIND_REGISTRY, list_kinds, register, resolve
from neura.automations.types import Brief, RunContext


class _DummyInputs(BaseModel):
    pass


def _make_kind_class(*, name: str, version: int) -> type[AutomationKind]:
    """Build a fresh ``AutomationKind`` subclass with the given name/version.

    Each call returns a brand-new class object — important for the
    "different class with same key collides" test.
    """

    class _Kind(AutomationKind):
        inputs_schema: ClassVar[type[BaseModel]] = _DummyInputs
        block_types: ClassVar[list[type[BriefBlock]]] = []

        async def run(self, ctx: RunContext) -> Brief:  # pragma: no cover - never invoked
            return Brief(blocks=[])

    _Kind.name = name  # type: ignore[misc]
    _Kind.version = version  # type: ignore[misc]
    return _Kind


@pytest.fixture
def _cleanup_registry():
    """Snapshot KIND_REGISTRY and restore it after the test runs.

    Per the Wave 2 author's notes: ``KIND_REGISTRY`` is module-global so
    we must clean up any keys we add to keep the suite hermetic.
    """
    before = dict(KIND_REGISTRY)
    added: list[tuple[str, int]] = []
    yield added
    for key in added:
        KIND_REGISTRY.pop(key, None)
    # Restore anything the test accidentally trampled.
    for key, cls in before.items():
        KIND_REGISTRY.setdefault(key, cls)


class TestRegister:
    def test_register_and_resolve_roundtrip(self, _cleanup_registry) -> None:
        kind = _make_kind_class(name="testkind_reg_a", version=1)
        _cleanup_registry.append(("testkind_reg_a", 1))

        register(kind)

        resolved = resolve("testkind_reg_a", 1)
        assert resolved is kind

    def test_same_class_reregistration_is_noop(self, _cleanup_registry) -> None:
        kind = _make_kind_class(name="testkind_reg_b", version=1)
        _cleanup_registry.append(("testkind_reg_b", 1))

        register(kind)
        # Second decoration of the same class object must NOT raise.
        again = register(kind)
        assert again is kind
        assert resolve("testkind_reg_b", 1) is kind

    def test_duplicate_key_different_class_raises(self, _cleanup_registry) -> None:
        kind_a = _make_kind_class(name="testkind_reg_c", version=1)
        kind_b = _make_kind_class(name="testkind_reg_c", version=1)
        _cleanup_registry.append(("testkind_reg_c", 1))

        register(kind_a)
        with pytest.raises(ValueError, match="Duplicate AutomationKind"):
            register(kind_b)

    def test_register_returns_class_for_decorator_usage(self, _cleanup_registry) -> None:
        kind = _make_kind_class(name="testkind_reg_d", version=1)
        _cleanup_registry.append(("testkind_reg_d", 1))
        returned = register(kind)
        assert returned is kind


class TestResolve:
    def test_resolve_missing_key_raises_key_error(self) -> None:
        with pytest.raises(KeyError, match="No AutomationKind registered"):
            resolve("does_not_exist_kind_xyz", 999)

    def test_versions_coexist_independently(self, _cleanup_registry) -> None:
        v1 = _make_kind_class(name="testkind_reg_multi", version=1)
        v2 = _make_kind_class(name="testkind_reg_multi", version=2)
        _cleanup_registry.append(("testkind_reg_multi", 1))
        _cleanup_registry.append(("testkind_reg_multi", 2))

        register(v1)
        register(v2)

        assert resolve("testkind_reg_multi", 1) is v1
        assert resolve("testkind_reg_multi", 2) is v2

    def test_version_typed_as_int_keys(self, _cleanup_registry) -> None:
        kind = _make_kind_class(name="testkind_reg_int", version=7)
        _cleanup_registry.append(("testkind_reg_int", 7))
        register(kind)

        # Resolving by the same int works.
        assert resolve("testkind_reg_int", 7) is kind


class TestListKinds:
    def test_returns_deterministic_sorted_order(self, _cleanup_registry) -> None:
        a = _make_kind_class(name="testkind_list_a", version=2)
        b = _make_kind_class(name="testkind_list_a", version=1)
        c = _make_kind_class(name="testkind_list_b", version=1)
        for key in (("testkind_list_a", 2), ("testkind_list_a", 1), ("testkind_list_b", 1)):
            _cleanup_registry.append(key)
        register(a)
        register(b)
        register(c)

        all_keys = list_kinds()
        # Our three keys should appear, sorted.
        ours = [k for k in all_keys if k[0].startswith("testkind_list_")]
        assert ours == [
            ("testkind_list_a", 1),
            ("testkind_list_a", 2),
            ("testkind_list_b", 1),
        ]
