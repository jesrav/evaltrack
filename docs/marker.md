# The evaltrack marker

`@pytest.mark.evaltrack` marks a test as an eval, and `evaltrack.run()` hands evaltrack the eval to
run. A marked test records one eval, and that eval is the gate.

## Using the marker

The marker accepts six optional keyword arguments: `score_bars`, `evaluator_pass_rates`, `repeats`,
`flake_reruns`, `reliability_target` and `eval_version`. [Score bars](#score-bars) and
[evaluator pass rates](#evaluator-pass-rates) are below, and
[Flakiness & reliability](./flakiness.md) covers the other four. The [configuration reference] lists
every default.

Call `evaltrack.run()` from the test function itself, or `run_async()` when the runner's entry point
is a coroutine.

## What counts as passing

Most runners collect an eval's results as data without asserting them. Under the marker, evaltrack
turns them into a gate that runs after the last round:

- **Every result must pass.** An assertion is its own verdict. A score must reach its bar, the
  runner's own or the one you declare, which replaces it.
- Every case must pass. How many of its attempts that takes is the marker's call: `repeats` demands
  all of them, `flake_reruns` accepts one.
- A case whose task or evaluator raised never reaches the gate. See [Exceptions](#exceptions).

### Score bars

`score_bars` is a `dict[str, float]` mapping a score name to the bar each case must clear, and a
case clears it when `value >= bar`. It replaces a threshold the runner set. The key must match the
name the runner reports the score under. In pydantic-evals that is an `LLMJudge`'s
`evaluation_name`, or an evaluator's class name unless it overrides `get_default_evaluation_name()`.
In DeepEval it is the name the metric reports, which for `GEval` carries a `[GEval]` suffix.
[`examples/test_02_scores.py`](https://github.com/jesrav/evaltrack/blob/main/examples/test_02_scores.py)
is a runnable one.

**A bar applies only to the cases that produced the score.** That bar does not gate the other cases.
Their own results must still pass.

### Evaluator pass rates

An evaluator that judges a set of items, such as the rules a document should yield, can answer with
one assertion per item. Each assertion then decides on its own, so one missed item fails the case.
`evaluator_pass_rates` is a `dict[str, float]` mapping an evaluator's name to the share of its
assertions that must pass in each case, from 0 to 1:

```python
@pytest.mark.evaltrack(evaluator_pass_rates={"RulesFound": 0.9})
```

The key is the name of the evaluator, not of a result. In pydantic-evals that is the evaluator's
class name, and an evaluator answers with several results when it returns a dict of them.

evaltrack records the evaluator as one score per attempt, under the evaluator's name. The value is
the share that passed and the bar is the rate. The assertions are kept in the score's
`details["items"]`, and the dashboard shows them as a table under the score, failures first. They
are not recorded as results of their own, so the gate still reads every result.

A named evaluator answers with an assertion per item. An item that can pass in part is a number from
0 to 1 instead, its credit: 0.5 counts as half a passed assertion, and the table shows the item as
`partial` with its credit. A number outside 0 to 1 is a score of its own and is refused. Bar it with
`score_bars`. A case with a single assertion is a share of one, which passes exactly when the
assertion does.

A rate of 0 gates nothing, as a score bar of 0 does. Use it to record the share and its items for an
evaluator whose level is not decided yet. Unlike a score bar, a rate applies to every case:
evaltrack refuses a case the evaluator gave no assertion, because that case would pass unjudged.

**A named evaluator must answer every case with at least one assertion.** An evaluator that judges
what the task returned, one assertion per returned item, has no item to judge when the task returns
nothing. evaltrack cannot tell that empty answer from a misspelt key, so it refuses the round with
an `EvalDefinitionError`, which `flake_reruns` does not retry. Return one assertion for the empty
set instead, saying what an empty answer means: a pass if returning nothing is acceptable to this
evaluator, a fail if not.

A case that misses its rate fails with the share, the rate and the names of the items that failed.

[`examples/test_10_evaluator_pass_rates.py`](https://github.com/jesrav/evaltrack/blob/main/examples/test_10_evaluator_pass_rates.py)
is a runnable one.

A DeepEval metric aggregates its own items and reports one score with a threshold, so it has nothing
for a rate to count. Bar it with `score_bars` or its own threshold.

## Exceptions

Anything that raises during the eval reaches you as an `EvalExecutionError`, even when the runner
caught it and stored it as data. Runners normally do store it, so that the rest of the eval can
finish, and silently swallowing an exception is almost never the intent in a test. There is no
opt-out: to inspect errors as data, call your runner directly and drop the marker on that test.

**`flake_reruns` does not retry an errored case.** It handles verdict flakiness, not exceptions.
Retry a transient infrastructure failure inside the eval, so that only a persistent error surfaces
as `EvalExecutionError`.

## Expected failures (xfail)

To record a failing eval without failing CI (an acknowledged regression, or a model that temporarily
underperforms), mark the test with pytest's own [`xfail`][xfail] marker. The eval still runs, the
gate still evaluates every case, and the results are recorded. Only the pytest outcome changes.

**Under `xfail(strict=True)` an unexpected pass is recorded as `failed`**, since pytest treats a
strict xpass as a genuine failure.

## Marking a whole file

`pytestmark` applies the marker to every test in a file, and a test can still add its own. Each
kwarg takes its value from the closest marker that sets it, and `score_bars` is **replaced whole**
rather than merged key by key, as is `evaluator_pass_rates`. That is what lets a test drop a bar its
file declared, which it has to do when its dataset produces other scores.

## Without the marker

Your runner behaves exactly as it does on its own, the test gates whatever it asserts itself, and
nothing is recorded.

---

**Related:** [Flakiness & reliability](./flakiness.md) · [Configuration](./configuration.md) ·
[CI/CD](./ci-cd.md)

[configuration reference]: ./configuration.md#marker-keyword-arguments
[xfail]:
  https://docs.pytest.org/en/stable/how-to/skipping.html#xfail-mark-test-functions-as-expected-to-fail
