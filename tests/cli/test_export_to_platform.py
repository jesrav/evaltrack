"""`evaltrack export --to`, which hands a run to an exporter plugin.

The plugin here is a fake. What a real one writes is its own package's to
test. These tests cover what the command does around it: finding the plugin,
its settings, where the run comes from, the report, the messages and the exit
codes.
"""

from pathlib import Path

import pytest

import evaltrack.report.page as report_module
from evaltrack.cli import main
from evaltrack.exporters import ExportError, ExportResult, ExportSettingsError
from evaltrack.repositories import open_repository

from ..fakes import FakeExporter, plugins
from ..report_support import embedded_report_json, embedded_run
from .helpers import run_cli, seed_run_in_repo, write_run_file

pytestmark = pytest.mark.usefixtures("report_template")


def test_export_of_a_run_file_hands_the_run_and_its_report_to_the_exporter(
    tmp_path: Path,
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        result=ExportResult(
            platform_run_id="copy-7",
            url="https://fake.invalid/copy-7",
            created=True,
            attempts=1,
        )
    )

    result = run_cli(
        ["export", "--to", "fake", "--run-file", str(run_file.path)],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 0
    [(run, source)] = fake.exported
    assert run.id == run_file.run_id
    assert source.ref is None and source.pr is None
    assert source.report_html is not None
    assert embedded_run(embedded_report_json(source.report_html))["id"] == run.id
    assert result.out_lines == [
        f"exported run {run_file.run_id} to fake as run copy-7 "
        "(1 attempts): https://fake.invalid/copy-7"
    ]


def test_a_run_the_platform_already_holds_is_said_to_be_there(tmp_path: Path) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(result=ExportResult(platform_run_id="copy-7", created=False))

    result = run_cli(
        ["export", "--to", "fake", "--run-file", str(run_file.path)],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 0
    assert result.out_lines == [
        f"run {run_file.run_id} is already in fake as run copy-7, so nothing "
        "was written"
    ]


def test_what_the_exporter_changed_on_the_way_is_printed_as_warnings(
    tmp_path: Path,
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        result=ExportResult(
            platform_run_id="copy-7",
            created=True,
            warnings=["a tag was cut", "a name was rewritten"],
        )
    )

    result = run_cli(
        ["export", "--to", "fake", "--run-file", str(run_file.path), "--no-report"],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 0
    assert result.err.splitlines() == [
        "warning: a tag was cut",
        "warning: a name was rewritten",
    ]


def test_no_report_leaves_the_report_out(tmp_path: Path) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter()

    result = run_cli(
        ["export", "--to", "fake", "--run-file", str(run_file.path), "--no-report"],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 0
    [(_, source)] = fake.exported
    assert source.report_html is None


# settings


def test_the_exporter_gets_its_table_of_the_config_with_set_on_top(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_file = write_run_file(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        "[tool.evaltrack.export.fake]\n"
        'project = "from-the-table"\n'
        'site = "eu"\n'
        "[tool.evaltrack.export.other]\n"
        'project = "not-this-one"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    fake = FakeExporter()

    result = run_cli(
        [
            "export",
            "--to",
            "fake",
            "--run-file",
            str(run_file.path),
            "--no-report",
            "--set",
            "project=from-the-flag",
            "--set",
            "url=https://host/path?a=b",
        ],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 0
    assert fake.settings == {
        "project": "from-the-flag",
        "site": "eu",
        # Split at the first `=` only, since a URL can hold more.
        "url": "https://host/path?a=b",
    }


def test_settings_the_exporter_refuses_are_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(settings_refusal=ExportSettingsError("project is missing"))

    with pytest.raises(SystemExit) as excinfo:
        main(
            ["export", "--to", "fake", "--run-file", str(run_file.path)],
            exporter_entry_points=plugins(fake=fake.create),
        )

    assert excinfo.value.code == 2
    assert "--to fake: project is missing" in capsys.readouterr().err
    assert fake.exported == []


# where the run comes from


def test_export_by_run_id_reads_the_named_repository(tmp_path: Path) -> None:
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)
    fake = FakeExporter()

    result = run_cli(
        ["export", run_id, "--repository", url, "--to", "fake", "--no-report"],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 0
    [(run, source)] = fake.exported
    assert run.id == run_id
    assert source.ref is None


def test_export_by_ref_takes_the_tip_and_passes_the_ref_and_its_pr(
    tmp_path: Path,
) -> None:
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)
    open_repository(url).move_ref("pr/482", run_id, pr=482)
    fake = FakeExporter()

    result = run_cli(
        ["export", "--ref", "pr/482", "--repository", url, "--to", "fake"],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 0
    [(run, source)] = fake.exported
    assert run.id == run_id
    assert (source.ref, source.pr) == ("pr/482", 482)


# what goes wrong


def test_a_run_the_repository_does_not_hold_exits_1(tmp_path: Path) -> None:
    url = str(tmp_path / "repo")
    seed_run_in_repo(url)
    fake = FakeExporter()

    result = run_cli(
        ["export", "01J9Z3QW2KJ5H8VN4TQY7B6MDC", "--repository", url, "--to", "fake"],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 1, "a run the repository does not hold exits 1"
    assert "not found" in result.err and url in result.err
    assert fake.exported == []


def test_a_platform_that_refuses_exits_1(tmp_path: Path) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(refusal=ExportError("the platform said no while writing"))

    result = run_cli(
        ["export", "--to", "fake", "--run-file", str(run_file.path), "--no-report"],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 1, "the platform turning the run away exits 1"
    assert result.err.strip() == "export: the platform said no while writing"


def test_a_report_that_cannot_be_built_exits_2_and_exports_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same failure `evaltrack report` has in a checkout with no frontend
    build. It comes before any write, so no half of an export is left."""
    monkeypatch.setattr(report_module, "TEMPLATE_PATH", tmp_path / "missing.html")
    run_file = write_run_file(tmp_path)
    fake = FakeExporter()

    result = run_cli(
        ["export", "--to", "fake", "--run-file", str(run_file.path)],
        exporters=plugins(fake=fake.create),
    )

    assert result.code == 2
    assert "report template is not built" in result.err
    assert fake.exported == []


def test_an_exporter_that_is_not_installed_exits_2_and_names_the_installed_ones(
    tmp_path: Path,
) -> None:
    run_file = write_run_file(tmp_path)

    result = run_cli(
        ["export", "--to", "datadog", "--run-file", str(run_file.path)],
        exporters=plugins(fake=FakeExporter().create),
    )

    assert result.code == 2, "a missing plugin is something to install"
    assert "no exporter named 'datadog'" in result.err
    assert "Installed exporters: fake" in result.err
    assert "Traceback" not in result.err


def test_a_plugin_that_does_not_load_exits_2_and_names_the_plugin(
    tmp_path: Path,
) -> None:
    run_file = write_run_file(tmp_path)

    result = run_cli(
        ["export", "--to", "broken", "--run-file", str(run_file.path)],
        exporters=plugins(broken=ModuleNotFoundError("No module named 'sdk'")),
    )

    assert result.code == 2
    assert "'broken'" in result.err and "No module named 'sdk'" in result.err
    assert "Traceback" not in result.err


# usage errors

_TO = ["--to", "fake"]


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        pytest.param(["export", *_TO, "--local"], "--run-file", id="no-run"),
        pytest.param(
            ["export", "01ABC", *_TO, "--ref", "pr/1"], "one run", id="two-runs"
        ),
        pytest.param(
            ["export", "01ABC", *_TO],
            "--repository",
            id="run-id-without-a-repository",
        ),
        pytest.param(
            ["export", *_TO, "--run-file", "r", "--local"],
            "--run-file reads the run from the file",
            id="run-file-with-a-repository",
        ),
        pytest.param(
            ["export", *_TO, "--run-file", "r", "--set", "project"],
            "--set takes KEY=VALUE",
            id="set-without-a-value",
        ),
        pytest.param(
            ["export", *_TO, "--run-file", "r", "--set", "=x"],
            "--set takes KEY=VALUE",
            id="set-without-a-key",
        ),
        pytest.param(
            ["export", "01ABC", "--local", "--set", "project=x"],
            "--set only apply with --to",
            id="set-without-to",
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
    fake = FakeExporter()

    with pytest.raises(SystemExit) as excinfo:
        main(argv, exporter_entry_points=plugins(fake=fake.create))

    assert excinfo.value.code == 2
    # argparse wraps to the terminal width, so a phrase can span two lines.
    assert said in " ".join(capsys.readouterr().err.split())
    assert list(working_directory.iterdir()) == [], "a refused call creates nothing"
    assert fake.exported == []
