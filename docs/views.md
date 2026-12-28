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

In a markdown block, raw HTML is shown as text and never runs. An image from the web is not loaded,
because a report must open with no network. The content of a chat message is drawn as markdown too.

A value in a `key_value` block or in a table cell that is not text is shown as a JSON tree.

A step of a timeline has a `kind`, a `title` and its own blocks, and it can show the tokens it used
and how long it took. The reader can fold each step.

## Large views

A view is stored in the run, so a large view makes the run larger. The dashboard gets a view larger
than 16 KB only when the pane of its case opens. A report shows such a view only when it is written
with `evaltrack report --full`. In both, the table still shows the summary.

---

**Related:** [Stored outputs](./outputs.md) · [The evaltrack marker](./marker.md)
