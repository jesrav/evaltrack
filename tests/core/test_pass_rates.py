"""What the marker's pass rates do to a round, and what they refuse."""

import pytest

from evaltrack.core.errors import EvalDefinitionError
from evaltrack.core.eval_round import AttemptErrorRecord, EvalRound, RoundAttempt
from evaltrack.core.pass_rates import (
    apply_pass_rates,
    raise_on_pass_rates_over_one_result,
    raise_on_unmatched_pass_rates,
)
from evaltrack.core.results import EvaluatorInfo, EvaluatorResult

from ..factories import FAKE_RUNNER

_RULES_FOUND = EvaluatorInfo(name="RulesFound")


def _assertion(
    value: bool, *, evaluator: EvaluatorInfo = _RULES_FOUND, reason: str | None = None
) -> EvaluatorResult:
    return EvaluatorResult(value=value, reason=reason, evaluator=evaluator)


def _round(*attempts: dict[str, EvaluatorResult]) -> EvalRound:
    """One attempt per dict of results, at cases named `c0`, `c1` and so on."""
    return EvalRound(
        runner=FAKE_RUNNER,
        attempts=[
            RoundAttempt(case_id=f"c{i}", results=results)
            for i, results in enumerate(attempts)
        ],
    )


def _fold(results: dict[str, EvaluatorResult], *, rate: float) -> RoundAttempt:
    [attempt] = apply_pass_rates(_round(results), {"RulesFound": rate}).attempts
    return attempt


_THREE_OF_FOUR = {
    "height": _assertion(True),
    "floors": _assertion(True),
    "roof": _assertion(False, reason="no roof rule returned"),
    "parking": _assertion(True),
}


class TestTheGate:
    def test_a_case_passes_when_the_share_that_passed_reaches_the_rate(self) -> None:
        assert _fold(_THREE_OF_FOUR, rate=0.75).passed is True

    def test_a_case_fails_when_the_share_that_passed_is_below_the_rate(self) -> None:
        assert _fold(_THREE_OF_FOUR, rate=0.8).passed is False

    def test_without_a_rate_every_assertion_still_decides(self) -> None:
        [attempt] = apply_pass_rates(_round(_THREE_OF_FOUR), {}).attempts
        assert attempt.passed is False

    def test_another_evaluators_assertion_still_decides_on_its_own(self) -> None:
        other = _assertion(False, evaluator=EvaluatorInfo(name="CitationsRight"))
        attempt = _fold({**_THREE_OF_FOUR, "cited": other}, rate=0.5)
        assert attempt.results["cited"].value is False
        assert attempt.passed is False

    def test_each_case_is_judged_on_its_own_assertions(self) -> None:
        eval_round = apply_pass_rates(
            _round(_THREE_OF_FOUR, {"height": _assertion(False)}), {"RulesFound": 0.75}
        )
        assert [a.passed for a in eval_round.attempts] == [True, False]


class TestTheRecordedScore:
    def test_the_assertions_become_one_score_named_after_the_evaluator(self) -> None:
        attempt = _fold(_THREE_OF_FOUR, rate=0.5)
        assert list(attempt.results) == ["RulesFound"]
        score = attempt.results["RulesFound"]
        assert (score.value, score.bar, score.marker_bar) == (0.75, 0.5, 0.5)
        assert score.reason == "3 of 4 passed"
        assert score.evaluator == _RULES_FOUND

    def test_each_assertion_is_kept_as_an_item_of_the_score(self) -> None:
        items = _fold(_THREE_OF_FOUR, rate=0.5).results["RulesFound"].details["items"]
        assert items[2] == {
            "status": "failed",
            "ok": False,
            "name": "roof",
            "reason": "no roof rule returned",
        }
        assert items[0] == {"status": "passed", "ok": True, "name": "height"}

    def test_what_an_assertion_carried_in_its_details_is_kept_on_its_item(
        self,
    ) -> None:
        detailed = EvaluatorResult(
            value=True, evaluator=_RULES_FOUND, details={"page": 23}
        )
        [item] = (
            _fold({"roof": detailed}, rate=1).results["RulesFound"].details["items"]
        )
        assert item["details"] == {"page": 23}

    def test_the_score_stands_where_the_evaluators_first_assertion_stood(self) -> None:
        other = EvaluatorInfo(name="Other")
        attempt = _fold(
            {
                "first": _assertion(True, evaluator=other),
                **_THREE_OF_FOUR,
                "last": _assertion(True, evaluator=other),
            },
            rate=0.5,
        )
        assert list(attempt.results) == ["first", "RulesFound", "last"]

    def test_instances_built_with_different_arguments_fold_under_the_name_alone(
        self,
    ) -> None:
        """One evaluator instance per item is the other way to judge a set."""
        attempt = _fold(
            {
                rule: _assertion(
                    True, evaluator=EvaluatorInfo(name="RulesFound", arguments=rule)
                )
                for rule in ("height", "floors")
            },
            rate=1,
        )
        assert attempt.results["RulesFound"].evaluator == _RULES_FOUND

    def test_an_attempt_without_the_evaluator_is_left_as_it_was(self) -> None:
        results = {"cited": _assertion(True, evaluator=EvaluatorInfo(name="Other"))}
        assert _fold(results, rate=0.5).results == results


