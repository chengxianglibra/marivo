"""Import-time boundaries and lazy resolution of Marivo's public packages."""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

import pytest

import marivo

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
