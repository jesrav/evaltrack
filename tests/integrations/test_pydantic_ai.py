"""`record_agent_runs` against real agent runs. The model is Pydantic AI's own
test model, so the messages have the shape the library gives them and no
network is needed.

Registration is process-wide, so every test here works on its own copy of it.
"""

import asyncio
from typing import Any

import pytest
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.models.test import TestModel

import evaltrack.integrations.pydantic_ai as pai
from evaltrack.core import converters as converter_registry
from evaltrack.core import views as view_registry
from evaltrack.core.eval_round import RoundAttempt
from evaltrack.core.user_values import to_stored_form


@pytest.fixture(autouse=True)
def _own_registries(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Give each test its own copy of the process-wide registries."""
    monkeypatch.setattr(
        converter_registry,
        "_registry",
        dict(converter_registry._registry),  # pyright: ignore[reportPrivateUsage]
    )
    monkeypatch.setattr(
        view_registry,
        "_registry",
        dict(view_registry._registry),  # pyright: ignore[reportPrivateUsage]
    )


def _run_agent(*, tool_result: str = "sunny", retry_once: bool = False) -> Any:
    agent = Agent(TestModel(), system_prompt="Answer briefly.")
    calls = 0

    @agent.tool_plain
    def weather(city: str) -> str:  # pyright: ignore[reportUnusedFunction]
        nonlocal calls
        calls += 1
        if retry_once and calls == 1:
            raise ModelRetry("try another city")
        return tool_result

    # Not `run_sync`, which leaves an event loop open. Python warns about it
    # when it frees the loop, which can be during another test.
    return asyncio.run(agent.run("What is the weather?"))


def _record(result: Any, **fields: Any) -> RoundAttempt:
    return RoundAttempt(case_id="c", output=result, **fields)


def _steps(attempt: RoundAttempt) -> list[dict[str, Any]]:
    return to_stored_form(attempt.details)["agent_run"]["steps"]


def test_the_output_stays_the_final_answer() -> None:
    """The same stored output as without the integration, so the steps never
    push the answer over a size limit."""
    result = _run_agent()
    without = _record(result)
    pai.record_agent_runs()
    recorded = _record(result)
    assert to_stored_form(recorded.output) == to_stored_form(without.output)
    assert to_stored_form(recorded.output) == {"output": result.output}


def test_the_steps_of_the_run_go_in_the_details_in_order() -> None:
    pai.record_agent_runs()
    steps = _steps(_record(_run_agent()))
    assert [step["kind"] for step in steps] == [
        "system",
        "user",
        "tool_call",
        "tool_result",
        "model",
    ]
    assert steps[0]["content"] == "Answer briefly."
    assert steps[1]["content"] == "What is the weather?"
    assert steps[2]["tool"] == "weather" and steps[2]["args"] == {"city": "a"}
    assert steps[3]["tool"] == "weather" and steps[3]["content"] == "sunny"
    assert steps[2]["tool_call_id"] == steps[3]["tool_call_id"]


def test_the_tokens_of_a_model_call_are_on_its_first_step() -> None:
    pai.record_agent_runs()
    attempt = _record(_run_agent())
    steps = _steps(attempt)
    assert steps[2]["input_tokens"] > 0 and steps[2]["output_tokens"] > 0
    assert "input_tokens" not in steps[3], "a tool result is not a model call"
    usage = to_stored_form(attempt.details)["agent_run"]["usage"]
    assert usage["requests"] == 2
    assert usage["input_tokens"] == steps[2]["input_tokens"] + steps[4]["input_tokens"]


def test_a_retry_is_a_step() -> None:
    pai.record_agent_runs()
    steps = _steps(_record(_run_agent(retry_once=True)))
    retries = [step for step in steps if step["kind"] == "retry"]
    assert len(retries) == 1
    assert retries[0]["tool"] == "weather"
    assert retries[0]["content"] == "try another city"


def test_a_long_tool_result_is_cut_and_says_how_much_is_left_out() -> None:
    pai.record_agent_runs(max_tool_result_chars=10)
    steps = _steps(_record(_run_agent(tool_result="x" * 25)))
    result = next(step for step in steps if step["kind"] == "tool_result")
    assert result["content"] == "x" * 10
    assert result["chars_left_out"] == 15


def test_a_short_tool_result_is_stored_whole() -> None:
    pai.record_agent_runs(max_tool_result_chars=10)
    steps = _steps(_record(_run_agent(tool_result="sunny")))
    result = next(step for step in steps if step["kind"] == "tool_result")
    assert result["content"] == "sunny" and "chars_left_out" not in result


def test_the_runners_own_details_are_kept_beside_the_run() -> None:
    pai.record_agent_runs()
    attempt = _record(_run_agent(), details={"trace_id": "abc"})
    assert attempt.details["trace_id"] == "abc"
    assert "agent_run" in attempt.details


def test_the_details_get_a_timeline_view() -> None:
    pai.record_agent_runs()
    attempt = _record(_run_agent(tool_result="x" * 5000))
    view = attempt.views["details"]
    assert view.summary == "1 tool call"
    assert view.renderer == "pydantic-ai"
    assert "output" not in attempt.views, "the answer is shown as it is"
    timeline = next(block for block in view.blocks if block["type"] == "steps")
    by_kind = {step["kind"]: step for step in timeline["steps"]}
    assert by_kind["system"]["collapsed"] is True, (
        "the system prompt repeats in every case, so it starts folded"
    )
    assert by_kind["tool_call"]["title"] == 'weather(city="a")'
    assert by_kind["tool_call"]["tokens"] > 0
    badges = [b for b in by_kind["tool_result"]["blocks"] if b["type"] == "badge"]
    assert badges and "1000 more characters not stored" in badges[0]["text"]


def test_a_value_that_is_no_agent_run_is_left_alone() -> None:
    pai.record_agent_runs()
    attempt = _record({"output": "plain"})
    assert attempt.details == {} and attempt.views == {}
