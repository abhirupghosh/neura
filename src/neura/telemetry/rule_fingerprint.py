"""Fingerprints of the code that decides what derived telemetry text holds.

Stored projections (the L1 session text) are only as good as the rules that
produced them, so each rule set carries a version that is part of the stored
rows' ``rule_version``, and a test pins the version to a fingerprint of the
rules. A hand-listed set of regex strings misses edits to the decision
functions around them; hashing the code itself does not.

:func:`fingerprint` hashes the canonical source of modules and functions —
parsed, stripped of docstrings and other bare string statements, and
re-rendered with :func:`ast.unparse` — so comments, docstrings and formatting
can change freely while any change to what the code does moves the hash.
Values (tuples of prefixes, compiled patterns) hash by their ``repr``.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import re
import textwrap
from types import FunctionType, ModuleType
from typing import Any


def _strip_docstrings(tree: ast.AST) -> ast.AST:
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            continue
        kept = [
            stmt
            for stmt in body
            if not (
                isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
            )
        ]
        if len(kept) != len(body):
            node.body = kept or [ast.Pass()]  # type: ignore[attr-defined]
    return tree


def canonical_source(obj: ModuleType | FunctionType | type) -> str:
    """``obj``'s source with comments, docstrings and formatting normalised away."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(obj)))
    return ast.unparse(_strip_docstrings(tree))


def _part(value: Any) -> str:
    if isinstance(value, ModuleType | FunctionType | type):
        return canonical_source(value)
    if isinstance(value, re.Pattern):
        return f"re:{value.flags}:{value.pattern}"
    if isinstance(value, frozenset | set):
        return repr(sorted(value))
    return repr(value)


def fingerprint(*parts: Any) -> str:
    """A short, stable hash of ``parts`` (modules, functions, patterns, values)."""
    return hashlib.sha256("\x00".join(_part(p) for p in parts).encode()).hexdigest()[:16]
