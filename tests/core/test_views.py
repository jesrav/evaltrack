"""A value of a registered type gets a view, stored next to the value.

Registration is process-wide, so every test here works on its own copy of it.
"""

import dataclasses
import logging
from typing import Any

import pytest

import evaltrack.converters
import evaltrack.views
from evaltrack.core import converters as converter_registry
from evaltrack.core import views as registry
from evaltrack.core.eval_round import RoundAttempt
from evaltrack.core.projection import build_case_records
from evaltrack.core.recorder import EvalRecorder
from evaltrack.core.run_record import RunRecord, dump_run_json, parse_run_json
from evaltrack.views import View, blocks

from ..factories import make_round

TICKET = "tests.core.test_views.Ticket"


@dataclasses.dataclass
class Ticket:
    id: int
    customer: str
    _session: str = "internal"


class UrgentTicket(Ticket):
    pass


@pytest.fixture(autouse=True)
def _own_registries(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Give each test its own copy of the process-wide registries."""
    monkeypatch.setattr(registry, "_registry", dict(registry._registry))  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        converter_registry,
        "_registry",
        dict(converter_registry._registry),  # pyright: ignore[reportPrivateUsage]
    )


def _record(attempt: RoundAttempt) -> RunRecord:
    recorder = EvalRecorder()
    recorder.add_round("t", make_round(attempts=[attempt]))
    return recorder.to_run_record()


def _render_ticket(ticket: Any) -> View:
    return View(
        summary=f"#{ticket['id']}",
        blocks=[blocks.key_value({"Customer": ticket["customer"]})],
    )


def test_a_registered_type_gets_a_view_next_to_its_value() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    attempt = RoundAttempt(case_id="c", inputs=Ticket(4711, "Bo"))
    assert attempt.views["inputs"].summary == "#4711"
    assert attempt.views["inputs"].blocks == [
        {"type": "key_value", "items": [{"label": "Customer", "value": "Bo"}]}
    ]
    assert attempt.inputs == {"id": 4711, "customer": "Bo"}, (
        "the value is stored as it is without a view"
    )


def test_a_view_names_the_renderer_that_made_it() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    attempt = RoundAttempt(case_id="c", output=Ticket(1, "Bo"))
    assert attempt.views["output"].renderer == "ticket"


def test_a_subclass_of_a_registered_type_is_rendered() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    attempt = RoundAttempt(case_id="c", inputs=UrgentTicket(7, "Bo"))
    assert attempt.views["inputs"].summary == "#7"


def test_an_unregistered_type_gets_no_view() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    attempt = RoundAttempt(case_id="c", inputs={"id": 1, "customer": "Bo"})
    assert attempt.views == {}


def test_the_renderer_gets_the_value_as_the_run_stores_it() -> None:
    """Plain data, without the private field the run leaves out, so a view can
    show nothing that the stored value does not hold."""
    seen: list[Any] = []

    def render(value: Any) -> View:
        seen.append(value)
        return View()

    evaltrack.views.register("ticket", native_types=(TICKET,), render=render)
    RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"))
    assert seen == [{"id": 1, "customer": "Bo"}]


def test_the_renderer_runs_after_the_converter_for_the_type() -> None:
    calls: list[str] = []

    def convert(ticket: Any) -> Any:
        calls.append("convert")
        return {"ticket": ticket.id}

    def render(value: Any) -> View:
        calls.append("render")
        return View(summary=str(value["ticket"]))

    evaltrack.converters.register("ticket", native_types=(TICKET,), convert=convert)
    evaltrack.views.register("ticket", native_types=(TICKET,), render=render)
    attempt = RoundAttempt(case_id="c", output=Ticket(9, "Bo"))
    assert attempt.output == {"ticket": 9}
    assert attempt.views["output"].summary == "9"
    assert calls == ["convert", "render"], "the converter must run once, and first"


def test_a_renderer_that_raises_gives_no_view_and_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(value: Any) -> View:
        raise KeyError("customer")

    evaltrack.views.register("ticket", native_types=(TICKET,), render=broken)
    with caplog.at_level(logging.WARNING):
        attempt = RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"))
    assert attempt.views == {}
    assert attempt.inputs == {"id": 1, "customer": "Bo"}
    assert "'ticket' renderer raised" in caplog.text


def test_a_renderer_that_returns_no_view_gives_no_view_and_a_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    evaltrack.views.register(
        "ticket",
        native_types=(TICKET,),
        render=lambda value: [blocks.markdown("hi")],  # pyright: ignore[reportArgumentType]
    )
    with caplog.at_level(logging.WARNING):
        attempt = RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"))
    assert attempt.views == {}
    assert "returned list" in caplog.text


def test_a_view_given_on_the_attempt_is_kept_over_the_registered_one() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    given = View(summary="mine")
    attempt = RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"), views={"inputs": given})
    assert attempt.views["inputs"].summary == "mine"


def test_register_refuses_no_native_types() -> None:
    with pytest.raises(ValueError, match="names no native_types"):
        evaltrack.views.register("ticket", native_types=(), render=_render_ticket)


def test_register_refuses_a_type_another_renderer_claims() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    with pytest.raises(ValueError, match="'ticket' renderer already claims"):
        evaltrack.views.register("other", native_types=(TICKET,), render=_render_ticket)


def test_registering_under_the_same_name_replaces_the_renderer() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    evaltrack.views.register(
        "ticket", native_types=(TICKET,), render=lambda value: View(summary="new")
    )
    attempt = RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"))
    assert attempt.views["inputs"].summary == "new"


def test_a_case_keeps_the_views_of_its_own_fields_and_an_attempt_its_output() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    attempts = [
        RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"), output=Ticket(n, "Bo"))
        for n in (2, 3)
    ]
    case = build_case_records([make_round(attempts=attempts)])["c"]
    assert set(case.views) == {"inputs"}, "the input's view is stored once per case"
    assert [a.views["output"].summary for a in case.attempts] == ["#2", "#3"]


def test_views_survive_a_stored_run_round_trip() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    attempt = RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"), output="ok")
    run = _record(attempt)
    loaded = parse_run_json(dump_run_json(run))
    assert loaded == run
    case = next(iter(loaded.tests.values())).cases["c"]
    assert case.views["inputs"].summary == "#1"
    assert case.inputs == {"id": 1, "customer": "Bo"}


def test_a_run_holding_an_unknown_block_type_still_loads() -> None:
    """A newer evaltrack can add a block type, and its runs must open here."""
    view = View.model_validate(
        {"blocks": [{"type": "hologram", "depth": 3}], "added_later": True}
    )
    attempt = RoundAttempt(case_id="c", inputs="x", views={"inputs": view})
    run = _record(attempt)
    loaded = parse_run_json(dump_run_json(run))
    stored = next(iter(loaded.tests.values())).cases["c"].views["inputs"]
    assert stored.blocks == [{"type": "hologram", "depth": 3}]
    assert stored.model_extra == {"added_later": True}


def test_bytes_in_a_block_are_fingerprinted_like_any_stored_value() -> None:
    view = View(blocks=[blocks.key_value({"file": b"\xff\xfe"})])
    assert "$binary" in view.blocks[0]["items"][0]["value"]


def test_render_details_renders_the_details_of_an_attempt_with_that_output() -> None:
    """With a converter that sets part of the output apart, the renderer of the
    type shows that part where the run stores it."""
    evaltrack.converters.register(
        "ticket",
        native_types=(TICKET,),
        convert=lambda ticket: evaltrack.converters.Converted(
            value=ticket.id, details={"customer": ticket.customer}
        ),
    )
    evaltrack.views.register(
        "ticket",
        native_types=(TICKET,),
        render_details=lambda details: View(summary=details["customer"]),
    )
    attempt = RoundAttempt(case_id="c", output=Ticket(1, "Bo"), details={"k": 1})
    assert attempt.views["details"].summary == "Bo"
    assert "output" not in attempt.views
    assert attempt.details == {"k": 1, "customer": "Bo"}


def test_register_refuses_a_renderer_that_renders_nothing() -> None:
    with pytest.raises(ValueError, match="neither render= nor render_details="):
        evaltrack.views.register("ticket", native_types=(TICKET,))


# --- renderers for the results of an evaluator ---


@pytest.fixture
def evaluator_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(registry, "_evaluator_registry", {})


_ATTEMPT = {"case_id": "c", "inputs": "in", "output": {"answer": "out"}}


def _render_result(result: Any, *, attempt: Any) -> View:
    return View(
        summary=f"{result['evaluator']['name']}: {result['value']} "
        f"for {attempt['output']['answer']}"
    )


def _view_of(result: Any, *, evaluator: str) -> View | None:
    return registry.render_evaluator_result(
        result, evaluator=evaluator, attempt=lambda: _ATTEMPT
    )


@pytest.mark.usefixtures("evaluator_registry")
def test_a_result_gets_the_view_of_the_renderer_that_claims_its_evaluator() -> None:
    registry.register_evaluator("judge", evaluators=("Judge",), render=_render_result)
    result = {"value": 0.5, "reason": None, "evaluator": {"name": "Judge"}}
    assert _view_of(result, evaluator="Judge") == View(
        summary="Judge: 0.5 for out", renderer="judge"
    )
    assert _view_of(result, evaluator="Other") is None


@pytest.mark.usefixtures("evaluator_registry")
def test_the_attempt_is_read_only_for_an_evaluator_with_a_renderer() -> None:
    def never() -> Any:
        raise AssertionError("no renderer claims the evaluator")

    assert (
        registry.render_evaluator_result({}, evaluator="Judge", attempt=never) is None
    )


@pytest.mark.usefixtures("evaluator_registry")
def test_an_evaluator_renderer_that_raises_gives_no_view() -> None:
    def broken(result: Any, *, attempt: Any) -> View:
        raise RuntimeError("no")

    registry.register_evaluator("judge", evaluators=("Judge",), render=broken)
    assert _view_of({}, evaluator="Judge") is None


@pytest.mark.usefixtures("evaluator_registry")
def test_two_renderers_cannot_claim_one_evaluator() -> None:
    registry.register_evaluator("judge", evaluators=("Judge",), render=_render_result)
    with pytest.raises(ValueError, match="already claims"):
        registry.register_evaluator(
            "other", evaluators=("Judge",), render=_render_result
        )
    # The same name replaces its own registration.
    registry.register_evaluator(
        "judge", evaluators=("Judge", "Grader"), render=_render_result
    )


@pytest.mark.usefixtures("evaluator_registry")
def test_a_renderer_must_name_an_evaluator() -> None:
    with pytest.raises(ValueError, match="names no evaluators"):
        registry.register_evaluator("judge", evaluators=(), render=_render_result)
