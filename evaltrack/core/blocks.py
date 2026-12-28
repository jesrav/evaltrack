"""The blocks a view is made of. Each function builds one block.

A block is plain data, a `type` and the fields of that type. The set is small
and closed, because each type is a contract with every dashboard and report that
reads the run.

The block format is experimental and can change between releases.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final, Literal, get_args

from evaltrack.core.files import BINARY_KEY, File, read_fingerprint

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


FileSource = bytes | bytearray | File | Mapping[str, Any]
"""What an `image` or a `file` block shows: the content, a `File`, or a file
as a renderer finds it in a stored value, which is its fingerprint."""


def image(
    source: FileSource, *, alt: str | None = None, media_type: str | None = None
) -> Block:
    """An image. A page shows a PNG, a JPEG, a GIF or a WebP whose content is
    stored, and any other as a file.

    Args:
        source: The content, a `File`, or the stored file that the renderer
            found in the value.
        alt: The text that describes the image, and stands in for it where it
            is not shown.
        media_type: For example "image/png". Needed only when neither the
            source nor its first bytes say it.

    Raises:
        TypeError: when `source` is none of the three.
    """
    block: Block = {
        "type": "image",
        "file": _build_file(source, name=None, media_type=media_type),
    }
    if alt is not None:
        block["alt"] = _require_str(alt, what="an image's alt text")
    return block


def file(
    source: FileSource, *, name: str | None = None, media_type: str | None = None
) -> Block:
    """A file to download, shown by its name, type and size.

    Args:
        source: The content, a `File`, or the stored file that the renderer
            found in the value.
        name: The name to show and to download the file under.
        media_type: For example "application/pdf".

    Raises:
        TypeError: when `source` is none of the three.
    """
    return {
        "type": "file",
        "file": _build_file(source, name=name, media_type=media_type),
    }


def _build_file(source: FileSource, *, name: str | None, media_type: str | None) -> Any:
    """The block's file: a `File` for content, which is fingerprinted when the
    view is stored, or the fingerprint a stored value already holds."""
    if isinstance(source, (bytes, bytearray)):
        # A `File`, so that bytes that happen to decode as text stay a file.
        return File(source, name=name, media_type=media_type)
    if isinstance(source, File):
        if name is None and media_type is None:
            return source
        return File(
            source.data,
            name=name or source.name,
            media_type=media_type or source.media_type,
        )
    inner = read_fingerprint(dict(source)) if isinstance(source, Mapping) else None  # pyright: ignore[reportUnnecessaryIsInstance]
    if inner is None:
        raise TypeError(
            "the source of an image or a file block is bytes, an "
            "evaltrack.File, or a stored file as the renderer got it, not "
            f"{type(source).__qualname__}"
        )
    named = {
        key: value
        for key, value in (("name", name), ("media_type", media_type))
        if value is not None
    }
    return {BINARY_KEY: {**inner, **named}}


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