class TestRefusals:
    def test_a_score_from_the_named_evaluator_is_refused(self) -> None:
        """A share of assertions has no place for a number."""
        results = {
            **_THREE_OF_FOUR,
            "recall": EvaluatorResult(value=0.75, evaluator=_RULES_FOUND),
        }
        with pytest.raises(EvalDefinitionError, match="the score.s. recall"):
            _fold(results, rate=0.5)

    def test_another_evaluators_result_under_the_evaluators_name_is_refused(
        self,
    ) -> None:
        """The score is recorded under the evaluator's name, so it would replace
        that result."""
        results = {
            **_THREE_OF_FOUR,
            "RulesFound": _assertion(True, evaluator=EvaluatorInfo(name="Other")),
        }
        with pytest.raises(EvalDefinitionError, match="result named 'RulesFound'"):
            _fold(results, rate=0.5)

    def test_a_rate_for_an_evaluator_no_case_has_a_result_from_is_refused(
        self,
    ) -> None:
        with pytest.raises(
            EvalDefinitionError, match="evaluators with results: RulesFound"
        ):
            raise_on_unmatched_pass_rates(_round(_THREE_OF_FOUR), {"RuleFound": 0.9})

    def test_a_rate_one_case_has_results_for_is_accepted(self) -> None:
        other = {"cited": _assertion(True, evaluator=EvaluatorInfo(name="Other"))}
        raise_on_unmatched_pass_rates(
            _round(_THREE_OF_FOUR, other), {"RulesFound": 0.9}
        )

    def test_a_crashed_round_is_not_reported_as_a_misnamed_rate(self) -> None:
        """A crash produces no results, and it is the error the reader needs."""
        crashed = EvalRound(
            runner=FAKE_RUNNER,
            attempts=[
                RoundAttempt(case_id="c", errors=[AttemptErrorRecord(message="boom")])
            ],
        )
        raise_on_unmatched_pass_rates(crashed, {"RulesFound": 0.9})

    def test_a_rate_for_an_evaluator_no_case_has_a_result_from_names_both_causes(
        self,
    ) -> None:
        """An evaluator that judged no items leaves no result, so the report
        cannot say the key is wrong."""
        with pytest.raises(EvalDefinitionError, match="with no assertions"):
            raise_on_unmatched_pass_rates(_round(_THREE_OF_FOUR), {"NoneInvented": 0.9})

    def test_a_rate_for_an_evaluator_with_one_bare_result_in_every_case_is_refused(
        self,
    ) -> None:
        """Such a rate passes exactly when the assertion does, so it gates
        nothing and is a mistake about what the evaluator returns."""
        bare = {"RulesFound": _assertion(True)}
        with pytest.raises(EvalDefinitionError, match="names RulesFound, which"):
            raise_on_pass_rates_over_one_result(_round(bare, bare), {"RulesFound": 0.9})

    def test_one_item_in_every_case_is_accepted(self) -> None:
        """How many items a case holds can depend on what the task returned."""
        one = {"returned height": _assertion(False)}
        raise_on_pass_rates_over_one_result(_round(one, one), {"RulesFound": 0.9})

    def test_one_bare_result_in_some_cases_is_accepted(self) -> None:
        raise_on_pass_rates_over_one_result(
            _round(_THREE_OF_FOUR, {"RulesFound": _assertion(True)}),
            {"RulesFound": 0.9},
        )

    def test_a_crashed_round_is_not_reported_as_a_rate_over_one_result(self) -> None:
        """An evaluator that raised can leave one result where it meant several."""
        crashed = EvalRound(
            runner=FAKE_RUNNER,
            attempts=[
                RoundAttempt(
                    case_id="c",
                    results={"RulesFound": _assertion(True)},
                    errors=[AttemptErrorRecord(message="boom", evaluator="RulesFound")],
                )
            ],
        )
        raise_on_pass_rates_over_one_result(crashed, {"RulesFound": 0.9})

    def test_the_evaluators_name_is_refused_in_a_case_it_has_no_results_for(
        self,
    ) -> None:
        """Otherwise one name is a share in one case and another evaluator's
        assertion in the next."""
        other = {"RulesFound": _assertion(True, evaluator=EvaluatorInfo(name="Other"))}
        with pytest.raises(EvalDefinitionError, match="case 'c1' has a result named"):
            apply_pass_rates(_round(_THREE_OF_FOUR, other), {"RulesFound": 0.5})
