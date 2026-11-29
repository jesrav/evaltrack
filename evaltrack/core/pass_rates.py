"""What the marker's pass rates do to a round.

An evaluator that judges a set of items answers with one assertion per item.
Gated one by one, a single item fails the case. `evaluator_pass_rates` names such an
evaluator and the share of its assertions that must pass.

`apply_pass_rates` folds those assertions into one score per attempt, named
after the evaluator, with the rate as its bar. The assertions become the
score's `details["items"]`. So the gate still decides on every result, and a
run stores nothing it did not store before.
"""

from collections import Counter
from typing import Any

from evaltrack.core.errors import EvalDefinitionError
from evaltrack.core.eval_round import EvalRound, RoundAttempt
from evaltrack.core.results import EvaluatorInfo, EvaluatorResult


def raise_on_unmatched_pass_rates(
    eval_round: EvalRound, marker_pass_rates: dict[str, float]
) -> None:
    """Every `evaluator_pass_rates` entry must name an evaluator some case has a result
    from."""
    __tracebackhide__ = True
    produced = {
        result.evaluator.name
        for attempt in eval_round.attempts
        for result in attempt.results.values()
    }
    unmatched = sorted(name for name in marker_pass_rates if name not in produced)
    # A crash produces no results, so every rate looks misnamed. The caller
    # raises the crash after this, and a report about the rates first hides it.
    crashed = any(attempt.errored for attempt in eval_round.attempts)
    if not unmatched or crashed:
        return
    named = ", ".join(sorted(produced)) or "none"
    raise EvalDefinitionError(
        f"pass rate(s) {', '.join(unmatched)} name an evaluator no case has a "
        f"result from (evaluators: {named}). The key is the evaluator's own "
        "name, not the name of one of its results."
    )


def raise_on_cases_without_pass_rate_results(
    eval_round: EvalRound, marker_pass_rates: dict[str, float]
) -> None:
    """Refuse a case that a named evaluator gave no result.

    A share of no assertions is no number, so the rate has nothing to gate on
    there, and the case would pass on the evaluator's silence.
    """
    __tracebackhide__ = True
    silent: dict[str, list[str]] = {}
    for attempt in eval_round.attempts:
        # An evaluator that raised has no results either, and the crash is
        # what the reader needs.
        if attempt.errored:
            continue
        answered = {result.evaluator.name for result in attempt.results.values()}
        for name in marker_pass_rates:
            if name not in answered and attempt.case_id not in silent.get(name, []):
                silent.setdefault(name, []).append(attempt.case_id)
    if silent:
        described = "; ".join(
            f"{name} for {', '.join(map(repr, case_ids))}"
            for name, case_ids in sorted(silent.items())
        )
        raise EvalDefinitionError(
            "evaltrack: evaluator_pass_rates names an evaluator that gave a "
            f"case no result: {described}. A rate has no share to gate on "
            "there, so the case would pass unjudged. Return at least one "
            "assertion from the evaluator in every case, or drop the case from "
            "the dataset."
        )


def raise_on_pass_rates_over_one_result(
    eval_round: EvalRound, marker_pass_rates: dict[str, float]
) -> None:
    """Refuse a rate for an evaluator that gave every case a single result.

    A rate over one assertion passes exactly when the assertion does, so it
    gates nothing and only renames the result. One result in some cases is
    kept, since a set can hold a single item.
    """
    __tracebackhide__ = True
    most: dict[str, int] = {}
    for attempt in eval_round.attempts:
        counts = Counter(r.evaluator.name for r in attempt.results.values())
        for name, count in counts.items():
            most[name] = max(most.get(name, 0), count)
    single = sorted(name for name in marker_pass_rates if most.get(name) == 1)
    if single:
        raise EvalDefinitionError(
            f"evaltrack: evaluator_pass_rates names {', '.join(single)}, which "
            "gave every case a single result. A rate over one assertion passes "
            "exactly when that assertion does, so it gates nothing. Return one "
            "assertion per item from the evaluator, as a dict keyed by item, or "
            "take it out of evaluator_pass_rates."
        )


def apply_pass_rates(
    eval_round: EvalRound, marker_pass_rates: dict[str, float]
) -> EvalRound:
    """A copy of `eval_round` in which the assertions of each named evaluator are
    one score per attempt: the share that passed, barred at the rate.

    Raises:
        EvalDefinitionError: when a named evaluator answered with a score, or
            when another evaluator's result already has its name.
    """
    __tracebackhide__ = True
    if not marker_pass_rates:
        return eval_round
    attempts = [_fold_attempt(a, marker_pass_rates) for a in eval_round.attempts]
    return eval_round.model_copy(update={"attempts": attempts})


def _fold_attempt(attempt: RoundAttempt, rates: dict[str, float]) -> RoundAttempt:
    __tracebackhide__ = True
    members: dict[str, dict[str, EvaluatorResult]] = {}
    for name, result in attempt.results.items():
        if result.evaluator.name in rates:
            members.setdefault(result.evaluator.name, {})[name] = result
    if not members:
        return attempt
    # The score takes the place of the evaluator's first assertion, so the
    # results keep the order the evaluators ran in.
    results: dict[str, EvaluatorResult] = {}
    folded: set[str] = set()
    for name, result in attempt.results.items():
        evaluator = result.evaluator.name
        if evaluator not in members:
            if name in members:
                raise _name_taken_error(name, case_id=attempt.case_id)
            results[name] = result
        elif evaluator not in folded:
            folded.add(evaluator)
            results[evaluator] = _fold(
                members[evaluator],
                evaluator=evaluator,
                rate=rates[evaluator],
                case_id=attempt.case_id,
            )
    return attempt.model_copy(update={"results": results})


def _name_taken_error(name: str, *, case_id: str) -> EvalDefinitionError:
    return EvalDefinitionError(
        f"evaltrack: case {case_id!r} has a result named {name!r} from "
        f"another evaluator, and evaluator_pass_rates records the evaluator {name!r} "
        "under that name. Rename the result."
    )


def _fold(
    members: dict[str, EvaluatorResult], *, evaluator: str, rate: float, case_id: str
) -> EvaluatorResult:
    __tracebackhide__ = True
    scores = sorted(name for name, result in members.items() if result.is_score)
    if scores:
        raise EvalDefinitionError(
            f"evaltrack: evaluator_pass_rates names the evaluator {evaluator!r}, which "
            f"answered case {case_id!r} with the score(s) {', '.join(scores)}. "
            "A pass rate counts assertions. Return a bool per item, or bar the "
            "scores with score_bars."
        )
    passed = sum(result.value is True for result in members.values())
    infos = {id(r.evaluator): r.evaluator for r in members.values()}.values()
    first, *rest = infos
    return EvaluatorResult(
        value=passed / len(members),
        marker_bar=rate,
        reason=f"{passed} of {len(members)} passed",
        # Several instances of one evaluator, each built for its own item,
        # share a name and nothing else.
        evaluator=first
        if all(info == first for info in rest)
        else EvaluatorInfo(name=evaluator),
        details={"items": [_item(name, result) for name, result in members.items()]},
    )


def _item(name: str, result: EvaluatorResult) -> dict[str, Any]:
    """One assertion in the shape the dashboard shows as a table row."""
    item: dict[str, Any] = {
        "status": "passed" if result.value else "failed",
        "ok": result.value,
        "name": name,
    }
    if result.reason is not None:
        item["reason"] = result.reason
    if result.details:
        item["details"] = result.details
    return item
