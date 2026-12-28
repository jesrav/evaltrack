"""The blocks a view is made of. Each function builds one block.

A block is plain data, a `type` and the fields of that type. The set is small
and closed, because each type is a contract with every dashboard and report that
reads the run.

The block format is experimental and can change between releases.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final, Literal, get_args

Block = dict[str, Any]
"""One block of a view: a `type` and the fields of that type."""

# No green or red, which the dashboard keeps for verdicts.
Tone = Literal["neutral", "info", "warn"]

_TONES: Final = get_args(Tone)


def markdown(text: str) -> Block:
    """Text written as markdown. Raw HTML in it is shown as text, and an image
    from the web is not loaded."""
    return {"type": "markdown", "text": _require_str(text, what="markdown text")}


def key_value(pairs: Mapping[str, Any]) -> Block:
    """Labels with their values, in the order of `pairs`. A value that is not
    text is shown as JSON."""
    items = [
        {"label": _require_str(label, what="a key_value label"), "value": value}
        for label, value in pairs.items()
    ]
    return {"type": "key_value", "items": items}


def table(columns: Sequence[str], *, rows: Iterable[Sequence[Any]]) -> Block:
    """A table. Every row has one cell per column.

    Raises:
        ValueError: when a row's length is not the number of columns.
    """
    names = [_require_str(column, what="a table column") for column in columns]
    cells = [list(row) for row in rows]
    for index, row in enumerate(cells):
        if len(row) != len(names):
            raise ValueError(
                f"table row {index} has {len(row)} cells, and the table has "
                f"{len(names)} columns"
            )
    return {"type": "table", "columns": names, "rows": cells}


def code(text: str, *, language: str | None = None) -> Block:
    """Text shown verbatim in a fixed-width font. `language` labels it, for
    example "sql"."""
    block: Block = {"type": "code", "text": _require_str(text, what="code text")}
    if language is not None:
        block["language"] = language
    return block


def chat(messages: Iterable[Mapping[str, Any]]) -> Block:
    """A conversation. Each message is a mapping with a `role` and a `content`.
    Other keys of a message are left out.

    Raises:
        ValueError: when a message has no `role` or no `content`.
    """
    kept: list[dict[str, Any]] = []
    for index, message in enumerate(messages):
        if "role" not in message or "content" not in message:
            raise ValueError(
                f"chat message {index} needs a 'role' and a 'content', and has "
                f"{sorted(map(str, message))}"
            )
        role = _require_str(message["role"], what="a chat role")
        kept.append({"role": role, "content": message["content"]})
    return {"type": "chat", "messages": kept}


def badge(text: str, *, tone: Tone = "neutral") -> Block:
    """A short label. `tone` colours it.

    Raises:
        ValueError: when `tone` is not one of the tones.
    """
    if tone not in _TONES:
        raise ValueError(f"a badge's tone is one of {', '.join(_TONES)}, not {tone!r}")
    return {
        "type": "badge",
        "text": _require_str(text, what="badge text"),
        "tone": tone,
    }


def section(title: str, *, blocks: Iterable[Block], collapsed: bool = False) -> Block:
    """A titled group of blocks that the reader can fold. `collapsed` folds it
    from the start."""
    return {
        "type": "section",
        "title": _require_str(title, what="a section title"),
        "blocks": list(blocks),
        "collapsed": collapsed,
    }


def step(
    kind: str,
    *,
    title: str,
    blocks: Iterable[Block] = (),
    tokens: int | None = None,
    duration: float | None = None,
    collapsed: bool = False,
) -> dict[str, Any]:
    """One step of a `steps` block.

    Args:
        kind: What sort of step it is, for example "tool_call". A page marks
            the kinds it knows (system, user, model, thinking, tool_call,
            tool_result, retry) and shows any other by its name.
        title: The line that stays visible when the step is folded.
        blocks: What the step shows when it is open.
        tokens: The tokens the step used, when known.
        duration: The seconds the step took, when known.
        collapsed: Folds the step from the start.
    """
    built: dict[str, Any] = {
        "kind": _require_str(kind, what="a step's kind"),
        "title": _require_str(title, what="a step's title"),
        "blocks": list(blocks),
        "collapsed": collapsed,
    }
    if tokens is not None:
        built["tokens"] = tokens
    if duration is not None:
        built["duration"] = duration
    return built


def steps(items: Iterable[Mapping[str, Any]]) -> Block:
    """A timeline of steps in order, such as what an agent did. Build each step
    with `step`.

    Raises:
        ValueError: when a step has no `kind` or no `title`.
    """
    kept = [dict(item) for item in items]
    for index, item in enumerate(kept):
        if "kind" not in item or "title" not in item:
            raise ValueError(
                f"step {index} needs a 'kind' and a 'title'. Build it with "
                "blocks.step(...)"
            )
    return {"type": "steps", "steps": kept}


def _require_str(value: Any, *, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a str, not {type(value).__qualname__}")
    return value
