"""Example 10: evaluators that judge a set of items, and say which ones.

The task extracts rules from a planning document. A case expects a list of
rules, and a score of 0.75 means that one of four went wrong. The reader of
the run needs to see which one. pydantic-evals keeps only a value and a reason
from an evaluator, so each evaluator here also leaves one item per rule in
`ctx.attributes`, under `"evaltrack.details"` and the name of its result. The
dashboard shows them as a table under the reason, failures first.

The key is a plain string in a plain dict, so the evaluators import nothing
from evaltrack and run the same without it.

    uv run --with pytest-asyncio pytest examples/test_10_set_evaluators.py
    uv run evaltrack ui
"""

from typing import Any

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


def leave_items(
    ctx: EvaluatorContext[Any, Any, Any], *, name: str, items: list[dict[str, Any]]
) -> None:
    """Leave `items` where evaltrack reads the details of the result `name`.

    An item's `status` says what happened to it, and `ok` whether that counts
    against the result. Every other key becomes a column.
    """
    ctx.attributes.setdefault("evaltrack.details", {})[name] = {"items": items}


class RulesFound(Evaluator[str, list[Rule], list[Rule]]):
    """The share of the expected rules that the output holds, by kind and
    section, with the right value.

    The expected rules are the case's metadata. `expected_output` is typed like
    the output, which fits here, but a ground truth is often shaped otherwise.
    """

    def get_default_evaluation_name(self) -> str:
        return "rules_found"

    def evaluate(
        self, ctx: EvaluatorContext[str, list[Rule], list[Rule]]
    ) -> EvaluationReason:
        expected = ctx.metadata or []
        returned = {(r.kind, r.section): r for r in ctx.output}
        items: list[dict[str, Any]] = []
        for rule in expected:
            got = returned.get((rule.kind, rule.section))
            if got is None:
                items.append(
                    {
                        "status": "missing",
                        "ok": False,
                        "expected": str(rule),
                        "note": f"no {rule.kind} rule returned for § {rule.section}",
                    }
                )
            elif got.value != rule.value:
                items.append(
                    {
                        "status": "wrong",
                        "ok": False,
                        "expected": str(rule),
                        "got": str(got),
                        "note": f"value {got.value!r}, expected {rule.value!r}",
                    }
                )
            else:
                items.append(
                    {
                        "status": "matched",
                        "ok": True,
                        "expected": str(rule),
                        "got": str(got),
                    }
                )
        leave_items(ctx, name="rules_found", items=items)
        matched = sum(item["ok"] for item in items)
        return EvaluationReason(
            value=matched / len(expected) if expected else 1.0,
            reason=f"{matched} of {len(expected)} expected rules matched",
        )


class NoInventedRules(Evaluator[str, list[Rule], list[Rule]]):
    """The share of the returned rules that the case expects."""

    def get_default_evaluation_name(self) -> str:
        return "no_invented_rules"

    def evaluate(
        self, ctx: EvaluatorContext[str, list[Rule], list[Rule]]
    ) -> EvaluationReason:
        expected = set(map(str, ctx.metadata or []))
        items: list[dict[str, Any]] = [
            {"status": "expected", "ok": True, "got": str(rule)}
            if str(rule) in expected
            else {"status": "invented", "ok": False, "got": str(rule)}
            for rule in ctx.output
        ]
        leave_items(ctx, name="no_invented_rules", items=items)
        kept = sum(item["ok"] for item in items)
        return EvaluationReason(
            value=kept / len(items) if items else 1.0,
            reason=f"{kept} of {len(items)} returned rules are expected",
        )


DOCUMENT = """\
8.1 | max_height | 8.5 m
8.2 | max_floors | 2
8.21 | roof_pitch | 25
9.3 | parking_per_dwelling | 1.5"""


# The bars sit below 1 so that the example passes with two rules wrong. Those
# two are what the items table is there to show.
@pytest.mark.evaltrack(score_bars={"rules_found": 0.5, "no_invented_rules": 0.5})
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
