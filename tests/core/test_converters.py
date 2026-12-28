"""A value of a registered type is stored as its converter returns it.

Registration is process-wide, so every test here works on its own copy of it.
"""

import dataclasses
import logging
from typing import Any

import pytest
from pydantic import BaseModel

from evaltrack.converters import Converted, register
from evaltrack.core import converters as registry
from evaltrack.core.eval_round import RoundAttempt
from evaltrack.core.user_values import UserValue

HEAVY = "tests.core.test_converters.Heavy"
RUN_WITH_STATE = "tests.core.test_converters.RunWithState"


class Heavy:
    """An object like the result of an agent framework, with the answer and
    much more."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.state = "x" * 10_000


class SpecialHeavy(Heavy):
    pass


class _Holder(BaseModel):
    value: UserValue


@pytest.fixture(autouse=True)
def _own_registry(  # pyright: ignore[reportUnusedFunction]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Give each test its own copy of the process-wide registry."""
    monkeypatch.setattr(registry, "_registry", dict(registry._registry))  # pyright: ignore[reportPrivateUsage]


def _answer_of(value: Any) -> Any:
    return {"answer": value.answer}


def test_a_registered_type_is_stored_as_the_converter_returns_it() -> None:
    register("heavy", native_types=(HEAVY,), convert=_answer_of)
    attempt = RoundAttempt(case_id="c", output=Heavy("yes"))
    assert attempt.output == {"answer": "yes"}


def test_a_subclass_of_a_registered_type_is_converted() -> None:
    register("heavy", native_types=(HEAVY,), convert=_answer_of)
    assert _Holder(value=SpecialHeavy("yes")).value == {"answer": "yes"}


def test_an_unregistered_type_is_left_alone() -> None:
    register("heavy", native_types=(HEAVY,), convert=_answer_of)
    value = {"answer": "yes"}
    assert _Holder(value=value).value is value


def test_what_a_converter_returns_still_degrades() -> None:
    register("heavy", native_types=(HEAVY,), convert=lambda v: {"blob": b"\xff"})
    stored = _Holder(value=Heavy("yes")).value
    assert "$binary" in stored["blob"], "undumpable bytes were not fingerprinted"


def test_a_converter_that_raises_leaves_the_value_as_it_is(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def broken(value: Any) -> Any:
        raise AttributeError("renamed in a later release")

    register("heavy", native_types=(HEAVY,), convert=broken)
    value = Heavy("yes")
    with caplog.at_level(logging.WARNING):
        assert _Holder(value=value).value is value
    assert "'heavy' converter raised" in caplog.text


@dataclasses.dataclass
class RunWithState:
    """A result that keeps what a converter wants in a private field."""

    output: str
    _calls: list[str]


def test_a_converter_gets_the_value_before_its_private_fields_are_dropped() -> None:
    register(
        "run",
        native_types=(RUN_WITH_STATE,),
        convert=lambda v: {"output": v.output, "calls": v._calls},
    )
    stored = _Holder(value=RunWithState(output="yes", _calls=["search"])).value
    assert stored == {"output": "yes", "calls": ["search"]}


def test_registering_again_under_the_same_name_replaces() -> None:
    register("heavy", native_types=(HEAVY,), convert=_answer_of)
    register("heavy", native_types=(HEAVY,), convert=lambda v: "replaced")
    assert _Holder(value=Heavy("yes")).value == "replaced"


def test_a_second_name_cannot_claim_a_registered_type() -> None:
    register("heavy", native_types=(HEAVY,), convert=_answer_of)
    with pytest.raises(ValueError, match="already claims"):
        register("other", native_types=(HEAVY,), convert=_answer_of)


def test_a_converter_needs_a_type() -> None:
    with pytest.raises(ValueError, match="names no native_types"):
        register("heavy", native_types=(), convert=_answer_of)


def _answer_and_state(value: Any) -> Converted:
    return Converted(value={"answer": value.answer}, details={"state": value.state})


def test_a_converter_can_set_part_of_an_output_apart_into_the_details() -> None:
    register("heavy", native_types=(HEAVY,), convert=_answer_and_state)
    attempt = RoundAttempt(case_id="c", output=Heavy("yes"))
    assert attempt.output == {"answer": "yes"}
    assert attempt.details == {"state": "x" * 10_000}


def test_the_part_set_apart_joins_the_runners_details_and_wins_a_shared_key() -> None:
    register("heavy", native_types=(HEAVY,), convert=_answer_and_state)
    attempt = RoundAttempt(
        case_id="c", output=Heavy("yes"), details={"trace_id": "t", "state": "old"}
    )
    assert attempt.details == {"trace_id": "t", "state": "x" * 10_000}


def test_the_part_set_apart_is_dropped_for_a_value_that_is_no_output() -> None:
    """Only an attempt has details, so an input keeps the value alone."""
    register("heavy", native_types=(HEAVY,), convert=_answer_and_state)
    attempt = RoundAttempt(case_id="c", inputs=Heavy("yes"))
    assert attempt.inputs == {"answer": "yes"}
    assert attempt.details == {}
