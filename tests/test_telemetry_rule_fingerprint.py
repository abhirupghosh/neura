"""Unit tests for :mod:`neura.telemetry.rule_fingerprint`."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

from neura.telemetry.rule_fingerprint import canonical_source, fingerprint

_BASE = '''"""Module docstring."""

import re

PATTERN = re.compile(r"secret")


def keep(value):
    """Docstring."""
    # a comment
    return len(value) > 6
'''


def _load(tmp_path: Path, name: str, source: str) -> ModuleType:
    path = tmp_path / f"{name}.py"
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


def test_docstrings_comments_and_formatting_do_not_count(tmp_path: Path) -> None:
    base = _load(tmp_path, "fp_base", _BASE)
    edited = _load(
        tmp_path,
        "fp_docs",
        _BASE.replace('"""Docstring."""', '"""Another docstring."""\n    "and a note"')
        .replace("# a comment", "# another comment")
        .replace("len(value) > 6", "len( value )>6"),
    )
    assert fingerprint(base) == fingerprint(edited)


def test_decision_logic_counts(tmp_path: Path) -> None:
    base = _load(tmp_path, "fp_base2", _BASE)
    threshold = _load(tmp_path, "fp_threshold", _BASE.replace("> 6", ">= 6"))
    pattern = _load(tmp_path, "fp_pattern", _BASE.replace('r"secret"', 'r"secrets?"'))
    assert len({fingerprint(m) for m in (base, threshold, pattern)}) == 3


def test_functions_patterns_and_values(tmp_path: Path) -> None:
    module = _load(tmp_path, "fp_fn", _BASE)
    assert "Docstring" not in canonical_source(module.keep)
    assert fingerprint(module.keep) != fingerprint(module)
    assert fingerprint(re.compile("a")) != fingerprint(re.compile("a", re.I))
    assert fingerprint(frozenset({"b", "a"})) == fingerprint(frozenset({"a", "b"}))
    assert fingerprint(("a", "b")) != fingerprint(("b", "a"))
