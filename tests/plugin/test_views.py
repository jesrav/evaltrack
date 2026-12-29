"""A renderer from a `conftest.py` or from the marker decides what view a real
pytest session saves beside the run."""

from pathlib import Path
from typing import Any

import pytest

from evaltrack.core import converters as converter_registry
from evaltrack.core import views as registry
from evaltrack.repositories import open_repository

from .helpers import make_eval_source, read_case_views, read_run, run_pytest

pytest_plugins = ["pytester"]

_CONFTEST = """\
import evaltrack.views
from evaltrack.views import blocks

evaltrack.views.register(
    "heavy",
    native_types=("test_x.Heavy",),
    render=lambda value: evaltrack.views.View(
        summary=value["answer"], blocks=[blocks.markdown(value["answer"])]
    ),
)
"""

_HEAVY = """\
import dataclasses

@dataclasses.dataclass
class Heavy:
    answer: str
"""

_RENDERERS = """\
import evaltrack.views

def render_input(value):
    return evaltrack.views.View(summary="input " + value)

def render_output(value):
    return evaltrack.views.View(summary="from the marker")

def broken(value):
    raise RuntimeError("no")
"""


@pytest.fixture(autouse=True)
def _own_registry(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The nested session runs in this process, so its registration would
    outlive the test without a copy of the registry."""
    monkeypatch.setattr(registry, "_registry", dict(registry._registry))  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        converter_registry,
        "_registry",
        dict(converter_registry._registry),  # pyright: ignore[reportPrivateUsage]
    )


def _run_case(
    pytester: pytest.Pytester, tmp_path: Path, *args: str
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The case a session stored, and the views it stored of the case."""
    run_file = tmp_path / "run.json"
    result = run_pytest(pytester, f"--evaltrack-run-file={run_file}", *args)
    result.assert_outcomes(passed=1)
    case = read_run(run_file)["tests"]["test_x.py::test_eval"]["cases"]["c"]
    return case, read_case_views(run_file)


def test_a_renderer_from_conftest_stores_a_view_of_the_output(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_HEAVY, task="return Heavy(x)")
    )
    case, views = _run_case(pytester, tmp_path)
    assert case["attempts"][0]["output"] == {"answer": "x"}
    assert "views" not in case["attempts"][0], "the run itself holds no view"
    assert views is not None
    assert views["attempts"][0]["views"]["output"] == {
        "summary": "x",
        "blocks": [{"type": "markdown", "text": "x"}],
        "renderer": "heavy",
    }


def test_the_markers_views_render_one_field_whatever_its_type(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_RENDERERS,
            marker='@pytest.mark.evaltrack(views={"inputs": render_input})',
        )
    )
    _, views = _run_case(pytester, tmp_path)
    assert views is not None
    assert views["views"]["inputs"]["summary"] == "input x"
    assert views["views"]["inputs"]["renderer"] is None
    assert views["attempts"][0]["views"] == {}


def test_the_markers_view_wins_over_the_registered_renderer(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_HEAVY + _RENDERERS,
            task="return Heavy(x)",
            marker='@pytest.mark.evaltrack(views={"output": render_output})',
        )
    )
    _, views = _run_case(pytester, tmp_path)
    assert views is not None
    assert views["attempts"][0]["views"]["output"]["summary"] == "from the marker"


def test_a_marker_renderer_that_raises_does_not_fail_the_eval(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_RENDERERS,
            marker='@pytest.mark.evaltrack(views={"inputs": broken})',
        )
    )
    case, views = _run_case(pytester, tmp_path)
    assert views is None, "a run with no view stores no views"
    assert case["inputs"] == "x"


def test_a_view_crosses_from_an_xdist_worker_into_the_run(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_HEAVY, task="return Heavy(x)")
    )
    _, views = _run_case(pytester, tmp_path, "-n", "1")
    assert views is not None
    assert views["attempts"][0]["views"]["output"]["summary"] == "x"


def test_a_repository_gets_the_views_beside_the_run(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_HEAVY, task="return Heavy(x)")
    )
    repo_dir = tmp_path / "repo"
    run_pytest(pytester, f"--evaltrack-repository={repo_dir}").assert_outcomes(passed=1)
    repo = open_repository(str(repo_dir))
    (summary,) = repo.list_runs()
    views = repo.load_views(summary.id)
    assert views is not None
    attempt = views.tests["test_x.py::test_eval"].cases["c"].attempts[0]
    assert attempt.views["output"].summary == "x"


def test_a_run_file_written_again_without_views_drops_the_earlier_ones(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """The file of views beside a run file belongs to the run in it."""
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_HEAVY, task="return Heavy(x)")
    )
    _, views = _run_case(pytester, tmp_path)
    assert views is not None
    pytester.makepyfile(test_x=make_eval_source())
    _, views = _run_case(pytester, tmp_path, "-p", "no:cacheprovider")
    assert views is None


def test_views_for_an_unknown_field_abort_the_session(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_RENDERERS,
            marker='@pytest.mark.evaltrack(views={"input": render_input})',
        )
    )
    result = run_pytest(pytester)
    assert result.ret != 0, "a misspelled field must not pass silently"
    result.stderr.fnmatch_lines(["*views.input*"])
