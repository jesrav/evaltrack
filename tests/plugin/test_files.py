"""A real pytest session keeps the content of the files in a run's values, in
the repository or beside the run file."""

import hashlib
from pathlib import Path

import pytest

from evaltrack.core import views as view_registry
from evaltrack.repositories import open_repository

from .helpers import make_eval_source, read_run, run_pytest

pytest_plugins = ["pytester"]

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x07" * 30
_SHA = hashlib.sha256(_PNG).hexdigest()

_IMAGE_TASK = f"return {{'answer': x, 'image': {_PNG!r}}}"


def _read_output(run_file: Path) -> dict[str, object]:
    case = read_run(run_file)["tests"]["test_x.py::test_eval"]["cases"]["c"]
    return case["attempts"][0]["output"]


def test_a_file_in_the_output_is_saved_in_the_repository(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(test_x=make_eval_source(task=_IMAGE_TASK))
    result = run_pytest(pytester, f"--evaltrack-repository={tmp_path / 'repo'}")
    result.assert_outcomes(passed=1)
    repo = open_repository(str(tmp_path / "repo"))
    assert repo.load_file(_SHA) == _PNG
    result.stdout.fnmatch_lines(["*The run stores 1 file(s), 38 B in all.*"])


def test_a_run_file_gets_its_files_in_a_directory_beside_it(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(test_x=make_eval_source(task=_IMAGE_TASK))
    run_file = tmp_path / "run.json"
    run_pytest(pytester, f"--evaltrack-run-file={run_file}").assert_outcomes(passed=1)
    image = _read_output(run_file)["image"]
    assert image == {
        "$binary": {
            "sha256": _SHA,
            "size": len(_PNG),
            "media_type": "image/png",
            "stored": True,
        }
    }
    assert (tmp_path / "run.json.files" / _SHA).read_bytes() == _PNG


def test_a_project_that_stores_no_files_keeps_the_fingerprint_only(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyprojecttoml("[tool.evaltrack]\nstore_files = false\n")
    pytester.makepyfile(test_x=make_eval_source(task=_IMAGE_TASK))
    run_file = tmp_path / "run.json"
    result = run_pytest(pytester, f"--evaltrack-run-file={run_file}")
    result.assert_outcomes(passed=1)
    assert _read_output(run_file)["image"] == {
        "$binary": {"sha256": _SHA, "size": len(_PNG), "media_type": "image/png"}
    }
    assert not (tmp_path / "run.json.files").exists()
    result.stdout.no_fnmatch_line("*The run stores*")


def test_a_file_over_the_limit_is_reported_and_not_stored(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(
        test_x=make_eval_source(task="return b'\\x00\\xff' * (600 * 1024)")
    )
    run_file = tmp_path / "run.json"
    result = run_pytest(pytester, f"--evaltrack-run-file={run_file}")
    result.assert_outcomes(passed=1)
    assert "stored" not in _read_output(run_file)["$binary"]  # pyright: ignore[reportOperatorIssue]
    result.stdout.fnmatch_lines(
        ["*1 file(s) larger than 1.0 MB are stored as a fingerprint*"]
    )


def test_workers_hand_their_files_to_the_session_that_saves(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(test_x=make_eval_source(task=_IMAGE_TASK))
    result = run_pytest(
        pytester, f"--evaltrack-repository={tmp_path / 'repo'}", "-n", "2"
    )
    result.assert_outcomes(passed=1)
    assert open_repository(str(tmp_path / "repo")).load_file(_SHA) == _PNG


_EVALUATOR_VIEW_CONFTEST = """\
import evaltrack.views
from evaltrack.views import blocks

def render(result):
    return evaltrack.views.View(
        summary="judge said " + str(result["value"]),
        blocks=[blocks.markdown(result["reason"] or "no reason")],
    )

evaltrack.views.register_evaluator("judge", evaluators=("_Evaluator",), render=render)
"""


def test_a_renderer_for_an_evaluator_stores_a_view_on_its_results(
    pytester: pytest.Pytester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The nested session runs in this process, so its registration would
    # outlive the test without a registry of its own.
    monkeypatch.setattr(view_registry, "_evaluator_registry", {})
    pytester.makeconftest(_EVALUATOR_VIEW_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(
            evaluator="return EvaluationReason(value=True, reason='it matches')"
        )
    )
    run_file = tmp_path / "run.json"
    run_pytest(pytester, f"--evaltrack-run-file={run_file}").assert_outcomes(passed=1)
    case = read_run(run_file)["tests"]["test_x.py::test_eval"]["cases"]["c"]
    assert case["attempts"][0]["results"]["_Evaluator"]["view"] == {
        "summary": "judge said True",
        "blocks": [{"type": "markdown", "text": "it matches"}],
        "renderer": "judge",
    }
