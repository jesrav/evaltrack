"""Record what a Pydantic AI agent did, and show it as a timeline.

Call `record_agent_runs` from a `conftest.py`. A task that returns the agent's
whole result, an `AgentRunResult`, is then stored in two parts. The output is
the final answer, as it is without this integration. The details of the attempt
get the steps of the run under `agent_run`: prompts, model text, thinking, tool
calls with their arguments, tool results and retries, with the tokens of each
model call.

A message is read by its shape, so this module imports nothing from Pydantic AI.

Experimental: what is stored under `agent_run` can change between releases.
"""

import json
from typing import Any, Final

import evaltrack.converters
import evaltrack.views
from evaltrack.views import blocks

NAME: Final = "pydantic-ai"

AGENT_RUN_RESULT: Final = "pydantic_ai.run.AgentRunResult"

DETAILS_KEY: Final = "agent_run"
"""The key in an attempt's details that holds the steps of the run."""

DEFAULT_MAX_TOOL_RESULT_CHARS: Final = 4000


def record_agent_runs(
    *, max_tool_result_chars: int = DEFAULT_MAX_TOOL_RESULT_CHARS
) -> None:
    """Store and show the steps of every `AgentRunResult` a task returns.

    The steps go in the details of the attempt, so the stored output stays the
    final answer and stays small.

    Args:
        max_tool_result_chars: The longest tool result to store whole. A
            longer one is cut there, and the stored step says how much was
            left out. A tool result can be a whole document.

    Raises:
        ValueError: when another converter or renderer already claims
            `AgentRunResult`. Remove that registration.
    """

    def convert(result: Any) -> evaltrack.converters.Converted:
        return evaltrack.converters.Converted(
            value={"output": result.output},
            details={
                DETAILS_KEY: _read_agent_run(result, max_chars=max_tool_result_chars)
            },
        )

    evaltrack.converters.register(
        NAME, native_types=(AGENT_RUN_RESULT,), convert=convert
    )
    evaltrack.views.register(
        NAME, native_types=(AGENT_RUN_RESULT,), render_details=render_agent_run
    )


# --- storing ---

# Each part kind of a message, and the kind of step it is stored as.
_STEP_KINDS: Final = {
    "system-prompt": "system",
    "user-prompt": "user",
    "text": "model",
    "thinking": "thinking",
    "tool-call": "tool_call",
    "builtin-tool-call": "tool_call",
    "tool-return": "tool_result",
    "builtin-tool-return": "tool_result",
    "retry-prompt": "retry",
}


def _read_agent_run(result: Any, *, max_chars: int) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    for message in result.all_messages():
        first_of_message = len(steps)
        for part in message.parts:
            steps.append(_read_step(part, max_chars=max_chars))
        usage = getattr(message, "usage", None)
        if usage is not None and len(steps) > first_of_message:
            # On the first step of a model call, since the call's tokens
            # cover all of its parts together.
            steps[first_of_message].update(_read_tokens(usage))
    run: dict[str, Any] = {"steps": steps}
    usage = getattr(result, "usage", None)
    # A method before Pydantic AI 2, and a property since.
    usage = usage() if callable(usage) else usage
    if usage is not None:
        run["usage"] = {
            "requests": getattr(usage, "requests", None),
            **_read_tokens(usage),
        }
    return run


def _read_tokens(usage: Any) -> dict[str, Any]:
    return {
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
    }


def _read_step(part: Any, *, max_chars: int) -> dict[str, Any]:
    part_kind = getattr(part, "part_kind", None)
    kind = _STEP_KINDS.get(part_kind) if isinstance(part_kind, str) else None
    if kind is None:
        # A part kind added after this was written. Stored whole, so the raw
        # details still show it.
        return {"kind": "other", "part_kind": part_kind, "content": part}
    step: dict[str, Any] = {"kind": kind}
    tool = getattr(part, "tool_name", None)
    if tool is not None:
        step["tool"] = tool
        step["tool_call_id"] = getattr(part, "tool_call_id", None)
    if kind == "tool_call":
        step["args"] = _read_args(part)
    elif kind == "tool_result":
        step.update(_cut(part.content, max_chars=max_chars))
    else:
        step["content"] = part.content
    return step


def _read_args(part: Any) -> Any:
    """The arguments as a dict when the model wrote valid JSON, else as it wrote
    them."""
    try:
        return part.args_as_dict()
    except Exception:
        return part.args


