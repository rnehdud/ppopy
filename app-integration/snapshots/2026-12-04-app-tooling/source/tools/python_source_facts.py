"""Immutable syntax facts for exact, freshly read local Python source.

Only parsing is cached. Every caller still reads the current file; the full
source text and filename form the bounded cache key. Approval, source hashes,
catalogs, auth, consent and database records are never cached here. This is
static overapproximation, not loaded-code or deployment attestation.
"""
from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple


class PythonSourceFacts(NamedTuple):
    imports: tuple[str, ...]
    from_imports: tuple[tuple[str, int, tuple[str, ...]], ...]
    literal_config_loads: tuple[str, ...]


@lru_cache(maxsize=128)
def _syntax_facts(source: str, filename: str) -> PythonSourceFacts:
    tree = ast.parse(source, filename=filename)
    imports = []
    from_imports = []
    configs = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            from_imports.append((node.module or "", node.level,
                                 tuple(alias.name for alias in node.names)))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id == "load" and node.args
              and isinstance(node.args[0], ast.Constant)
              and isinstance(node.args[0].value, str)):
            configs.add(node.args[0].value)
    return PythonSourceFacts(tuple(imports), tuple(from_imports), tuple(sorted(configs)))


def python_source_facts(path: Path) -> PythonSourceFacts:
    # No mtime/size shortcut: same-size edits and unreadable files must surface.
    return _syntax_facts(path.read_text(), str(path))
