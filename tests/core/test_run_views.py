"""The views of a run are built beside the run, and the run holds none."""

import dataclasses
from typing import Any

import pytest

import evaltrack.views
from evaltrack.core import views as registry
from evaltrack.core.errors import UnsupportedSchemaError
from evaltrack.core.eval_round import RoundAttempt
from evaltrack.core.recorder import EvalRecorder
from evaltrack.core.run_record import dump_plain, dump_run_json, parse_run_json
from evaltrack.core.run_views import (
    RUN_VIEWS_SCHEMA_VERSION,
    TestViews,
    dump_run_views_json,
    parse_run_views_json,
)
from evaltrack.views import View, blocks

from ..factories import make_attempt, make_round

TICKET = "tests.core.test_run_views.Ticket"


@dataclasses.dataclass
class Ticket:
    id: int
    customer: str


@pytest.fixture(autouse=True)
def _own_registry(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    """Give each test its own copy of the process-wide registry."""
    monkeypatch.setattr(registry, "_registry", dict(registry._registry))  # pyright: ignore[reportPrivateUsage]


def _render_ticket(ticket: Any) -> View:
    return View(
        summary=f"#{ticket['id']}",
        blocks=[blocks.key_value({"Customer": ticket["customer"]})],
    )


def _record(*rounds: list[RoundAttempt]) -> EvalRecorder:
    recorder = EvalRecorder()
    for index, attempts in enumerate(rounds):
        recorder.add_round("t", make_round(attempts=attempts), continuing=index > 0)
    return recorder


def test_a_run_with_no_view_has_no_views() -> None:
    assert _record([make_attempt("c")]).to_run_views() is None


def test_the_stored_run_holds_no_view() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    recorder = _record([RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"))])
    assert recorder.to_run_views() is not None
    stored = dump_run_json(recorder.to_run_record())
    assert b"views" not in stored
    assert b"Customer" not in stored, "the blocks of the view stay out of the run"


def test_a_case_keeps_the_views_of_its_own_fields_and_an_attempt_its_output() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    attempts = [
        RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"), output=Ticket(n, "Bo"))
        for n in (2, 3)
    ]
    views = _record(attempts).to_run_views()
    assert views is not None
    case = views.tests["t"].cases["c"]
    assert set(case.views) == {"inputs"}, "the input's view is stored once per case"
    assert [a.views["output"].summary for a in case.attempts] == ["#2", "#3"]


def test_the_views_of_an_attempt_are_at_its_place_among_the_attempts_of_the_run() -> (
    None
):
    """A later round adds attempts to the case, and only the second has a view."""
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    recorder = _record(
        [RoundAttempt(case_id="c", inputs="x", output="plain")],
        [RoundAttempt(case_id="c", inputs="x", output=Ticket(7, "Bo"))],
    )
    views = recorder.to_run_views()
    assert views is not None
    case = views.tests["t"].cases["c"]
    run_case = recorder.to_run_record().tests["t"].cases["c"]
    assert len(case.attempts) == len(run_case.attempts) == 2
    assert case.attempts[0].views == {}
    assert case.attempts[1].views["output"].summary == "#7"


def test_a_case_with_no_view_has_no_entry() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    views = _record(
        [
            RoundAttempt(case_id="plain", inputs="x"),
            RoundAttempt(case_id="shown", inputs=Ticket(1, "Bo")),
        ]
    ).to_run_views()
    assert views is not None
    assert set(views.tests["t"].cases) == {"shown"}


def test_the_view_of_a_result_is_keyed_by_the_name_of_the_result() -> None:
    attempt = make_attempt("c", scores={"quality": 0.5}).model_copy(
        update={"result_views": {"quality": View(summary="half")}}
    )
    views = _record([attempt]).to_run_views()
    assert views is not None
    results = views.tests["t"].cases["c"].attempts[0].results
    assert results == {"quality": View(summary="half")}
    run = dump_plain(_record([attempt]).to_run_record())
    result = run["tests"]["t"]["cases"]["c"]["attempts"][0]["results"]["quality"]
    assert "view" not in result


def test_views_survive_a_stored_round_trip() -> None:
    evaltrack.views.register("ticket", native_types=(TICKET,), render=_render_ticket)
    recorder = _record([RoundAttempt(case_id="c", inputs=Ticket(1, "Bo"), output="ok")])
    views = recorder.to_run_views()
    assert views is not None
    assert views.run_id == recorder.id
    assert parse_run_views_json(dump_run_views_json(views)) == views
    run = parse_run_json(dump_run_json(recorder.to_run_record()))
    assert run.tests["t"].cases["c"].inputs == {"id": 1, "customer": "Bo"}


def test_views_holding_an_unknown_block_type_still_load() -> None:
    """A newer evaltrack can add a block type, and its views must open here."""
    view = View.model_validate(
        {"blocks": [{"type": "hologram", "depth": 3}], "added_later": True}
    )
    attempt = RoundAttempt(case_id="c", inputs="x", views={"inputs": view})
    views = _record([attempt]).to_run_views()
    assert views is not None
    loaded = parse_run_views_json(dump_run_views_json(views))
    stored = loaded.tests["t"].cases["c"].views["inputs"]
    assert stored.blocks == [{"type": "hologram", "depth": 3}]
    assert stored.model_extra == {"added_later": True}


def test_views_stored_under_another_schema_are_refused() -> None:
    views = _record(
        [RoundAttempt(case_id="c", inputs="x", views={"inputs": View(summary="s")})]
    ).to_run_views()
    assert views is not None
    newer = views.model_copy(
        update={"views_schema_version": RUN_VIEWS_SCHEMA_VERSION + 1}
    )
    with pytest.raises(UnsupportedSchemaError, match="views schema"):
        parse_run_views_json(dump_run_views_json(newer))


def test_a_test_another_recorder_built_brings_its_views() -> None:
    """As a pytest-xdist worker hands its tests to the controller."""
    worker = _record(
        [RoundAttempt(case_id="c", inputs="x", views={"inputs": View(summary="s")})]
    )
    controller = EvalRecorder()
    controller.add_recorded_test(
        "t", worker.build_recorded_test("t"), views=worker.build_test_views("t")
    )
    views = controller.to_run_views()
    assert views is not None
    assert views.run_id == controller.id
    assert views.tests["t"].cases["c"].views["inputs"].summary == "s"


def test_a_test_added_again_without_views_loses_the_earlier_ones() -> None:
    worker = _record([make_attempt("c")])
    controller = EvalRecorder()
    stale = TestViews.model_validate(
        {"cases": {"c": {"views": {"inputs": {"summary": "old"}}}}}
    )
    controller.add_recorded_test("t", worker.build_recorded_test("t"), views=stale)
    controller.add_recorded_test("t", worker.build_recorded_test("t"))
    assert controller.to_run_views() is None