def _cut(content: Any, *, max_chars: int) -> dict[str, Any]:
    """A tool result as text no longer than `max_chars`, with how much was left
    out. A result that is not text is measured as its JSON, and kept as it is
    when it fits."""
    text = content if isinstance(content, str) else _to_json_text(content)
    if len(text) <= max_chars:
        return {"content": content}
    return {"content": text[:max_chars], "chars_left_out": len(text) - max_chars}


def _to_json_text(value: Any) -> str:
    return json.dumps(value, default=repr, ensure_ascii=False)


# --- showing ---

_TITLES: Final = {
    "system": "System prompt",
    "user": "User prompt",
    "model": "Model",
    "thinking": "Thinking",
    "retry": "Retry",
}


def render_agent_run(details: Any) -> evaltrack.views.View:
    """The view of an attempt's details that hold an agent run: a timeline of its
    steps."""
    run = details[DETAILS_KEY]
    steps = run["steps"]
    tool_calls = sum(step["kind"] == "tool_call" for step in steps)
    usage = run.get("usage") or {}
    totals = {
        "Tool calls": tool_calls,
        "Model requests": usage.get("requests"),
        "Input tokens": usage.get("input_tokens"),
        "Output tokens": usage.get("output_tokens"),
    }
    return evaltrack.views.View(
        summary=f"{tool_calls} tool call{'' if tool_calls == 1 else 's'}",
        blocks=[
            blocks.key_value({k: v for k, v in totals.items() if v is not None}),
            blocks.steps(_render_step(step) for step in steps),
        ],
    )


def _render_step(step: dict[str, Any]) -> dict[str, Any]:
    kind = step["kind"]
    tool = step.get("tool")
    tokens = _sum_tokens(step)
    if kind == "tool_call":
        return blocks.step(
            kind,
            title=f"{tool}({_format_args_inline(step.get('args'))})",
            blocks=[blocks.code(_to_pretty_json(step.get("args")), language="json")],
            tokens=tokens,
            collapsed=True,
        )
    if kind == "tool_result":
        return blocks.step(
            kind,
            title=f"{tool} returned",
            blocks=_render_tool_result(step),
            collapsed=True,
        )
    if kind == "other":
        return blocks.step(
            str(step.get("part_kind") or kind),
            title=str(step.get("part_kind") or "Other"),
            blocks=[blocks.code(_to_pretty_json(step.get("content")), language="json")],
            collapsed=True,
        )
    title = _TITLES[kind] if tool is None else f"{_TITLES[kind]}: {tool}"
    return blocks.step(
        kind,
        title=title,
        blocks=[_render_content(step.get("content"))],
        tokens=tokens,
        # The system prompt is the same for every case, so it starts folded.
        collapsed=kind == "system",
    )


def _sum_tokens(step: dict[str, Any]) -> int | None:
    counts = [step.get("input_tokens"), step.get("output_tokens")]
    known = [count for count in counts if isinstance(count, int)]
    return sum(known) if known else None


def _render_tool_result(step: dict[str, Any]) -> list[evaltrack.views.Block]:
    shown = [_render_content(step.get("content"), as_code=True)]
    left_out = step.get("chars_left_out")
    if left_out:
        shown.append(
            blocks.badge(f"{left_out} more characters not stored", tone="warn")
        )
    return shown


def _render_content(content: Any, *, as_code: bool = False) -> evaltrack.views.Block:
    if isinstance(content, str):
        return blocks.code(content) if as_code else blocks.markdown(content)
    return blocks.code(_to_pretty_json(content), language="json")


def _to_pretty_json(value: Any) -> str:
    return json.dumps(value, indent=2, default=repr, ensure_ascii=False)


_INLINE_ARGS_CHARS: Final = 60


def _format_args_inline(args: Any) -> str:
    """The arguments on one line for a step's title, cut when long."""
    if isinstance(args, dict):
        text = ", ".join(
            f"{key}={_to_json_text(value)}"
            for key, value in args.items()  # pyright: ignore[reportUnknownVariableType]
        )
    else:
        text = "" if args is None else str(args)
    if len(text) <= _INLINE_ARGS_CHARS:
        return text
    return text[: _INLINE_ARGS_CHARS - 1] + "…"
