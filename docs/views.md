# Custom views

!!! warning "Experimental"

    The block format is experimental. It is not part of what evaltrack promises to keep stable, and
    it can change between releases. The changelog says when it does.

The dashboard and the report show a stored value as JSON. A view shows the value in a way that fits
your domain: a support ticket as a conversation, extracted fields as a table. You write a renderer
in Python, and evaltrack stores the view next to the value.

## Renderers

A renderer is a function. It takes a value as the run stores it, and returns a `View`:

```python
from typing import Any

import evaltrack.views
from evaltrack.views import blocks


def render_ticket(ticket: dict[str, Any]) -> evaltrack.views.View:
    return evaltrack.views.View(
        summary=f"{ticket['category']}, #{ticket['id']}",
        blocks=[
            blocks.key_value({"Customer": ticket["customer"], "Plan": ticket["plan"]}),
            blocks.chat(ticket["messages"]),
        ],
    )
```

A view has two parts:

- `summary` is the short text that the case table shows in the cell of the value. Without it, the
  cell shows the start of the value.
- `blocks` is what the pane of the case shows for the value, from top to bottom.

A renderer writes no HTML and no JavaScript. A block is data, and the dashboard and the report know
how to draw each block type. This is why a report with views still opens with no server and no
network.

The pane shows the view first, and a **Raw** tab shows the value as stored. A comparison of two runs
compares the stored values, so a view cannot hide a change.

## Where a view is stored

A view is made once, when the test runs. The views of a run are stored beside the run, not in it:

- In a repository, as `views/{run id}.json`. Deleting the run deletes its views.
- With `--evaltrack-run-file run.json`, in `run.json.views.json` beside the run file.
  `evaltrack push` and `evaltrack report --run-file` read the views from there, so keep the two
  files together, for example in the same CI artifact.

The stored run holds the values and no view, so a view never changes what a run records. A run with
no view stores no views. If the views of a run are missing or cannot be read, the dashboard and the
report show the run without them. The run that the dashboard downloads is the run alone.

## Register a renderer

There are two ways to register a renderer. Both do the same thing to a value, and they differ in
which values they apply to.

### For a type

Register in a `conftest.py`. The renderer then applies to every value of the type, in every test:

```python
evaltrack.views.register(
    "support-ticket",
    native_types=("myapp.models.Ticket",),
    render=render_ticket,
)
```

`native_types` are dotted paths, compared as text, so the registration imports nothing. A subclass
of a registered type is rendered too. The renderer applies to the inputs, the expected output and
the metadata of a case, and to the output of an attempt. It applies to a whole value, and does not
look inside a value for a registered type.

### For one field of one test

Use the marker when the type is too general to match on, such as a `str` or a `dict`:

```python
@pytest.mark.evaltrack(views={"inputs": render_ticket})
def test_support_agent() -> None: ...
```

The keys are `inputs`, `expected_output`, `metadata`, `output` and `details`. The marker's renderer
wins over a renderer that is registered for the type of the value.

## What a renderer gets

A renderer gets the value as the run stores it. This is plain data (`dict`, `list`, `str` and
numbers), not the object that the task returned. So write `ticket["customer"]`, not
`ticket.customer`.

