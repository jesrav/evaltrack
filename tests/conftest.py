"""Shared fixtures. Report builders live in `factories.py`, fakes in `fakes.py`."""

import os
from pathlib import Path

import pytest

import evaltrack.report.page as report_module
from evaltrack.exporters import registry

from .fakes import FakeEntryPoint, InstallPlugins
from .report_support import TEMPLATE


@pytest.fixture(autouse=True)
def _clear_evaltrack_env(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Start every test from a clean `EVALTRACK_*` slate.

    Suite-wide rather than per-module. A session that pytester spawns reads the
    real environment, so an exported `EVALTRACK_REMOTE` fails the precedence
    tests and acts on that real store. A test that needs one of these variables
    sets it with monkeypatch.
    """
    for key in list(os.environ):
        if key.startswith("EVALTRACK_"):
            monkeypatch.delenv(key)


@pytest.fixture
def report_template(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the report at a temporary template, so that the tests run without a
    frontend build. The template has its own directory, apart from the files that a test
    writes."""
    path = tmp_path / "report-template" / "report.html"
    path.parent.mkdir()
    path.write_text(TEMPLATE, encoding="utf-8")
    monkeypatch.setattr(report_module, "TEMPLATE_PATH", path)
    return path


@pytest.fixture
def install_plugins(monkeypatch: pytest.MonkeyPatch) -> InstallPlugins:
    """Stand in for the installed exporter plugins."""

    def install(**by_name: object) -> None:
        installed = [FakeEntryPoint(name, loads) for name, loads in by_name.items()]
        monkeypatch.setattr(registry, "_installed_entry_points", lambda: installed)

    return install
