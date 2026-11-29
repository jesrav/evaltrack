"""What the marker's pass rates do to a round.

An evaluator that judges a set of items answers with one assertion per item.
Gated one by one, a single item fails the case. `evaluator_pass_rates` names such an
evaluator and the share of its assertions that must pass.

`apply_pass_rates` folds those assertions into one score per attempt, named
after the evaluator, with the rate as its bar. The assertions become the
score's `details["items"]`. So the gate still decides on every result, and a
run stores nothing it did not store before.
"""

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
    # An evaluator that answers with no assertion leaves nothing in the round,
    # so a misnamed key and an empty answer cannot be told apart here.
    raise EvalDefinitionError(
        f"evaltrack: evaluator_pass_rates names {', '.join(unmatched)}, and no "
        f"case has a result from it (evaluators with results: {named}). Either "
        "the key is not an evaluator's own name, which is not the name of one "
        "of its results, or the evaluator answered every case with no "
        "assertions, as one that judges each returned item does when nothing "
        "is returned."
    )


def raise_on_pass_rates_over_one_result(
    eval_round: EvalRound, marker_pass_rates: dict[str, float]
) -> None:
    """Refuse a rate for an evaluator that answered every case with one bare
    result, which is one named after the evaluator itself.

    A rate over one assertion passes exactly when the assertion does, so it
    gates nothing and only renames the result. A single result under an item's
    name is kept: how many items a case holds can depend on what the task
    returned, and that must not read as a mistake in the marker.
    """
    __tracebackhide__ = True
    # A crash can leave one result where the evaluator meant several. The
    # crash is raised later, and a report about the rates first hides it.
    if any(attempt.errored for attempt in eval_round.attempts):
        return
    answered: set[str] = set()
    keyed_by_item: set[str] = set()
    for attempt in eval_round.attempts:
        names: dict[str, list[str]] = {}
        for name, result in attempt.results.items():
            names.setdefault(result.evaluator.name, []).append(name)
        for evaluator, results in names.items():
            answered.add(evaluator)
            if results != [evaluator]:
                keyed_by_item.add(evaluator)
    bare = sorted(
        name
        for name in marker_pass_rates
        if name in answered and name not in keyed_by_item
    )
    if bare:
        raise EvalDefinitionError(
            f"evaltrack: evaluator_pass_rates names {', '.join(bare)}, which "
            "gave every case a single result under its own name. A rate over "
            "one assertion passes exactly when that assertion does, so it gates "
            "nothing. Return one assertion per item from the evaluator, as a "
            "dict keyed by item, or take it out of evaluator_pass_rates."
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
    # Across the round, not per attempt: a name must mean one thing in every
    # case, also in a case the evaluator has no results for.
    folded_names = {
        result.evaluator.name
        for attempt in eval_round.attempts
        for result in attempt.results.values()
        if result.evaluator.name in marker_pass_rates
    }
    attempts = [
        _fold_attempt(a, marker_pass_rates, folded_names=folded_names)
        for a in eval_round.attempts
    ]
    return eval_round.model_copy(update={"attempts": attempts})


def _fold_attempt(
    attempt: RoundAttempt, rates: dict[str, float], *, folded_names: set[str]
) -> RoundAttempt:
    __tracebackhide__ = True
    for name, result in attempt.results.items():
        if name in folded_names and result.evaluator.name != name:
            raise _name_taken_error(name, case_id=attempt.case_id)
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
