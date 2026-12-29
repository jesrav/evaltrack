"""`evaltrack report`, which writes a run as a single HTML file."""

import base64
import hashlib
import shutil
from pathlib import Path
from typing import Any

import pytest

import evaltrack.report.page as report_module
from evaltrack.cli import main
from evaltrack.core.errors import RepositoryUnavailableError
from evaltrack.core.recorder import EvalRecorder
from evaltrack.repositories import open_repository

from ..factories import make_attempt, make_round
from ..fakes import RaisingStore, mount_fake_azure
from ..plugin.helpers import make_eval_source, run_pytest
from ..report_support import embedded_report_json, embedded_run, recorded_output
from .helpers import (
    configure_local,
    run_cli,
    seed_run_in_repo,
    write_run_file,
)

pytest_plugins = ["pytester"]

pytestmark = pytest.mark.usefixtures("report_template")


def test_report_writes_one_file_holding_the_run(tmp_path: Path) -> None:
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)
    output = tmp_path / "out" / "run.html"
    output.parent.mkdir()

    result = run_cli(
        ["report", "--run-id", run_id, "--repository", url, "--output", str(output)]
    )

    assert result.code == 0
    assert [p.name for p in output.parent.iterdir()] == ["run.html"], (
        "the report is one file with no assets beside it"
    )
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    assert embedded_run(data)["id"] == run_id
    assert data["baseline"] is None
    assert run_id in result.out and str(output) in result.out


def test_report_defaults_to_a_file_in_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)
    monkeypatch.chdir(tmp_path)

    result = run_cli(["report", "--run-id", run_id, "--repository", url])

    assert result.code == 0
    assert (tmp_path / "evaltrack-report.html").is_file()


def test_report_by_ref_takes_the_tip_and_names_the_ref(tmp_path: Path) -> None:
    url = str(tmp_path / "repo")
    older = seed_run_in_repo(url)
    newer = seed_run_in_repo(url)
    repo = open_repository(url)
    repo.move_ref("pr/12", older, pr=12)
    repo.move_ref("pr/12", newer, pr=12)
    output = tmp_path / "report.html"

    result = run_cli(
        ["report", "--ref", "pr/12", "--repository", url, "--output", str(output)]
    )

    assert result.code == 0
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    assert embedded_run(data)["id"] == newer
    assert data["via_ref"] == "pr/12"
    refs = data["refs"]
    assert isinstance(refs, list) and [r["name"] for r in refs] == ["pr/12"], (
        "the page can show which refs reach the run, and the PR they record"
    )


