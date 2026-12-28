"""The exporter in `examples/exporter`, which the exporter guide shows.

The tests run it through the command, so the guide's example keeps working.
"""

import importlib
import json
from pathlib import Path

import pytest

from evaltrack.cli import main

from ..cli.helpers import run_cli, write_run_file
from ..fakes import InstallPlugins

_EXAMPLE = Path(__file__).parents[2] / "examples" / "exporter"


@pytest.fixture
def folder_plugin(
    monkeypatch: pytest.MonkeyPatch, install_plugins: InstallPlugins
) -> None:
    """Make the example the installed exporter called `folder`."""
    monkeypatch.syspath_prepend(str(_EXAMPLE))
    install_plugins(folder=importlib.import_module("evaltrack_folder").create)


pytestmark = pytest.mark.usefixtures("folder_plugin")


def _export(run_file: Path, directory: Path) -> list[str]:
    return [
        "export",
        "--to",
        "folder",
        "--run-file",
        str(run_file),
        "--set",
        f"directory={directory}",
    ]


def test_the_example_writes_the_run_into_the_folder(tmp_path: Path) -> None:
    run_file = write_run_file(tmp_path)
    directory = tmp_path / "exported"

    result = run_cli(_export(run_file.path, directory))

    assert result.code == 0, "a completed export exits 0"
    target = directory / f"{run_file.run_id}.json"
    copy = json.loads(target.read_text(encoding="utf-8"))
    assert copy["run"]["id"] == run_file.run_id, "the file should hold the run"
    assert (copy["ref"], copy["pr"]) == (None, None), (
        "no ref names a run file, so the copy should record none"
    )
    assert result.out_lines == [
        f"exported run {run_file.run_id} to folder as run {run_file.run_id}: "
        f"{target.resolve().as_uri()}"
    ], "stdout should be one line that ends with where the file is"


def test_the_example_writes_nothing_for_a_run_that_is_already_there(
    tmp_path: Path,
) -> None:
    run_file = write_run_file(tmp_path)
    directory = tmp_path / "exported"
    target = directory / f"{run_file.run_id}.json"
    run_cli(_export(run_file.path, directory))
    target.write_text("the first copy", encoding="utf-8")

    result = run_cli(_export(run_file.path, directory))

    assert result.code == 0, "a run that is already there is not an error"
    assert "is already in folder" in result.out, (
        "stdout should say that the run was there"
    )
    assert target.read_text(encoding="utf-8") == "the first copy", (
        "the copy that was there should be left alone"
    )


def test_the_example_replaces_a_copy_that_an_export_left_half_written(
    tmp_path: Path,
) -> None:
    run_file = write_run_file(tmp_path)
    directory = tmp_path / "exported"
    directory.mkdir()
    (directory / f"{run_file.run_id}.partial").write_text("half", encoding="utf-8")

    result = run_cli(_export(run_file.path, directory))

    assert result.code == 0, "a completed export exits 0"
    assert result.out.startswith("exported run"), (
        "a half-written copy should not count as the run being there"
    )
    assert sorted(path.name for path in directory.iterdir()) == [
        f"{run_file.run_id}.json"
    ], "only the complete copy should be left"


def test_the_example_turns_a_folder_it_cannot_write_into_a_refusal(
    tmp_path: Path,
) -> None:
    run_file = write_run_file(tmp_path)
    not_a_folder = tmp_path / "file"
    not_a_folder.write_text("", encoding="utf-8")

    result = run_cli(_export(run_file.path, not_a_folder / "exported"))

    assert result.code == 1, "a write the folder refuses exits 1"
    assert result.err.startswith("export: folder export failed while writing"), (
        "the error should name the step that failed"
    )
    assert "Traceback" not in result.err, "a refusal is not shown as a crash"


@pytest.mark.parametrize(
    ("setting", "said"),
    [
        pytest.param([], "the setting directory is missing", id="missing"),
        pytest.param(
            ["--set", "directory=x", "--set", "folder=y"],
            "unknown setting folder",
            id="unknown",
        ),
    ],
)
def test_the_example_refuses_settings_it_cannot_use(
    setting: list[str],
    said: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_file = write_run_file(tmp_path)

    with pytest.raises(SystemExit) as excinfo:
        main(["export", "--to", "folder", "--run-file", str(run_file.path), *setting])

    assert excinfo.value.code == 2, "refused settings are the caller's to fix"
    assert f"--to folder: {said}" in " ".join(capsys.readouterr().err.split()), (
        "the error should name the exporter and the setting"
    )
