"""Tests for `evaltrack export --to`, which hands a run to an exporter plugin.

The plugin here is a fake. The tests cover what the command does around a plugin: finding the plugin,
its settings, where the run comes from, the messages and the exit codes.
"""

from pathlib import Path
from typing import cast

import pytest

from evaltrack.cli import main
from evaltrack.exporters import ExportError, ExportResult, ExportSettingsError
from evaltrack.repositories import open_repository

from ..fakes import FakeExporter, InstallPlugins
from .helpers import run_cli, seed_run_in_repo, write_run_file


def test_export_of_a_run_file_hands_the_run_to_the_exporter(
    tmp_path: Path,
    install_plugins: InstallPlugins,
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        result=ExportResult(
            platform_run_id="copy-7",
            url="https://fake.invalid/copy-7",
            created=True,
        )
    )
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 0, "a completed export exits 0"
    [(run, source)] = fake.exported
    assert run.id == run_file.run_id, "the exporter gets the run in the file"
    assert source.ref is None and source.pr is None, (
        "no ref names a run file, so ref and pr should be None"
    )
    assert result.out_lines == [
        f"exported run {run_file.run_id} to fake as run copy-7: "
        "https://fake.invalid/copy-7"
    ], "stdout is one line with the platform's run id and its URL"


def test_a_run_the_platform_already_holds_is_said_to_be_there(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(result=ExportResult(platform_run_id="copy-7", created=False))
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 0, "a run that is already there is not an error"
    assert result.out_lines == [
        f"run {run_file.run_id} is already in fake as run copy-7, so nothing "
        "was written"
    ], "stdout says the run was there and that nothing was written"


def test_what_the_exporter_changed_on_the_way_is_printed_as_warnings(
    tmp_path: Path,
    install_plugins: InstallPlugins,
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        result=ExportResult(
            platform_run_id="copy-7",
            created=True,
            warnings=["a tag was cut", "a name was rewritten"],
        )
    )
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 0, "a completed export exits 0"
    assert result.err.splitlines() == [
        "warning: a tag was cut",
        "warning: a name was rewritten",
    ], "each warning of the exporter is on stderr, in the order it gave them"


# --- settings ---


def test_the_exporter_gets_its_table_of_the_config_with_set_on_top(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, install_plugins: InstallPlugins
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
    install_plugins(fake=fake.create)

    result = run_cli(
        [
            "export",
            "--to",
            "fake",
            "--run-file",
            str(run_file.path),
            "--set",
            "project=from-the-flag",
            "--set",
            "url=https://host/path?a=b",
        ]
    )

    assert result.code == 0, "a completed export exits 0"
    assert fake.settings == {
        "project": "from-the-flag",
        "site": "eu",
        # Split at the first `=` only, since a URL can hold more.
        "url": "https://host/path?a=b",
    }, "--set wins over the table, and another exporter's table stays out"


def test_settings_the_exporter_refuses_are_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(raises_on_create=ExportSettingsError("project is missing"))
    install_plugins(fake=fake.create)

    with pytest.raises(SystemExit) as excinfo:
        main(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert excinfo.value.code == 2, "refused settings are the caller's to fix"
    assert "--to fake: project is missing" in capsys.readouterr().err, (
        "the error names the exporter and gives its reason"
    )
    assert fake.exported == [], "the exporter is never asked to export"


# --- where the run comes from ---


def test_export_by_run_id_reads_the_named_repository(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)
    fake = FakeExporter()
    install_plugins(fake=fake.create)

    result = run_cli(["export", run_id, "--repository", url, "--to", "fake"])

    assert result.code == 0, "a completed export exits 0"
    [(run, source)] = fake.exported
    assert run.id == run_id, "the exporter gets the run with the given id"
    assert source.ref is None, "no ref named the run, so none is passed on"


def test_export_by_ref_takes_the_tip_and_passes_the_ref_and_its_pr(
    tmp_path: Path,
    install_plugins: InstallPlugins,
) -> None:
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)
    open_repository(url).move_ref("pr/482", run_id, pr=482)
    fake = FakeExporter()
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--ref", "pr/482", "--repository", url, "--to", "fake"])

    assert result.code == 0, "a completed export exits 0"
    [(run, source)] = fake.exported
    assert run.id == run_id, "the exporter gets the run the ref points at"
    assert (source.ref, source.pr) == ("pr/482", 482), (
        "the ref and the PR number of its latest move are passed on"
    )


# --- what goes wrong ---


def test_a_run_the_repository_does_not_hold_exits_1(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    url = str(tmp_path / "repo")
    seed_run_in_repo(url)
    fake = FakeExporter()
    install_plugins(fake=fake.create)

    result = run_cli(
        ["export", "01J9Z3QW2KJ5H8VN4TQY7B6MDC", "--repository", url, "--to", "fake"]
    )

    assert result.code == 1, "a run the repository does not hold exits 1"
    assert "not found" in result.err and url in result.err, (
        "the error says the run was not found and names the repository"
    )
    assert fake.exported == [], "the exporter is never asked to export"


def test_a_platform_that_refuses_exits_1(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        raises_on_export=ExportError("the platform said no while writing")
    )
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 1, "the platform turning the run away exits 1"
    assert result.err.strip() == "export: the platform said no while writing", (
        "the exporter's own message is all that stderr holds"
    )


def test_escape_sequences_from_the_plugin_stay_out_of_the_terminal(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    """The id, the URL and the warnings can carry text from a remote platform."""
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        result=ExportResult(
            platform_run_id="copy\x1b[31m-7",
            url="https://fake.invalid/\x1b[2J",
            created=True,
            warnings=["a tag \x1b[1mwas cut"],
        )
    )
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 0, "a completed export exits 0"
    assert result.out_lines == [
        f"exported run {run_file.run_id} to fake as run copy?[31m-7: "
        "https://fake.invalid/?[2J"
    ], "an escape character in the id or the URL should be replaced"
    assert result.err.splitlines() == ["warning: a tag ?[1mwas cut"], (
        "an escape character in a warning should be replaced"
    )


def test_escape_sequences_in_a_refusal_stay_out_of_the_terminal(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(raises_on_export=ExportError("the platform said \x1b[31mno"))
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 1, "the platform turning the run away exits 1"
    assert result.err.strip() == "export: the platform said ?[31mno", (
        "an escape character in the exporter's message should be replaced"
    )


def test_a_message_of_several_lines_keeps_its_line_breaks(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    """An SDK's error often spans lines, and it has to stay readable."""
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        raises_on_export=ExportError("the platform said no\nstatus: \x1b[31m403")
    )
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 1, "the platform turning the run away exits 1"
    assert result.err.splitlines() == [
        "export: the platform said no",
        "status: ?[31m403",
    ], "the line break should stay, and the escape character should be replaced"


def test_a_warning_of_several_lines_keeps_its_line_breaks(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(
        result=ExportResult(
            platform_run_id="copy-7", created=True, warnings=["a tag was cut:\nlong"]
        )
    )
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 0, "a completed export exits 0"
    assert result.err.splitlines() == ["warning: a tag was cut:", "long"], (
        "the line break in the warning should stay"
    )


def test_an_exporter_that_returns_no_result_exits_1_as_a_plugin_bug(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    # A plugin is not bound by the protocol at runtime, so it can return anything.
    fake = FakeExporter(result=cast("ExportResult", None))
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 1, "a wrong return value is the plugin's bug, not evaltrack's"
    assert "export returned NoneType, not an ExportResult" in result.err, (
        "the traceback should say what the plugin returned"
    )
    assert "bug in the plugin, not in evaltrack" in result.err, (
        "the error says whose bug it is, so it is not reported to evaltrack"
    )
    assert result.out == "", "nothing should be reported as exported"


@pytest.mark.parametrize(
    "raised", [RuntimeError("boom"), OSError("no route to host")], ids=type
)
def test_an_exporter_that_raises_an_error_of_its_own_exits_1_as_a_plugin_bug(
    raised: Exception, tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(raises_on_export=raised)
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 1, (
        "a plugin's own error is neither usage nor an evaltrack bug"
    )
    assert f"{type(raised).__name__}: {raised}" in result.err, (
        "the traceback shows what the plugin raised"
    )
    assert "the exporter fake failed" in result.err, "the error names the exporter"
    assert "bug in the plugin, not in evaltrack" in result.err, (
        "the error says whose bug it is, so it is not reported to evaltrack"
    )


def test_a_factory_that_raises_an_error_of_its_own_exits_1_as_a_plugin_bug(
    tmp_path: Path, install_plugins: InstallPlugins
) -> None:
    run_file = write_run_file(tmp_path)
    fake = FakeExporter(raises_on_create=KeyError("project"))
    install_plugins(fake=fake.create)

    result = run_cli(["export", "--to", "fake", "--run-file", str(run_file.path)])

    assert result.code == 1, (
        "a plugin's own error is neither usage nor an evaltrack bug"
    )
    assert "KeyError: 'project'" in result.err, (
        "the traceback shows what the plugin raised"
    )
    assert "bug in the plugin, not in evaltrack" in result.err, (
        "the error says whose bug it is, so it is not reported to evaltrack"
    )
    assert fake.exported == [], "the exporter is never asked to export"


def test_an_exporter_that_is_not_installed_exits_2_and_names_the_installed_ones(
    tmp_path: Path,
    install_plugins: InstallPlugins,
) -> None:
    run_file = write_run_file(tmp_path)
    install_plugins(fake=FakeExporter().create)

    result = run_cli(
        ["export", "--to", "unknow_exporter", "--run-file", str(run_file.path)]
    )

    assert result.code == 2, "a missing plugin is something to install"
    assert "no exporter named 'unknow_exporter'" in result.err, (
        "the error names the exporter that was asked for"
    )
    assert "Installed exporters: fake" in result.err, (
        "the error lists the exporters that are installed"
    )
    assert "Traceback" not in result.err, "a missing plugin is not shown as a crash"


def test_a_plugin_that_does_not_load_exits_2_and_names_the_plugin(
    tmp_path: Path,
    install_plugins: InstallPlugins,
) -> None:
    run_file = write_run_file(tmp_path)
    install_plugins(broken=ModuleNotFoundError("No module named 'sdk'"))

    result = run_cli(["export", "--to", "broken", "--run-file", str(run_file.path)])

    assert result.code == 2, "a plugin that does not load is the environment's to fix"
    assert "'broken'" in result.err and "No module named 'sdk'" in result.err, (
        "the error names the plugin and what its import raised"
    )
    assert "Traceback" not in result.err, "a broken plugin is not shown as a crash"


# --- usage errors ---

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
            "--set takes KEY=VALUE, and got 'project' with no value",
            id="set-without-a-value",
        ),
        pytest.param(
            ["export", *_TO, "--run-file", "r", "--set", "=x"],
            "--set takes KEY=VALUE, and got a value with no key",
            id="set-without-a-key",
        ),
        pytest.param(
            ["export", "01ABC", "--local", "--set", "project=x"],
            "--set only applies with --to. Pass --to or drop it.",
            id="set-without-to",
        ),
        pytest.param(
            ["export", "--local", "--run-file", "run.json"],
            "--run-file only applies with --to",
            id="run-file-without-to",
        ),
        pytest.param(
            ["export", "--local", "--ref", "pr/1"],
            "--ref only applies with --to",
            id="ref-without-to",
        ),
        pytest.param(
            ["export", "01ABC", "--local", "--ref", "pr/1", "--set", "project=x"],
            "--ref, --set only apply with --to. Pass --to or drop them.",
            id="two-flags-without-to",
        ),
    ],
)
def test_a_call_that_does_not_add_up_is_a_usage_error(
    argv: list[str],
    said: str,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    install_plugins: InstallPlugins,
) -> None:
    working_directory = tmp_path / "cwd"
    working_directory.mkdir()
    monkeypatch.chdir(working_directory)
    fake = FakeExporter()

    install_plugins(fake=fake.create)

    with pytest.raises(SystemExit) as excinfo:
        main(argv)

    assert excinfo.value.code == 2, "a refused call exits as argparse's own refusals do"
    # argparse wraps to the terminal width, so a phrase can span two lines.
    assert said in " ".join(capsys.readouterr().err.split()), (
        "the usage error says what is wrong with the call"
    )
    assert list(working_directory.iterdir()) == [], "a refused call creates nothing"
    assert fake.exported == [], "the exporter is never asked to export"