def test_report_carries_the_baseline_to_compare_against(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A report of a PR's run also holds the mainline's baseline run, with no flag. The
    page can then show what changed."""
    url = str(tmp_path / "repo")
    monkeypatch.setenv("EVALTRACK_REMOTE", url)
    baseline = seed_run_in_repo(url)
    pr_run = seed_run_in_repo(url)
    repo = open_repository(url)
    repo.move_ref("baseline", baseline)
    repo.move_ref("pr/3", pr_run, pr=3)
    output = tmp_path / "report.html"

    result = run_cli(
        ["report", "--ref", "pr/3", "--repository", url, "--output", str(output)]
    )

    assert result.code == 0
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    embedded_baseline = data["baseline"]
    assert isinstance(embedded_baseline, dict)
    assert (embedded_run(data)["id"], embedded_baseline["id"]) == (pr_run, baseline)
    assert data["via_ref"] == "pr/3"
    assert baseline in result.out and pr_run in result.out


def test_report_missing_run_exits_1_and_writes_nothing(tmp_path: Path) -> None:
    """A run that the repository does not hold exits 1, as with `export`. A script can
    then tell it from a crash."""
    url = str(tmp_path / "repo")
    seed_run_in_repo(url)
    output = tmp_path / "report.html"

    result = run_cli(
        [
            "report",
            "--run-id",
            "01J9Z3QW2KJ5H8VN4TQY7B6MDC",
            "--repository",
            url,
            "--output",
            str(output),
        ]
    )

    assert result.code == 1, "a run the repository does not hold exits 1"
    assert "not found" in result.err and url in result.err
    assert not output.exists()
    assert "Traceback" not in result.err, "a missing run is an outcome, not a crash"


def test_report_missing_ref_exits_1(tmp_path: Path) -> None:
    url = str(tmp_path / "repo")
    seed_run_in_repo(url)

    result = run_cli(["report", "--ref", "pr/404", "--repository", url])

    assert result.code == 1, "a ref the repository does not hold exits 1"
    assert "pr/404" in result.err and "not found" in result.err


def test_report_without_a_built_template_says_what_to_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editable install has no built frontend until `just frontend_build` has run.
    The failure must name that command, not a missing file."""
    monkeypatch.setattr(report_module, "TEMPLATE_PATH", tmp_path / "missing.html")
    url = str(tmp_path / "repo")
    run_id = seed_run_in_repo(url)

    result = run_cli(["report", "--run-id", run_id, "--repository", url])

    assert result.code == 2, "an unbuilt template is something to fix"
    assert "frontend_build" in result.err
    assert "Traceback" not in result.err


def test_report_needs_exactly_one_way_of_naming_the_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["report", "--repository", "x"])
    assert excinfo.value.code == 2, "naming no run is a usage error"
    assert "--run-id" in capsys.readouterr().err


