"""`evaltrack export --to mlflow`, which copies a run into MLflow.

The exports go to a real MLflow over a sqlite file. What the copy holds is the
exporter's to test, in `tests/exporters/test_mlflow.py`. These tests cover what
the command adds: where the run comes from, the report, the messages and the
exit codes.
"""

import sys
from pathlib import Path

import pytest

import evaltrack.report.page as report_module
from evaltrack.cli import main
from evaltrack.core.run_record import parse_run_json
from evaltrack.repositories import open_repository

from ..mlflow_support import read_export, read_runs
from ..report_support import embedded_report_json, embedded_run
from .helpers import run_cli, seed_run_in_repo, write_run_file

pytestmark = pytest.mark.usefixtures("report_template", "_no_ambient_tracking_uri")


@pytest.fixture
def _no_ambient_tracking_uri(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The command falls back to this variable, so one exported in the
    developer's shell must not reach a test."""
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)


@pytest.fixture
def experiment(request: pytest.FixtureRequest) -> str:
    """An experiment name of the test's own, since the database is shared."""
    return f"cli/{request.node.name}"


def test_export_of_a_run_file_writes_the_run_and_its_report(
    tmp_path: Path, mlflow_tracking_uri: str, experiment: str
) -> None:
    run_file = write_run_file(tmp_path)

    result = run_cli(
        [
            "export",
            "--to",
            "mlflow",
            "--run-file",
            str(run_file.path),
            "--tracking-uri",
            mlflow_tracking_uri,
            "--experiment",
            experiment,
        ]
    )

    assert result.code == 0
    export = read_export(mlflow_tracking_uri, experiment)
    assert export.parent.data.tags["evaltrack.run_id"] == run_file.run_id
    assert list(export.children) == ["test_x"]
    stored = export.read_artifact("evaltrack/run.json", into=tmp_path / "read")
    assert parse_run_json(stored).id == run_file.run_id
    report = export.read_artifact("evaltrack/report.html", into=tmp_path / "read")
    assert embedded_run(embedded_report_json(report.decode()))["id"] == run_file.run_id
    assert result.out_lines == [
        f"exported run {run_file.run_id} to mlflow experiment {experiment!r} as "
        f"run {export.parent.info.run_id} (1 attempts)"
    ]
    assert mlflow_tracking_uri not in result.out + result.err, (
        "a tracking URI can hold a credential, so it is never printed"
    )


def test_export_again_says_the_run_is_already_there(
    tmp_path: Path, mlflow_tracking_uri: str, experiment: str
) -> None:
    run_file = write_run_file(tmp_path)
    argv = [
        "export",
        "--to",
        "mlflow",
        "--run-file",
        str(run_file.path),
        "--tracking-uri",
        mlflow_tracking_uri,
        "--experiment",
        experiment,
    ]
    run_cli(argv)

    result = run_cli(argv)

    assert result.code == 0, "a run that is already there is not a failure"
    assert "already" in result.out and run_file.run_id in result.out
    assert len(read_runs(mlflow_tracking_uri, experiment)) == 2


def test_no_report_leaves_the_report_out(
    tmp_path: Path, mlflow_tracking_uri: str, experiment: str
) -> None:
    run_file = write_run_file(tmp_path)

    result = run_cli(
        [
            "export",
            "--to",
            "mlflow",
            "--run-file",
            str(run_file.path),
            "--tracking-uri",
            mlflow_tracking_uri,
            "--experiment",
            experiment,
            "--no-report",
        ]
    )

    assert result.code == 0
    export = read_export(mlflow_tracking_uri, experiment)
    assert export.read_artifact_names() == ["evaltrack/run.json"]


