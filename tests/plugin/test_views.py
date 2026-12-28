"""A renderer from a `conftest.py` or from the marker decides what view a real
pytest session saves next to a value."""

from pathlib import Path
from typing import Any

import pytest

from evaltrack.core import converters as converter_registry
from evaltrack.core import views as registry

from .helpers import make_eval_source, read_run, run_pytest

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


def _run_case(pytester: pytest.Pytester, tmp_path: Path, *args: str) -> dict[str, Any]:
    run_file = tmp_path / "run.json"
    result = run_pytest(pytester, f"--evaltrack-run-file={run_file}", *args)
    result.assert_outcomes(passed=1)
    return read_run(run_file)["tests"]["test_x.py::test_eval"]["cases"]["c"]


def test_a_renderer_from_conftest_stores_a_view_of_the_output(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_HEAVY, task="return Heavy(x)")
    )
    attempt = _run_case(pytester, tmp_path)["attempts"][0]
    assert attempt["output"] == {"answer": "x"}
    assert attempt["views"]["output"] == {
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
    case = _run_case(pytester, tmp_path)
    assert case["views"]["inputs"]["summary"] == "input x"
    assert case["views"]["inputs"]["renderer"] is None
    assert case["attempts"][0]["views"] == {}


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
    attempt = _run_case(pytester, tmp_path)["attempts"][0]
    assert attempt["views"]["output"]["summary"] == "from the marker"


def test_a_marker_renderer_that_raises_does_not_fail_the_eval(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makepyfile(
        test_x=make_eval_source(
            preamble=_RENDERERS,
            marker='@pytest.mark.evaltrack(views={"inputs": broken})',
        )
    )
    case = _run_case(pytester, tmp_path)
    assert case["views"] == {}
    assert case["inputs"] == "x"


def test_a_view_crosses_from_an_xdist_worker_into_the_run(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makeconftest(_CONFTEST)
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_HEAVY, task="return Heavy(x)")
    )
    attempt = _run_case(pytester, tmp_path, "-n", "1")["attempts"][0]
    assert attempt["views"]["output"]["summary"] == "x"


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


_AGENT = """\
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

_agent = Agent(TestModel(), system_prompt="Answer briefly.")

@_agent.tool_plain
def weather(city: str) -> str:
    return "sunny"
"""


def test_record_agent_runs_stores_the_steps_of_an_agent_a_task_returns(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    pytester.makeconftest(
        "import evaltrack.integrations.pydantic_ai as pai\n\npai.record_agent_runs()\n"
    )
    pytester.makepyfile(
        test_x=make_eval_source(preamble=_AGENT, task="return await _agent.run(x)")
    )
    attempt = _run_case(pytester, tmp_path)["attempts"][0]
    assert set(attempt["output"]) == {"output"}, "the output is the answer alone"
    kinds = [step["kind"] for step in attempt["details"]["agent_run"]["steps"]]
    assert kinds == ["system", "user", "tool_call", "tool_result", "model"]
    assert attempt["views"]["details"]["summary"] == "1 tool call"
