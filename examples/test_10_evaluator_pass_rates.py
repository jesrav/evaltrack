"""Example 10: one result per item, gated by the share that passed.

The task extracts rules from a planning document, and a case expects a list of
them. Each evaluator here answers with one assertion per rule. On their own,
every assertion decides, so one missed rule fails the case. The marker's
`evaluator_pass_rates` names an evaluator and the share of its assertions that must
pass in each case.

evaltrack records each evaluator as one score, the share that passed, with
the rate as its bar. The dashboard shows the rules under it as a table,
failures first.

    uv run --with pytest-asyncio pytest examples/test_10_evaluator_pass_rates.py
    uv run evaltrack ui
"""

import pytest
from pydantic import BaseModel
from pydantic_evals import Case, Dataset
from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

import evaltrack


class Rule(BaseModel):
    """One rule a planning document sets: what it limits, to what, and where
    the document says so."""

    kind: str
    value: str
    section: str

    def __str__(self) -> str:
        return f"{self.kind} {self.value} at § {self.section}"


def extract_rules(document: str) -> list[Rule]:
    """A stand-in for the model. It reads one rule per line, misreads the unit
    of a height, and knows no rule about roofs."""
    rules: list[Rule] = []
    for line in document.splitlines():
        section, kind, value = (part.strip() for part in line.split("|"))
        if kind == "roof_pitch":
            continue
        if kind == "max_height":
            value = value.replace(" m", " floors")
        rules.append(Rule(kind=kind, value=value, section=section))
    return rules


async def extract_task(document: str) -> list[Rule]:
    return extract_rules(document)


class RulesFound(Evaluator[str, list[Rule], list[Rule]]):
    """One assertion per expected rule: the output holds it, by kind and
    section, with the right value.

    The expected rules are the case's metadata. A result's name must be unique
    in its case, so each one says which side of the comparison it names.

    A rate needs at least one assertion in every case, so a case that expects
    no rule answers with one for the empty set.
    """

    def evaluate(
        self, ctx: EvaluatorContext[str, list[Rule], list[Rule]]
    ) -> dict[str, EvaluationReason]:
        if not ctx.metadata:
            return {
                "expected no rules": EvaluationReason(
                    value=not ctx.output,
                    reason=f"returned {len(ctx.output)}" if ctx.output else None,
                )
            }
        returned = {(r.kind, r.section): r for r in ctx.output}
        results: dict[str, EvaluationReason] = {}
        for rule in ctx.metadata or []:
            got = returned.get((rule.kind, rule.section))
            if got is None:
                reason = f"missing: no {rule.kind} rule returned for § {rule.section}"
            elif got.value != rule.value:
                reason = f"wrong: returned {got.value!r}"
            else:
                reason = None
            results[f"expected {rule}"] = EvaluationReason(
                value=reason is None, reason=reason
            )
        return results


class NoInventedRules(Evaluator[str, list[Rule], list[Rule]]):
    """One assertion per returned rule: the case expects it.

    A task that returns nothing invented nothing, which is one passing
    assertion rather than none. Missing rules are for `RulesFound` to fail.
    """

    def evaluate(
        self, ctx: EvaluatorContext[str, list[Rule], list[Rule]]
    ) -> dict[str, bool]:
        if not ctx.output:
            return {"returned no rules": True}
        expected = set(map(str, ctx.metadata or []))
        return {f"returned {rule}": str(rule) in expected for rule in ctx.output}


DOCUMENT = """\
8.1 | max_height | 8.5 m
8.2 | max_floors | 2
8.21 | roof_pitch | 25
9.3 | parking_per_dwelling | 1.5"""


# The key is the evaluator's name, not a result's. The rates sit below 1 so
# that the example passes with two rules wrong, which the table then shows.
@pytest.mark.evaltrack(evaluator_pass_rates={"RulesFound": 0.5, "NoInventedRules": 0.5})
@pytest.mark.asyncio
async def test_rule_extraction() -> None:
    """Every rule the document sets is extracted, and none is made up."""
    dataset = Dataset[str, list[Rule], list[Rule]](
        name="rule-extraction",
        cases=[
            Case(
                name="local plan 1187",
                inputs=DOCUMENT,
                metadata=[
                    Rule(kind="max_height", value="8.5 m", section="8.1"),
                    Rule(kind="max_floors", value="2", section="8.2"),
                    Rule(kind="roof_pitch", value="25", section="8.21"),
                    Rule(kind="parking_per_dwelling", value="1.5", section="9.3"),
                ],
            ),
        ],
        evaluators=[RulesFound(), NoInventedRules()],
    )
    await evaltrack.run_async(dataset.evaluate, extract_task)
