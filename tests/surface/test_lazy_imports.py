"""Import-time boundaries and lazy resolution of Marivo's public packages."""

from __future__ import annotations

import ast
import importlib
import json
import os
import pkgutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

import marivo
import marivo.datasource as md
import marivo.ontology as mo
import marivo.semantic as ms
from marivo._kernel.symbolic import symbol_factory
from marivo.datasource.credentials.inputs import env
from marivo.datasource.store.builders import duckdb
from marivo.ontology.catalog import load as ontology_load
from marivo.semantic import errors as errors_module
from marivo.semantic._versions import versions
from marivo.semantic.catalog_load import load
from marivo.semantic.errors import SemanticExpressionError

PUBLIC_PACKAGES = ("marivo.datasource", "marivo.semantic", "marivo.analysis", "marivo.ontology")


@pytest.mark.parametrize("package_name", PUBLIC_PACKAGES)
def test_public_names_do_not_collide_with_submodules(package_name: str) -> None:
    package = importlib.import_module(package_name)
    submodules = {info.name for info in pkgutil.iter_modules(package.__path__)}
    collisions = sorted(
        name
        for name in package.__all__
        if name in submodules and not isinstance(getattr(package, name), ModuleType)
    )
    assert collisions == []


def test_versions_help_target_resolves(capsys: pytest.CaptureFixture[str]) -> None:
    marivo.help("semantic.versions")
    assert "versions" in capsys.readouterr().out


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_ROOTS = (
    "marivo.datasource.engines",
    "marivo.datasource.runtime",
    "marivo.datasource.inspection",
    "marivo.datasource.store",
    "marivo.datasource.runtime_spi",
    "ibis",
    "pandas",
    "pyarrow",
    "sqlglot",
    "numpy",
)
LAZY_PACKAGES = ["marivo.datasource", "marivo.semantic", "marivo.analysis", "marivo.ontology"]


def _modules_after(code: str) -> set[str]:
    """Run code in a fresh interpreter from this checkout and return its loaded modules."""
    script = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(PROJECT_ROOT)!r})\n"
        f"{code}\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=PROJECT_ROOT,
        env={**os.environ, "MARIVO_TELEMETRY": "off"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    loaded = json.loads(result.stdout.splitlines()[-1])
    assert isinstance(loaded, list)
    return {str(name) for name in loaded}


def _runtime_modules(loaded: set[str]) -> list[str]:
    return sorted(
        name
        for name in loaded
        if any(name == root or name.startswith(root + ".") for root in RUNTIME_ROOTS)
    )


def _module_level_statements(node: ast.stmt) -> list[ast.stmt]:
    """Return a TYPE_CHECKING block's statements, or the statement itself."""
    if (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "TYPE_CHECKING"
    ):
        return node.body
    return [node]


def _statically_declared_names(package_name: str) -> set[str]:
    """Names a type checker sees: redundant-alias imports and public top-level functions."""
    path = PROJECT_ROOT / package_name.replace(".", "/") / "__init__.py"
    names: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        for statement in _module_level_statements(node):
            if isinstance(statement, ast.ImportFrom):
                names.update(alias.name for alias in statement.names if alias.asname == alias.name)
            elif isinstance(statement, ast.FunctionDef) and not statement.name.startswith("_"):
                names.add(statement.name)
    return names


@pytest.mark.parametrize("package_name", LAZY_PACKAGES)
def test_static_declarations_match_public_names(package_name: str) -> None:
    package = importlib.import_module(package_name)
    retired = set(getattr(package, "_RETIRED_EXPORTS", ()))
    assert _statically_declared_names(package_name) == set(package.__all__) | retired


@pytest.mark.parametrize(
    "statement",
    [
        "import marivo.datasource",
        "import marivo.datasource.spi",
        "from marivo.datasource import credentials",
    ],
)
def test_datasource_declaration_imports_skip_runtime(statement: str) -> None:
    loaded = _modules_after(statement)
    assert _runtime_modules(loaded) == []
    assert "marivo.datasource._public" not in loaded


def test_unknown_datasource_attribute_fails_without_loading_public() -> None:
    loaded = _modules_after(
        "import marivo.datasource as md\n"
        "try:\n"
        "    md.duckdbb\n"
        "except AttributeError as error:\n"
        "    assert \"'marivo.datasource'\" in str(error) and \"'duckdbb'\" in str(error), error\n"
        "else:\n"
        "    raise SystemExit('expected AttributeError')"
    )
    assert "marivo.datasource._public" not in loaded


def test_datasource_public_names_resolve_to_defining_objects() -> None:
    assert md.duckdb is duckdb
    assert md.env is env
    assert sorted(md.__all__) == dir(md)


@pytest.mark.parametrize(
    "statement",
    [
        "import marivo.semantic",
        "import marivo.semantic.errors",
        "import marivo.semantic.typing",
        "from marivo.semantic import errors",
    ],
)
def test_semantic_declaration_imports_skip_runtime(statement: str) -> None:
    loaded = _modules_after(statement)
    assert _runtime_modules(loaded) == []
    assert "marivo.semantic._public" not in loaded


def test_unknown_semantic_attribute_fails_without_loading_public() -> None:
    loaded = _modules_after(
        "import marivo.semantic as ms\n"
        "try:\n"
        "    ms.lod\n"
        "except AttributeError as error:\n"
        "    assert \"'marivo.semantic'\" in str(error) and \"'lod'\" in str(error), error\n"
        "else:\n"
        "    raise SystemExit('expected AttributeError')"
    )
    assert "marivo.semantic._public" not in loaded


def test_semantic_star_import_binds_every_public_name() -> None:
    _modules_after(
        "import marivo.semantic as ms\n"
        "namespace = {}\n"
        "exec('from marivo.semantic import *', namespace)\n"
        "missing = sorted(set(ms.__all__) - set(namespace))\n"
        "assert missing == [], missing"
    )


def test_concurrent_first_access_returns_one_object() -> None:
    _modules_after(
        "import threading\n"
        "import marivo.semantic as ms\n"
        "results, errors = [], []\n"
        "def read():\n"
        "    try:\n"
        "        results.append(ms.load)\n"
        "    except BaseException as error:\n"
        "        errors.append(repr(error))\n"
        "threads = [threading.Thread(target=read) for _ in range(8)]\n"
        "[thread.start() for thread in threads]\n"
        "[thread.join() for thread in threads]\n"
        "assert errors == [], errors\n"
        "assert len(results) == 8 and len({id(value) for value in results}) == 1"
    )


def test_semantic_public_names_resolve_to_defining_objects() -> None:
    assert ms.load is load
    assert ms.versions is versions
    assert ms.ref is symbol_factory
    assert ms.errors is errors_module
    assert sorted(ms.__all__) == dir(ms)


def test_retired_semantic_stubs_stay_reachable_outside_all() -> None:
    assert "aggregate" not in ms.__all__
    with pytest.raises(SemanticExpressionError, match="retired declaration factory"):
        ms.aggregate()


@pytest.mark.parametrize("statement", ["import marivo.ontology", "import marivo.ontology.errors"])
def test_ontology_declaration_imports_skip_runtime(statement: str) -> None:
    loaded = _modules_after(statement)
    assert _runtime_modules(loaded) == []
    assert "marivo.ontology._public" not in loaded
    assert "marivo.semantic._public" not in loaded


def test_ontology_public_names_resolve_to_defining_objects() -> None:
    assert mo.load is ontology_load
    assert sorted(mo.__all__) == dir(mo)
