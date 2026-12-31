"""The layering ARCHITECTURE.md states, checked against the real imports.

Only what runs counts: a `TYPE_CHECKING` import is how a module names a type it
must not depend on. An import inside a function does run, so it counts.

`test_app_api.py` holds the stricter rule for `app_api`.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import petkit_local

ROOT = Path(petkit_local.__file__).parent


def _names_type_checking(test: ast.expr) -> bool:
    return any(getattr(node, "id", getattr(node, "attr", None)) == "TYPE_CHECKING"
               for node in ast.walk(test))


def _running(node: ast.AST) -> Iterator[ast.AST]:
    """Every node below `node` except the body of an `if TYPE_CHECKING:`."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and _names_type_checking(child.test):
            for other in child.orelse:
                yield other
                yield from _running(other)
            continue
        yield child
        yield from _running(child)


def _imported_packages(source: str) -> set[str]:
    """The `petkit_local` sub-packages (or top-level modules) `source` imports."""
    found = set()
    for node in _running(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules = [node.module]
            if node.module == "petkit_local":
                modules = [f"petkit_local.{alias.name}" for alias in node.names]
        else:
            continue
        for module in modules:
            parts = module.split(".")
            if parts[0] == "petkit_local" and len(parts) > 1:
                found.add(parts[1])
    return found


def _edges() -> dict[tuple[str, str], list[str]]:
    """`{(importer, imported): [files]}` between the top-level packages."""
    edges: dict[tuple[str, str], list[str]] = {}
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT)
        importer = rel.parts[0].removesuffix(".py")
        for imported in _imported_packages(path.read_text(encoding="utf-8")) - {importer}:
            edges.setdefault((importer, imported), []).append(rel.as_posix())
    return edges


def test_only_main_imports_the_panel():
    """The device API and the bridge must run without a panel to import."""
    offenders = {importer: files for (importer, imported), files in _edges().items()
                 if imported == "web" and importer not in ("main", "__main__")}
    assert offenders == {}


def test_devices_depends_only_on_events_and_utils():
    """It does not know Home Assistant, or any transport, exists."""
    offenders = {imported: files for (importer, imported), files in _edges().items()
                 if importer == "devices" and imported not in ("events", "utils")}
    assert offenders == {}


def test_utils_depends_on_nothing():
    offenders = {imported: files for (importer, imported), files in _edges().items()
                 if importer == "utils"}
    assert offenders == {}


def test_the_reader_sees_what_runs_and_only_that():
    """These tests are worth nothing if the reader above misses an import."""
    source = """
from typing import TYPE_CHECKING
import petkit_local.media.sounds
from petkit_local import ha
if TYPE_CHECKING:
    from petkit_local.web.hub import EventHub
else:
    from petkit_local.ai import pets

def late():
    from petkit_local.http.server import create_app
"""
    assert _imported_packages(source) == {"media", "ha", "ai", "http"}
    assert ("web", "http") in _edges(), "the package is where it is expected"
