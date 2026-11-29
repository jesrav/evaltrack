"""What the marker's pass rates do to a round, and what they refuse."""

import pytest

from evaltrack.core.errors import EvalDefinitionError
from evaltrack.core.eval_round import AttemptErrorRecord, EvalRound, RoundAttempt
from evaltrack.core.pass_rates import (
    apply_pass_rates,
    raise_on_cases_without_pass_rate_results,
    raise_on_unmatched_pass_rates,
)
from evaltrack.core.results import EvaluatorInfo, EvaluatorResult

from ..factories import FAKE_RUNNER

_RULES_FOUND = EvaluatorInfo(name="RulesFound")


def _assertion(
    value: bool, *, evaluator: EvaluatorInfo = _RULES_FOUND, reason: str | None = None
) -> EvaluatorResult:
    return EvaluatorResult(value=value, reason=reason, evaluator=evaluator)


def _credit(value: float, *, reason: str | None = None) -> EvaluatorResult:
    return EvaluatorResult(value=value, reason=reason, evaluator=_RULES_FOUND)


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

    @pytest.mark.parametrize("value", [True, False])
    def test_a_single_assertion_decides_its_case(self, value: bool) -> None:
        """An evaluator that judges what the task returned may get one item."""
        attempt = _fold({"height": _assertion(value)}, rate=0.5)
        assert attempt.results["RulesFound"].value == float(value)
        assert attempt.passed is value

    def test_a_rate_of_zero_passes_a_case_in_which_every_item_failed(self) -> None:
        """It records the share for an evaluator whose level is not decided."""
        attempt = _fold({"height": _assertion(False)}, rate=0)
        assert attempt.results["RulesFound"].value == 0.0
        assert attempt.passed is True

    def test_an_item_passed_in_part_counts_as_its_credit(self) -> None:
        results = {**_THREE_OF_FOUR, "roof": _credit(0.5)}
        assert _fold(results, rate=0.875).passed is True
        assert _fold(results, rate=0.9).passed is False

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
        assert score.reason == "3 of 4 passed, failed: roof"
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

    def test_an_item_passed_in_part_is_kept_with_its_credit(self) -> None:
        results = {
            **_THREE_OF_FOUR,
            "use": _credit(0.5, reason="surfaced as text"),
            "pitch": _credit(1.0),
            "fence": _credit(0.0),
        }
        score = _fold(results, rate=0.5).results["RulesFound"]
        assert score.value == 4.5 / 7
        assert score.reason == "4 of 7 passed, in part: use, failed: roof, fence"
        assert score.details["items"][4:] == [
            {
                "status": "partial",
                "credit": 0.5,
                "name": "use",
                "reason": "surfaced as text",
            },
            {"status": "passed", "ok": True, "name": "pitch"},
            {"status": "failed", "ok": False, "name": "fence"},
        ]

    def test_the_reason_names_the_failed_items_that_fit_and_counts_the_rest(
        self,
    ) -> None:
        results = {f"expected rule {i:030}": _assertion(False) for i in range(7)}
        reason = _fold(results, rate=0.5).results["RulesFound"].reason
        assert reason == (
            f"0 of 7 passed, failed: expected rule {0:030}, expected rule {1:030}"
            " and 5 more"
        )

    def test_the_reason_names_every_failed_item_when_they_all_fit(self) -> None:
        results = {f"rule {i}": _assertion(False) for i in range(7)}
        reason = _fold(results, rate=0.5).results["RulesFound"].reason
        assert reason == (
            "0 of 7 passed, failed: rule 0, rule 1, rule 2, rule 3, rule 4, rule 5,"
            " rule 6"
        )

    def test_a_failed_item_longer_than_the_reason_allows_is_still_named(
        self,
    ) -> None:
        long_name = "expected " + "x" * 200
        results = {long_name: _assertion(False), "other": _assertion(False)}
        reason = _fold(results, rate=0.5).results["RulesFound"].reason
        assert reason == f"0 of 2 passed, failed: {long_name} and 1 more"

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
    @pytest.mark.parametrize("value", [1.5, -0.25, 42.0])
    def test_a_number_outside_zero_to_one_is_refused(self, value: float) -> None:
        """It is a score of its own, not a share of a passed assertion."""
        results = {**_THREE_OF_FOUR, "rules returned": _credit(value)}
        with pytest.raises(EvalDefinitionError, match="outside 0 to 1 for rules ret"):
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
        with pytest.raises(EvalDefinitionError, match="evaluators: RulesFound"):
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

    def test_a_case_the_named_evaluator_gave_no_result_is_refused(self) -> None:
        """Left alone, the case passes on its other results, unjudged by the
        evaluator the rate names."""
        other = {"cited": _assertion(True, evaluator=EvaluatorInfo(name="Other"))}
        with pytest.raises(EvalDefinitionError, match="RulesFound for 'c1'"):
            raise_on_cases_without_pass_rate_results(
                _round(_THREE_OF_FOUR, other), {"RulesFound": 0.9}
            )

    def test_a_round_in_which_every_case_has_a_result_is_accepted(self) -> None:
        raise_on_cases_without_pass_rate_results(
            _round(_THREE_OF_FOUR, {"height": _assertion(True)}), {"RulesFound": 0.9}
        )

    def test_a_crashed_case_is_not_reported_as_given_no_result(self) -> None:
        crashed = RoundAttempt(
            case_id="crashed", errors=[AttemptErrorRecord(message="boom")]
        )
        eval_round = EvalRound(
            runner=FAKE_RUNNER,
            attempts=[RoundAttempt(case_id="c", results=_THREE_OF_FOUR), crashed],
        )
        raise_on_cases_without_pass_rate_results(eval_round, {"RulesFound": 0.9})