def test_the_tracking_uri_falls_back_to_the_environment(
    tmp_path: Path,
    mlflow_tracking_uri: str,
    experiment: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_file = write_run_file(tmp_path)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", mlflow_tracking_uri)

    result = run_cli(
        [
            "export",
            "--to",
            "mlflow",
            "--run-file",
            str(run_file.path),
            "--experiment",
            experiment,
            "--no-report",
        ]
    )

    assert result.code == 0
    assert read_export(mlflow_tracking_uri, experiment).parent is not None


def test_export_by_run_id_reads_the_named_repository(
    tmp_path: Path, mlflow_tracking_uri: str, experiment: str
) -> None:
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)

    result = run_cli(
        [
            "export",
            run_id,
            "--repository",
            url,
            "--to",
            "mlflow",
            "--tracking-uri",
            mlflow_tracking_uri,
            "--experiment",
            experiment,
        ]
    )

    assert result.code == 0
    tags = read_export(mlflow_tracking_uri, experiment).parent.data.tags
    assert tags["evaltrack.run_id"] == run_id
    assert "evaltrack.ref" not in tags


def test_export_by_ref_takes_the_tip_and_tags_the_ref_and_its_pr(
    tmp_path: Path, mlflow_tracking_uri: str, experiment: str
) -> None:
    url = str(tmp_path / "repo")
    older = seed_run_in_repo(url)
    newer = seed_run_in_repo(url)
    repository = open_repository(url)
    repository.move_ref("pr/12", older, pr=12)
    repository.move_ref("pr/12", newer, pr=12)

    result = run_cli(
        [
            "export",
            "--ref",
            "pr/12",
            "--repository",
            url,
            "--to",
            "mlflow",
            "--tracking-uri",
            mlflow_tracking_uri,
            "--experiment",
            experiment,
        ]
    )

    assert result.code == 0
    tags = read_export(mlflow_tracking_uri, experiment).parent.data.tags
    assert tags["evaltrack.run_id"] == newer
    assert (tags["evaltrack.ref"], tags["evaltrack.pr"]) == ("pr/12", "12")


# outcomes that are not success


def test_a_run_the_repository_does_not_hold_exits_1(
    tmp_path: Path, mlflow_tracking_uri: str, experiment: str
) -> None:
    url = str(tmp_path / "repo")
    seed_run_in_repo(url)

    result = run_cli(
        [
            "export",
            "01J9Z3QW2KJ5H8VN4TQY7B6MDC",
            "--repository",
            url,
            "--to",
            "mlflow",
            "--tracking-uri",
            mlflow_tracking_uri,
            "--experiment",
            experiment,
        ]
    )

    assert result.code == 1, "a run the repository does not hold exits 1"
    assert "not found" in result.err and url in result.err


def test_a_platform_that_refuses_exits_1_and_keeps_the_uri_to_itself(
    tmp_path: Path, experiment: str
) -> None:
    run_file = write_run_file(tmp_path)

    result = run_cli(
        [
            "export",
            "--to",
            "mlflow",
            "--run-file",
            str(run_file.path),
            "--tracking-uri",
            "nosuchstore://user:hunter2@host/db",
            "--experiment",
            experiment,
            "--no-report",
        ]
    )

    assert result.code == 1, "the platform turning the run away exits 1"
    assert "MLflow export failed while opening the tracking URI" in result.err
    assert "hunter2" not in result.out + result.err
    assert "Traceback" not in result.err


