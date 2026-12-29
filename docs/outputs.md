# Stored outputs

A run stores the output of every attempt, together with the inputs, the expected output and the
metadata of each case. This page describes what evaltrack stores of a value, and how to make a large
value smaller.

## Private fields

evaltrack stores a dataclass without its private fields, the fields whose name starts with `_`. A
library often keeps its internal state in private fields, and this state can be large.

For example, a pydantic-ai `AgentRunResult` keeps the message history and the JSON schema of every
tool in private fields. evaltrack stores it as its final output only:

```json
{ "output": "The sum is 5." }
```

The evaluators still see the full object, because they run before evaltrack stores the output.

## Converters

A converter changes how evaltrack stores the values of one type. Register it in a `conftest.py`:

```python
import evaltrack.converters

evaltrack.converters.register(
    "my-framework",
    native_types=("my_framework.results.RunResult",),
    convert=lambda result: {"answer": result.answer},
)
```

`native_types` are dotted paths, compared as text, so the registration imports nothing. A subclass
of a registered type is converted too. A converter applies to each value evaltrack stores from an
eval: the output of each attempt, the inputs, expected output and metadata of each case, and the
details a runner records. It applies to a whole value, and does not look inside a value for a
registered type.

If a converter raises, evaltrack stores the value as it is and logs a warning. A converter never
fails an eval.

### Store part of an output in the details

A converter can store a value in two parts. Return a `Converted`, and evaltrack stores `details` in
the details of the attempt, apart from the output:

```python
import evaltrack.converters

evaltrack.converters.register(
    "my-framework",
    native_types=("my_framework.results.RunResult",),
    convert=lambda result: evaltrack.converters.Converted(
        value={"answer": result.answer},
        details={"trace": result.trace},
    ),
)
```

Use this for a part that is large and that is not the answer, such as the steps an agent took. The
output stays small, so the table and the report still show the answer. A key in `details` replaces
the same key from the eval runner. Only an attempt has details, so for an input, an expected output
or metadata, evaltrack stores the value and drops the details.

For a Pydantic AI agent, `evaltrack.integrations.pydantic_ai.record_agent_runs()` does this for you.
See [Custom views › Pydantic AI agents](./views.md#pydantic-ai-agents).

### A converter for pydantic-ai tool calls

This converter stores an agent run as its final output and the tool calls it made, in order:

```python
from typing import Any

import evaltrack.converters
from pydantic_ai.messages import ModelResponse, ToolCallPart


def record_agent_run(result: Any) -> dict[str, Any]:
    tool_calls = [
        {"tool": part.tool_name, "args": part.args_as_dict()}
        for message in result.all_messages()
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart)
    ]
    return {"output": result.output, "tool_calls": tool_calls}


evaltrack.converters.register(
    "pydantic-ai",
    native_types=("pydantic_ai.run.AgentRunResult",),
    convert=record_agent_run,
)
```

This is often not necessary. An evaluator that checks a tool call already records its verdict and
its reason for each attempt.

## Large outputs

If each output is hundreds of kilobytes, a run of a few hundred attempts is slow to save, push and
open. The dashboard gets a large value only when a pane needs it, so it can open such a run. Saving
and pushing stay slow.

At the end of the pytest session, evaltrack reports each attempt whose stored output is larger than
256 KB. The report names the test and the case. To make the outputs smaller, do one of these:

- Return only what the evaluators need from the task.
- Register a [converter](#converters) for the type of the output.

If your eval runner records traces, use them for the full data. A translator can record the trace
IDs in the `details` of an attempt. The pydantic-evals translator does this when tracing is
configured, for example with Logfire.

## Files

A value can hold a file: an image the task got as input, a chart or a PDF it made. evaltrack stores
`bytes` that are not text as a file. In the run, the file is a fingerprint: the SHA-256 of the
content, its size, and its media type when the first bytes show it. The content is stored apart from
the run, once for each different file, so the same image in a hundred cases is kept once.

To give a file a name, or to store a file from a path, use `evaltrack.File`:

```python
Case(name="invoice", inputs={"scan": evaltrack.File("fixtures/invoice.pdf")})
```

`File(content, name=..., media_type=...)` also takes the content as bytes. Use it for a file that is
text, such as a CSV, which is otherwise stored as text.

The dashboard and the report show a stored PNG, JPEG, GIF or WebP as an image, and any other file as
its name and size with a link to download it. When you compare two runs, a file is the same when its
content is the same.

!!! warning "A stored file is as confidential as the run"

    The content of each file goes where the run goes: your local repository, the remote on
    `evaltrack push`, and a report. To keep files out, set `store_files = false` under
    `[tool.evaltrack]`. The run then holds the fingerprint only.

Know these limits:

- A file larger than 1 MB is not stored. The run holds its fingerprint, and pytest says how many
  files that applies to. To store larger files, set `max_file_size_mb` under `[tool.evaltrack]`.
  Each stored file makes the repository larger, and `evaltrack push` copies it to the remote.
- Deleting a run leaves its files. [`evaltrack prune-files`](./cli.md#evaltrack-prune-files) deletes
  the files that no run names.
- With `--evaltrack-run-file run.json`, the files are written to the directory `run.json.files`
  beside the run file. `evaltrack push` and `evaltrack report --run-file` read them from there, so
  keep the two together, for example in the same CI artifact. The [views](./views.md) of the run are
  beside it too, in `run.json.views.json`.
- A file that only a [view](./views.md) holds, such as an image that a renderer made, is stored like
  a file in a value.
- A file is stored only from inside a test with the evaltrack marker.
- Deleting a run does not delete its files, because another run can hold the same file.
- A report embeds each stored image up to 256 KB. Pass `--embed-files` to embed every stored file.

This is experimental. The fields of a fingerprint beyond `sha256` and `size` can change between
releases.

---

**Related:** [Custom views](./views.md) · [Translators](./translators.md) ·
[Eval runners](./eval-runners.md)