def test_report_without_a_remote_has_no_history_and_no_comparison(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The mainline is on the remote only. Without a remote, a local `baseline` gives no
    history and no comparison."""
    url = str(tmp_path / "repo")
    configure_local(tmp_path, url)
    monkeypatch.chdir(tmp_path)
    promoted = seed_run_in_repo(url)
    open_repository(url).move_ref("baseline", promoted, commit="main-0")
    run_id = seed_run_in_repo(url)
    output = tmp_path / "report.html"

    result = run_cli(["report", "--run-id", run_id, "--local", "--output", str(output)])

    assert result.code == 0, "no remote is not a failure of the report"
    assert result.err.count("warning") == 1, "one cause, told once"
    assert "no remote is configured" in result.err
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    assert data["history"] == {"reliability": {}, "score_history": {}}
    assert data["baseline"] is None
    assert data["mainline_error"] is not None


def test_report_of_a_run_file_reads_no_repository(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    run_file = write_run_file(tmp_path)
    output = tmp_path / "report.html"

    result = run_cli(
        ["report", "--run-file", str(run_file.path), "--output", str(output)]
    )

    assert result.code == 0
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    assert embedded_run(data)["id"] == run_file.run_id
    assert (data["refs"], data["via_ref"], data["baseline"]) == ([], None, None)
    assert not (tmp_path / ".evaltrack").exists(), (
        "no repository is created for the run"
    )


def test_report_of_a_run_file_compares_against_the_remote_baseline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The mainline comes from the remote, so a run that was never pushed still gets
    the comparison."""
    remote = str(tmp_path / "remote")
    monkeypatch.setenv("EVALTRACK_REMOTE", remote)
    baseline = seed_run_in_repo(remote)
    open_repository(remote).move_ref("baseline", baseline)
    run_file = write_run_file(tmp_path)
    output = tmp_path / "report.html"

    result = run_cli(
        ["report", "--run-file", str(run_file.path), "--output", str(output)]
    )

    assert result.code == 0
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    embedded_baseline = data["baseline"]
    assert isinstance(embedded_baseline, dict)
    assert (embedded_run(data)["id"], embedded_baseline["id"]) == (
        run_file.run_id,
        baseline,
    )


def test_report_of_a_run_file_takes_no_repository_flag(tmp_path: Path) -> None:
    run_file = write_run_file(tmp_path)
    output = tmp_path / "report.html"

    result = run_cli(
        [
            "report",
            "--run-file",
            str(run_file.path),
            "--local",
            "--output",
            str(output),
        ]
    )

    assert result.code == 2, "naming a repository for a run file is a usage error"
    assert "--run-file" in result.err and "--local" in result.err
    assert not output.exists()


def test_report_of_a_missing_run_file_exits_2(tmp_path: Path) -> None:
    output = tmp_path / "report.html"

    result = run_cli(
        [
            "report",
            "--run-file",
            str(tmp_path / "nope.json"),
            "--output",
            str(output),
        ]
    )

    assert result.code == 2, "a missing file is something to fix, not a missing run"
    assert "run file not found" in result.err
    assert not output.exists()


def test_report_carries_the_configured_pr_link_template(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    url = str(tmp_path / "repo")
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.evaltrack]\nremote = "{url}"\n'
        'pr_url_template = "https://example.test/pull/{pr}"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    run_id = seed_run_in_repo(url)
    output = tmp_path / "report.html"

    result = run_cli(["report", "--run-id", run_id, "--output", str(output)])

    assert result.code == 0
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    assert data["pr_url_template"] == "https://example.test/pull/{pr}"


def test_report_of_a_local_run_with_the_remote_down_has_no_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A developer can share a local run when the remote is down. The warning names the
    remote, and the page has the run without history."""
    url = str(tmp_path / "local")
    configure_local(tmp_path, url)
    remote = mount_fake_azure(
        monkeypatch, RaisingStore(RepositoryUnavailableError("no route to host"))
    )
    monkeypatch.setenv("EVALTRACK_REMOTE", remote)
    monkeypatch.chdir(tmp_path)
    run_id = seed_run_in_repo(url)
    output = tmp_path / "report.html"

    result = run_cli(["report", "--run-id", run_id, "--local", "--output", str(output)])

    assert result.code == 0, "an unreachable mainline does not fail the report"
    assert result.err.count("warning") == 1 and remote in result.err
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    assert data["history"] == {"reliability": {}, "score_history": {}}
    assert data["mainline_error"] is not None


def test_report_with_a_remote_that_cannot_be_opened_has_no_history(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A remote can fail to open, for example when its backend is not installed. The
    report is then of the local run alone, as when the remote is down."""
    url = str(tmp_path / "local")
    configure_local(tmp_path, url)
    remote = "nosuchscheme://team/evals"
    monkeypatch.setenv("EVALTRACK_REMOTE", remote)
    monkeypatch.chdir(tmp_path)
    run_id = seed_run_in_repo(url)
    output = tmp_path / "report.html"

    result = run_cli(["report", "--run-id", run_id, "--local", "--output", str(output)])

    assert result.code == 0, "an unopenable mainline does not fail the report"
    assert "warning: the remote in $EVALTRACK_REMOTE did not open: " in result.err, (
        "the source is named, not the URL"
    )
    assert "warning: the report has no history" in result.err
    assert remote not in result.err, "a URL the open turned away is not printed"
    data = embedded_report_json(output.read_text(encoding="utf-8"))
    assert data["history"] == {"reliability": {}, "score_history": {}}
    assert data["mainline_error"] is not None


def seed_run_with_a_large_output(url: str) -> tuple[str, str]:
    """A run whose one output is well over the 16 KB the page keeps inline.
    Returns the run id and the output."""
    big = "z" * 40_000
    rec = EvalRecorder()
    rec.add_round("test_x", make_round(attempts=[make_attempt(output=big)]))
    run = rec.to_run_record()
    open_repository(url).save_run(run)
    return run.id, big


def test_report_leaves_a_large_value_out_unless_asked_for_it_whole(
    tmp_path: Path,
) -> None:
    url = str(tmp_path / "repo")
    run_id, big = seed_run_with_a_large_output(url)
    small, full = tmp_path / "small.html", tmp_path / "full.html"

    assert (
        run_cli(
            ["report", "--run-id", run_id, "--repository", url, "--output", str(small)]
        ).code
        == 0
    )
    assert (
        run_cli(
            [
                "report",
                "--run-id",
                run_id,
                "--repository",
                url,
                "--full",
                "--output",
                str(full),
            ]
        ).code
        == 0
    )

    left_out = recorded_output(embedded_report_json(small.read_text(encoding="utf-8")))
    assert isinstance(left_out, dict) and "$deferred" in left_out
    assert (
        recorded_output(embedded_report_json(full.read_text(encoding="utf-8"))) == big
    )
    assert small.stat().st_size < full.stat().st_size - 30_000


def test_report_never_prints_a_credential_in_a_rejected_remote_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A remote URL that the open turns away can hold a credential. It must
    reach neither stderr nor the page, which is handed around."""
    url = str(tmp_path / "local")
    configure_local(tmp_path, url)
    monkeypatch.setenv("EVALTRACK_REMOTE", "azure://acct/c?sig=SUPERSECRETSIG=")
    monkeypatch.chdir(tmp_path)
    run_id = seed_run_in_repo(url)
    output = tmp_path / "report.html"

    result = run_cli(["report", "--run-id", run_id, "--local", "--output", str(output)])

    assert result.code == 0
    page = output.read_text(encoding="utf-8")
    assert "SUPERSECRETSIG" not in result.out + result.err + page, (
        "the credential in the rejected URL must never be printed or embedded"
    )
    assert "warning" in result.err and "EVALTRACK_REMOTE" in result.err
    assert embedded_report_json(page)["mainline_error"] == "the remote did not open"


# --- the files of a run ---

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x05" * 24
_BINARY = b"\x00\xff\x01\xfe"


def _run_tests_that_record_files(tmp_path: Path, pytester: pytest.Pytester) -> Path:
    """A run file from a real session whose output holds an image and another
    file, with their content beside it."""
    pytester.makepyfile(
        test_x=make_eval_source(
            task=f"return {{'image': {_PNG!r}, 'raw': {_BINARY!r}}}"
        )
    )
    run_file = tmp_path / "run.json"
    run_pytest(pytester, f"--evaltrack-run-file={run_file}").assert_outcomes(passed=1)
    return run_file


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def test_report_embeds_the_images_of_a_run_file(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_files(tmp_path, pytester)
    output = tmp_path / "run.html"
    result = run_cli(["report", "--run-file", str(run_file), "--output", str(output)])
    assert result.code == 0, result.err
    files = embedded_report_json(output.read_text(encoding="utf-8"))["files"]
    assert files == {
        _sha(_PNG): "data:image/png;base64," + base64.b64encode(_PNG).decode()
    }


def test_report_embeds_every_file_when_asked(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_files(tmp_path, pytester)
    output = tmp_path / "run.html"
    result = run_cli(
        [
            "report",
            "--run-file",
            str(run_file),
            "--embed-files",
            "--output",
            str(output),
        ]
    )
    assert result.code == 0, result.err
    files = embedded_report_json(output.read_text(encoding="utf-8"))["files"]
    assert isinstance(files, dict)
    assert files[_sha(_BINARY)] == (
        "data:application/octet-stream;base64," + base64.b64encode(_BINARY).decode()
    )


def test_push_carries_the_files_of_a_run_file_into_the_repository(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_files(tmp_path, pytester)
    url = str(tmp_path / "repo")
    result = run_cli(["push", "--run-file", str(run_file), "--repository", url])
    assert result.code == 0, result.err
    assert open_repository(url).load_file(_sha(_PNG)) == _PNG
    assert "pushed 2 file(s) of the run" in result.out


def test_push_warns_when_the_files_of_the_run_are_gone(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_files(tmp_path, pytester)
    shutil.rmtree(tmp_path / "run.json.files")
    url = str(tmp_path / "repo")
    result = run_cli(["push", "--run-file", str(run_file), "--repository", url])
    assert result.code == 0, "the run is still worth saving"
    assert "2 file(s) of the run are not in" in result.err


# --- the views of a run ---

_VIEW_RENDERER = f"""\
import evaltrack.views
from evaltrack.views import blocks

def render_output(value):
    return evaltrack.views.View(
        summary="shown " + value, blocks=[blocks.image({_PNG!r})]
    )
"""


def _run_tests_that_record_a_view(tmp_path: Path, pytester: pytest.Pytester) -> Path:
    """A run file from a real session with a view of the output beside it. The
    view holds an image that no value of the run holds."""
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_VIEW_RENDERER,
            marker='@pytest.mark.evaltrack(views={"output": render_output})',
        )
    )
    run_file = tmp_path / "run.json"
    run_pytest(pytester, f"--evaltrack-run-file={run_file}").assert_outcomes(passed=1)
    return run_file


def _reported_attempt(output: Path) -> Any:
    run = embedded_run(embedded_report_json(output.read_text(encoding="utf-8")))
    return run["tests"]["test_x.py::test_eval"]["cases"]["c"]["attempts"][0]


def test_push_carries_the_views_of_a_run_file_into_the_repository(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_a_view(tmp_path, pytester)
    url = str(tmp_path / "repo")
    result = run_cli(["push", "--run-file", str(run_file), "--repository", url])
    assert result.code == 0, result.err
    repo = open_repository(url)
    (summary,) = repo.list_runs()
    views = repo.load_views(summary.id)
    assert views is not None
    attempt = views.tests["test_x.py::test_eval"].cases["c"].attempts[0]
    assert attempt.views["output"].summary == "shown x"
    assert repo.load_file(_sha(_PNG)) == _PNG, "a file that only the view names"


def test_push_of_a_run_file_whose_views_do_not_parse_saves_the_run(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_a_view(tmp_path, pytester)
    (tmp_path / "run.json.views.json").write_bytes(b"{not json")
    url = str(tmp_path / "repo")
    result = run_cli(["push", "--run-file", str(run_file), "--repository", url])
    assert result.code == 0, "the run is still worth saving"
    repo = open_repository(url)
    (summary,) = repo.list_runs()
    assert repo.load_views(summary.id) is None


def test_report_of_a_run_file_shows_the_views_beside_it(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_a_view(tmp_path, pytester)
    output = tmp_path / "run.html"
    result = run_cli(["report", "--run-file", str(run_file), "--output", str(output)])
    assert result.code == 0, result.err
    assert _reported_attempt(output)["views"]["output"]["summary"] == "shown x"
    files = embedded_report_json(output.read_text(encoding="utf-8"))["files"]
    assert isinstance(files, dict)
    assert set(files) == {_sha(_PNG)}, "the image of the view is embedded"


def test_report_of_a_run_in_a_repository_shows_its_views(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_a_view(tmp_path, pytester)
    url = str(tmp_path / "repo")
    pushed = run_cli(
        ["push", "--run-file", str(run_file), "--repository", url, "--ref", "pr/1"]
    )
    assert pushed.code == 0, pushed.err
    output = tmp_path / "run.html"
    result = run_cli(
        ["report", "--ref", "pr/1", "--repository", url, "--output", str(output)]
    )
    assert result.code == 0, result.err
    assert _reported_attempt(output)["views"]["output"]["summary"] == "shown x"


def test_report_of_a_run_file_whose_views_do_not_parse_shows_the_run(
    tmp_path: Path, pytester: pytest.Pytester
) -> None:
    run_file = _run_tests_that_record_a_view(tmp_path, pytester)
    (tmp_path / "run.json.views.json").write_bytes(b"{not json")
    output = tmp_path / "run.html"
    result = run_cli(["report", "--run-file", str(run_file), "--output", str(output)])
    assert result.code == 0, result.err
    attempt = _reported_attempt(output)
    assert attempt["output"] == "x"
    assert "views" not in attempt
