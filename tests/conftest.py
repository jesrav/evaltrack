"""Shared fixtures. Report builders live in `factories.py`, fakes in `fakes.py`."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

import evaltrack.report.page as report_module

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


@pytest.fixture(scope="session")
def mlflow_tracking_uri(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The tracking URI of a real MLflow over one sqlite file, with no server.

    One per session, because creating the database takes about a second. A test
    keeps to itself by writing to an experiment of its own.

    A sqlite store puts artifacts in `./mlruns` under the working directory
    unless this variable names another place when the store is first opened.
    """
    root = tmp_path_factory.mktemp("mlflow")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("_MLFLOW_SERVER_ARTIFACT_ROOT", str(root / "artifacts"))
        yield f"sqlite:///{root}/mlflow.db"
