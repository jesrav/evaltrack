"""A real pytest session keeps the content of the files in a run's values, in
the repository or beside the run file."""

import hashlib
from pathlib import Path
from typing import Any

import pytest

from evaltrack.core import views as view_registry
from evaltrack.core.run_record import dump_run_json
from evaltrack.repositories import open_repository

from .helpers import make_eval_source, read_case_views, read_run, run_pytest

pytest_plugins = ["pytester"]

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x07" * 30
_SHA = hashlib.sha256(_PNG).hexdigest()

_IMAGE_TASK = f"return {{'answer': x, 'image': {_PNG!r}}}"


def _read_output(run_file: Path) -> dict[str, Any]:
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


def test_a_project_can_raise_the_size_of_the_files_it_stores(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyprojecttoml("[tool.evaltrack]\nmax_file_size_mb = 2\n")
    pytester.makepyfile(
        test_x=make_eval_source(task="return b'\\x00\\xff' * (600 * 1024)")
    )
    run_file = tmp_path / "run.json"
    result = run_pytest(pytester, f"--evaltrack-run-file={run_file}")
    result.assert_outcomes(passed=1)
    assert _read_output(run_file)["$binary"]["stored"] is True
    result.stdout.no_fnmatch_line("*larger than*")


def test_a_project_can_lower_the_size_of_the_files_it_stores(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyprojecttoml("[tool.evaltrack]\nmax_file_size_mb = 0.00001\n")
    pytester.makepyfile(test_x=make_eval_source(task=_IMAGE_TASK))
    run_file = tmp_path / "run.json"
    result = run_pytest(pytester, f"--evaltrack-run-file={run_file}")
    result.assert_outcomes(passed=1)
    assert "stored" not in _read_output(run_file)["image"]["$binary"]
    result.stdout.fnmatch_lines(["*1 file(s) larger than 10 B are stored*"])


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


_IMAGE_RENDERER = f"""\
import evaltrack.views
from evaltrack.views import blocks

def render_image(value):
    return evaltrack.views.View(blocks=[blocks.image({_PNG!r})])
"""


def test_a_file_that_only_a_view_names_is_stored(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """A renderer can make an image that no value of the run holds."""
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_IMAGE_RENDERER,
            marker='@pytest.mark.evaltrack(views={"output": render_image})',
        )
    )
    repo_dir = tmp_path / "repo"
    run_pytest(pytester, f"--evaltrack-repository={repo_dir}").assert_outcomes(passed=1)
    repo = open_repository(str(repo_dir))
    (summary,) = repo.list_runs()
    run = repo.load_run(summary.id)
    assert run is not None
    assert _SHA not in dump_run_json(run).decode(), "no value of the run holds it"
    assert repo.load_file(_SHA) == _PNG


def test_a_file_that_only_a_view_names_travels_beside_a_run_file(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_IMAGE_RENDERER,
            marker='@pytest.mark.evaltrack(views={"output": render_image})',
        )
    )
    run_file = tmp_path / "run.json"
    run_pytest(pytester, f"--evaltrack-run-file={run_file}").assert_outcomes(passed=1)
    assert (tmp_path / "run.json.files" / _SHA).read_bytes() == _PNG


_EVALUATOR_VIEW_CONFTEST = """\
import evaltrack.views
from evaltrack.views import blocks

def render(result, *, attempt):
    return evaltrack.views.View(
        summary="judge said " + str(result["value"]) + " of " + attempt["output"],
        blocks=[
            blocks.markdown(result["reason"] or "no reason"),
            blocks.key_value(result["details"]),
        ],
    )

evaltrack.views.register_evaluator("judge", evaluators=("_Evaluator",), render=render)
"""

_DETAILED_EVALUATOR = """\
add_result_details(ctx, "_Evaluator", details={"compared": [ctx.output, ctx.expected_output]})
return EvaluationReason(value=True, reason="it matches")
"""

_IMPORT_ADD = "from evaltrack.translators.pydantic_evals import add_result_details"


def test_a_renderer_for_an_evaluator_gets_the_result_its_details_and_the_attempt(
    pytester: pytest.Pytester, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The nested session runs in this process, so its registration would
    # outlive the test without a registry of its own.
    monkeypatch.setattr(view_registry, "_evaluator_registry", {})
    pytester.makeconftest(_EVALUATOR_VIEW_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_IMPORT_ADD, evaluator=_DETAILED_EVALUATOR)
    )
    run_file = tmp_path / "run.json"
    run_pytest(pytester, f"--evaltrack-run-file={run_file}").assert_outcomes(passed=1)
    case = read_run(run_file)["tests"]["test_x.py::test_eval"]["cases"]["c"]
    attempt = case["attempts"][0]
    result = attempt["results"]["_Evaluator"]
    assert result["details"] == {"compared": ["x", "x"]}
    assert "view" not in result, "the run itself holds no view"
    views = read_case_views(run_file)
    assert views is not None
    assert views["attempts"][0]["results"]["_Evaluator"] == {
        "summary": "judge said True of x",
        "blocks": [
            {"type": "markdown", "text": "it matches"},
            {
                "type": "key_value",
                "items": [{"label": "compared", "value": ["x", "x"]}],
            },
        ],
        "renderer": "judge",
    }
    assert "attributes" not in attempt["details"], (
        "the details of a result are stored on the result only"
    )


def test_details_for_a_result_that_no_evaluator_returned_are_refused(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_IMPORT_ADD,
            evaluator='add_result_details(ctx, "Typo", details={"a": 1})\nreturn True',
        )
    )
    result = run_pytest(pytester)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        [
            "*add_result_details named 'Typo' on case 'c'*results of the case are _Evaluator*"
        ]
    )