The type that `native_types` matches is the type that the value had in the test. A
[converter](./outputs.md#converters) for the type runs first, and the renderer gets what the
converter returned:

```
value in the test  ->  converter  ->  stored value  ->  renderer  ->  view
```

So a view can show only what the run holds. To show the tool calls of an agent, the converter must
store them.

If a renderer raises, or returns something that is not a `View`, evaltrack stores the value with no
view and logs a warning. A renderer never fails an eval.

A renderer runs when the eval is recorded. A run that was recorded before you wrote the renderer
does not get the view.

## Blocks

| Function                                | Shows                                                     |
| --------------------------------------- | --------------------------------------------------------- |
| `blocks.markdown(text)`                 | Text written as markdown                                  |
| `blocks.key_value(pairs)`               | Labels with their values                                  |
| `blocks.table(columns, rows=...)`       | A table                                                   |
| `blocks.code(text, language=...)`       | Text in a fixed-width font, such as SQL or JSON           |
| `blocks.chat(messages)`                 | A conversation. Each message has a `role` and a `content` |
| `blocks.badge(text, tone=...)`          | A short label. The tone is `neutral`, `info` or `warn`    |
| `blocks.section(title, blocks=...)`     | A titled group of blocks that the reader can fold         |
| `blocks.steps([blocks.step(...), ...])` | A timeline of steps, such as what an agent did            |
| `blocks.image(source, alt=...)`         | An image from the run's [files](./outputs.md#files)       |
| `blocks.file(source, name=...)`         | A file to download, shown by its name, type and size      |

In a markdown block, raw HTML is shown as text and never runs. An image from the web is not loaded,
because a report must open with no network. The content of a chat message is drawn as markdown too.

A value in a `key_value` block or in a table cell can be a badge, which gives a short status its
colour: `[blocks.badge("exceeds", tone="warn"), "Minimum 2.5 m"]` is a row. Any other value that is
not text is shown as a JSON tree.

A step of a timeline has a `kind`, a `title` and its own blocks, and it can show the tokens it used
and how long it took. The reader can fold each step.

### Images and files

The source of an `image` or a `file` block is the content as `bytes`, an `evaltrack.File`, or a file
from the value that the renderer got. In that value, a file is a dict with the one key `$binary`.
Pass the dict as it is:

```python
def render_chart(output: dict[str, Any]) -> View:
    return View(
        summary=output["title"],
        blocks=[blocks.image(output["chart"], alt=output["title"])],
    )
```

A page shows a PNG, a JPEG, a GIF or a WebP as an image. It shows any other file, an SVG included,
as a name with a link to download it, because a page must never run what a file holds. A file whose
content is not stored is shown by its fingerprint. See [Files](./outputs.md#files) for when the
content is stored.

## A view of the details

To show a part of the output that a
[converter sets apart](./outputs.md#store-part-of-an-output-in-the-details), give
`evaltrack.views.register` a `render_details`. It renders the details of each attempt whose output
is of the type:

```python
evaltrack.views.register(
    "my-framework",
    native_types=("my_framework.results.RunResult",),
    render_details=render_trace,
)
```

### Recipe: the steps of a Pydantic AI agent

A task can return the whole result of a Pydantic AI agent, an `AgentRunResult`. evaltrack then
stores only the final answer, because the messages of the run are in private fields. A converter and
a renderer in a `conftest.py` store the steps of the run in the details and show them as a timeline:

```python
from typing import Any

import evaltrack.converters
import evaltrack.views
from evaltrack.converters import Converted
from evaltrack.views import View, blocks

AGENT_RUN_RESULT = ("pydantic_ai.run.AgentRunResult",)

# The kind of step that each kind of message part is shown as.
STEP_KINDS = {
    "system-prompt": "system",
    "user-prompt": "user",
    "text": "model",
    "thinking": "thinking",
    "tool-call": "tool_call",
    "tool-return": "tool_result",
    "retry-prompt": "retry",
}


def convert_agent_run(result: Any) -> Converted:
    steps = [
        {
            "kind": STEP_KINDS.get(part.part_kind, part.part_kind),
            "tool": getattr(part, "tool_name", None),
            "content": part.args if part.part_kind == "tool-call" else part.content,
        }
        for message in result.all_messages()
        for part in message.parts
    ]
    return Converted(value={"output": result.output}, details={"agent_run": steps})


def render_agent_run(details: dict[str, Any]) -> View:
    steps = details["agent_run"]
    tool_calls = sum(step["kind"] == "tool_call" for step in steps)
    return View(
        summary=f"tool calls: {tool_calls}",
        blocks=[
            blocks.steps(
                blocks.step(
                    step["kind"],
                    title=step["tool"] or step["kind"],
                    blocks=[blocks.code(str(step["content"]))],
                    # The system prompt is the same for every case.
                    collapsed=step["kind"] == "system",
                )
                for step in steps
            )
        ],
    )


evaltrack.converters.register(
    "agent-run", native_types=AGENT_RUN_RESULT, convert=convert_agent_run
)
evaltrack.views.register(
    "agent-run", native_types=AGENT_RUN_RESULT, render_details=render_agent_run
)
```

The stored output stays the final answer, so it stays small. A tool result can be a whole document,
so cut a long one in the converter before it is stored.

## A view of an evaluator's result

A renderer can also say how to show what an evaluator answered. Register it for the evaluators by
name, with `evaltrack.views.register_evaluator`:

```python
def render_exact_match(result: dict[str, Any], *, attempt: dict[str, Any]) -> View:
    return View(
        summary="match" if result["value"] else "mismatch",
        blocks=[
            blocks.key_value(
                {"Expected": attempt["expected_output"], "Got": attempt["output"]}
            )
        ],
    )


evaltrack.views.register_evaluator(
    "exact-match", evaluators=("EqualsExpected",), render=render_exact_match
)
```

The name of an evaluator is the one the run stores in `evaluator.name`. For pydantic-evals, that is
the name of the evaluator's class.

The renderer gets two values, both as the run stores them:

- `result` is the result: `value`, `reason`, `evaluator`, `details`, and the `verdict` and `bar` the
  result reached.
- `attempt` is the attempt that the result judges: `case_id`, `inputs`, `expected_output`,
  `metadata`, `output` and `details`. Use it to show what the evaluator compared. This works for
  every eval runner, because it needs nothing from the evaluator.

The view is stored with the other views of the run, and the pane shows it at the top of the result's
card, with the reason folded under it. In the table, the view's summary stands under the score in
place of the reason. Two registrations cannot claim the same evaluator. A renderer that raises gives
no view, as for a value.

### Details from the evaluator

Some of what an evaluator works out cannot be computed again from the attempt, such as the items
that a judge model found missing. Such data belongs in the `details` of the result. Each
[translator](./translators.md) fills `details` from what its eval runner reports.

pydantic-evals keeps only the value and the reason of a result. To give a result details, call
`add_result_details` in the evaluator:

```python
from evaltrack.translators.pydantic_evals import add_result_details


@dataclass
class Judge(Evaluator[str, str]):
    async def evaluate(self, ctx: EvaluatorContext[str, str]) -> EvaluationReason:
        verdict = await ask_the_judge(ctx.output)
        add_result_details(ctx, "Judge", details={"missing": verdict.missing})
        return EvaluationReason(value=verdict.score, reason=verdict.reason)
```

The second argument is the name of the result. evaltrack refuses details for a result that no
evaluator returned. The renderer then reads `result["details"]["missing"]`, and the reason stays a
sentence for a person.

## Large views

A large view does not make the run larger, because the views are stored beside it. The dashboard
gets a view larger than 16 KB only when the pane of its case opens. A report shows such a view only
when it is written with `evaltrack report --full`. In both, the table still shows the summary.

---

**Related:** [Stored outputs](./outputs.md) · [The evaltrack marker](./marker.md)