def test_a_report_that_cannot_be_built_exits_2_and_exports_nothing(
    tmp_path: Path,
    mlflow_tracking_uri: str,
    experiment: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same failure `evaltrack report` has in a checkout with no frontend
    build. It comes before any write, so no half of an export is left."""
    monkeypatch.setattr(report_module, "TEMPLATE_PATH", tmp_path / "missing.html")
    run_file = write_run_file(tmp_path)
    argv = [
        "export",
        "--to",
        "mlflow",
        "--run-file",
        str(run_file.path),
        "--tracking-uri",
        mlflow_tracking_uri,
        "--experiment",
        experiment,
    ]

    result = run_cli(argv)

    assert result.code == 2
    assert "report template is not built" in result.err
    assert run_cli([*argv, "--no-report"]).out.startswith("exported run"), (
        "the failed call wrote nothing, so the run is still to export"
    )


def test_without_the_mlflow_extra_the_command_says_what_to_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # None in sys.modules is how Python records a module that cannot be
    # imported, so the command's own import fails as it does with no extra.
    monkeypatch.setitem(sys.modules, "evaltrack.exporters.mlflow", None)
    run_file = write_run_file(tmp_path)

    result = run_cli(
        [
            "export",
            "--to",
            "mlflow",
            "--run-file",
            str(run_file.path),
            "--tracking-uri",
            "sqlite:///unused.db",
            "--experiment",
            "e",
        ]
    )

    assert result.code == 2, "a missing extra is something to fix"
    assert "evaltrack[mlflow]" in result.err


# usage errors

_TO_MLFLOW = ["--to", "mlflow", "--tracking-uri", "sqlite:///unused.db"]


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        pytest.param(
            ["export", "--to", "mlflow", "--run-file", "run.json", "--experiment", "e"],
            "MLFLOW_TRACKING_URI",
            id="no-tracking-uri",
        ),
        pytest.param(
            ["export", *_TO_MLFLOW, "--run-file", "run.json"],
            "--experiment",
            id="no-experiment",
        ),
        pytest.param(
            ["export", *_TO_MLFLOW, "--experiment", "e", "--local"],
            "--run-file",
            id="no-run",
        ),
        pytest.param(
            ["export", "01ABC", *_TO_MLFLOW, "--experiment", "e", "--ref", "pr/1"],
            "one run",
            id="two-runs",
        ),
        pytest.param(
            ["export", "01ABC", *_TO_MLFLOW, "--experiment", "e"],
            "--repository",
            id="run-id-without-a-repository",
        ),
        pytest.param(
            ["export", *_TO_MLFLOW, "--experiment", "e", "--run-file", "r", "--local"],
            "--run-file reads the run from the file",
            id="run-file-with-a-repository",
        ),
        pytest.param(
            ["export", "01ABC", "--local", "--experiment", "e"],
            "--experiment only apply with --to",
            id="experiment-without-to",
        ),
        pytest.param(
            ["export", "01ABC", "--local", "--no-report"],
            "--no-report only apply with --to",
            id="no-report-without-to",
        ),
        pytest.param(
            ["export", "--local", "--run-file", "run.json"],
            "--run-file only apply with --to",
            id="run-file-without-to",
        ),
        pytest.param(
            ["export", "01ABC", "--local", "--to", "datadog"],
            "invalid choice",
            id="unknown-platform",
        ),
    ],
)
def test_a_call_that_does_not_add_up_is_a_usage_error(
    argv: list[str],
    said: str,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    working_directory = tmp_path / "cwd"
    working_directory.mkdir()
    monkeypatch.chdir(working_directory)

    with pytest.raises(SystemExit) as excinfo:
        main(argv)

    assert excinfo.value.code == 2
    # argparse wraps to the terminal width, so a phrase can span two lines.
    assert said in " ".join(capsys.readouterr().err.split())
    assert list(working_directory.iterdir()) == [], "a refused call creates nothing"


def test_an_empty_tracking_uri_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unset shell variable expands to an empty string, which MLflow reads
    as a store in the working directory."""
    working_directory = tmp_path / "cwd"
    working_directory.mkdir()
    monkeypatch.chdir(working_directory)
    run_file = write_run_file(tmp_path)

    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "export",
                "--to",
                "mlflow",
                "--run-file",
                str(run_file.path),
                "--tracking-uri",
                "",
                "--experiment",
                "e",
            ]
        )

    assert excinfo.value.code == 2
    assert "--tracking-uri" in capsys.readouterr().err
    assert list(working_directory.iterdir()) == [], "a refused call creates nothing"
