"""Architecture guard: ``cast/`` stays a strict five-layer DAG and ``interfaces/admin`` stays a thin surface.

Every import is read with ``ast`` (top level, ``TYPE_CHECKING`` blocks and function bodies, relative
imports resolved), so a lazy import cannot slip an upward or cyclic dependency past the guard.
"""

from __future__ import annotations

import ast
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from types import MappingProxyType

import allure

pytestmark = [allure.epic("Engine & LLM Infrastructure"), allure.feature("Cast layer architecture")]

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CAST_DIR = _REPO_ROOT / "cast"
_ADMIN_DIR = _REPO_ROOT / "interfaces" / "admin"
_LAYERS = MappingProxyType({"schemas": 0, "scene": 1, "npc": 2, "performers": 3, "director": 4})
_LEAF_MODULE = "cast._reliability_metrics"
_ROOT_FILES = frozenset(("__init__.py", "_reliability_metrics.py"))
_ADMIN_FORBIDDEN_PREFIXES = ("interfaces.web.routes", "cast.performers", "cast.director")


def _module_name(path: Path) -> str:
    parts = path.relative_to(_REPO_ROOT).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _package_of(path: Path) -> str:
    module = _module_name(path)
    return module if path.name == "__init__.py" else module.rpartition(".")[0]


def _from_base(package: str, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    anchor = package.split(".")[: len(package.split(".")) - node.level + 1]
    return ".".join([*anchor, node.module] if node.module else anchor)


def _imported_names(source: str, package: str) -> set[str]:
    """Return every dotted name a module imports anywhere in its body; ``from a import b`` yields ``a`` and ``a.b``."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _from_base(package, node)
            found.add(base)
            found.update("{0}.{1}".format(base, alias.name) for alias in node.names)
    return found


def _file_imports(path: Path) -> set[str]:
    return _imported_names(path.read_text(encoding="utf-8"), _package_of(path))


def _cast_graph() -> dict[str, set[str]]:
    """Map each ``cast`` module to the ``cast`` modules it imports (the root package itself is not a target)."""
    paths = sorted(_CAST_DIR.rglob("*.py"))
    modules = {_module_name(path) for path in paths} - {"cast"}
    return {_module_name(path): _file_imports(path) & modules for path in paths}


def _layer(module: str) -> int:
    return _LAYERS[module.split(".")[1]]


@allure.story("Import parser")
class TestImportParser:
    @allure.title("The parser sees TYPE_CHECKING, function-level and relative imports")
    def test_parser_sees_every_import_form(self) -> None:
        source = "\n".join(
            (
                "from typing import TYPE_CHECKING",
                "if TYPE_CHECKING:",
                "    from cast.director import stage",
                "def lazy():",
                "    import cast.performers.narrator",
                "    from ..scene import log",
                "    from . import dice",
            ),
        )

        names = _imported_names(source, "cast.npc")

        assert {"cast.director.stage", "cast.performers.narrator", "cast.scene.log", "cast.npc.dice"} <= names


@allure.story("Cast layer DAG")
class TestCastLayers:
    @allure.title("cast/ root holds only __init__.py, _reliability_metrics.py and the five layer packages")
    def test_cast_root_has_no_flat_modules(self) -> None:
        root_files = {path.name for path in _CAST_DIR.glob("*.py")}
        packages = {path.parent.name for path in _CAST_DIR.glob("*/__init__.py")}

        assert root_files == _ROOT_FILES
        assert packages == set(_LAYERS)

    @allure.title("cast root modules (_reliability_metrics, the package __init__) import nothing from cast")
    def test_root_modules_import_nothing_from_cast(self) -> None:
        graph = _cast_graph()

        assert graph[_LEAF_MODULE] == set()
        assert graph["cast"] == set()

    @allure.title("Every intra-cast import points to the same or a lower layer")
    def test_imports_only_go_down_the_layers(self) -> None:
        upward = [
            "{0} -> {1}".format(src, dst)
            for src, targets in _cast_graph().items()
            if src not in {"cast", _LEAF_MODULE}
            for dst in targets
            if dst != _LEAF_MODULE and _layer(dst) > _layer(src)
        ]

        assert not upward, "upward cast imports (order {0}):\n{1}".format(dict(_LAYERS), "\n".join(sorted(upward)))

    @allure.title("cast modules import each other without any cycle")
    def test_no_import_cycles(self) -> None:
        try:
            TopologicalSorter(_cast_graph()).prepare()
        except CycleError as exc:
            raise AssertionError("cast import cycle: {0}".format(" -> ".join(exc.args[1]))) from exc


@allure.story("Admin interface boundary")
class TestAdminBoundary:
    @allure.title("interfaces/admin does not import web routes, performers or the Director")
    def test_admin_imports_stay_in_bounds(self) -> None:
        leaks = [
            "{0}: {1}".format(path.name, name)
            for path in sorted(_ADMIN_DIR.glob("*.py"))
            for name in _file_imports(path)
            if name.startswith(_ADMIN_FORBIDDEN_PREFIXES)
        ]

        assert not leaks, "interfaces/admin boundary leaks:\n{0}".format("\n".join(sorted(leaks)))
