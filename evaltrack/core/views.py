"""Views, which change how a stored value is shown.

A renderer is a function that takes a value as the run stores it and returns a
`View`: a short summary and a list of blocks. A block is data that the dashboard
and the report know how to draw, so a renderer writes no HTML. The views of a
run are stored beside the run, so a view never changes what the run records.

The block format is experimental. It is outside what the README promises to keep
stable, and can change between releases.

Types are matched by dotted path, compared as text, so a registration imports
nothing. The match is on the type the value had in the test. The renderer gets
the stored value, so a view can never show what the run does not hold.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from evaltrack.core.blocks import Block as Block
from evaltrack.core.type_paths import qualified_names
from evaltrack.core.user_values import UserStr, UserValue, to_stored_form

_logger = logging.getLogger(__name__)

CASE_VIEW_FIELDS: Final = ("inputs", "expected_output", "metadata")
"""The fields whose view belongs to the case, since every attempt shares them."""

ATTEMPT_VIEW_FIELDS: Final = ("output", "details")
"""The fields whose view belongs to one attempt."""

ViewField = Literal["inputs", "expected_output", "metadata", "output", "details"]
"""A field that can have a view."""

# `details` is always a dict, so its type says nothing to match on.
_TYPE_MATCHED_FIELDS: Final = ("inputs", "expected_output", "metadata", "output")


class View(BaseModel):
    """How one stored value is shown.

    Attributes:
        summary: The short text a table cell shows for the value. None leaves
            the cell as it is without a view.
        blocks: What the value's pane shows, top to bottom.
        renderer: The name of the registered renderer that made the view. None
            for a renderer given on the marker. evaltrack sets it.
    """

    # A block is stored as written, so that a run holding a block type this
    # evaltrack does not know still loads.
    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True, extra="allow")

    summary: UserStr | None = None
    blocks: list[dict[str, UserValue]] = []
    renderer: str | None = None


Renderer = Callable[[Any], View]


@dataclass(frozen=True)
class _Entry:
    native_types: tuple[str, ...]
    render: Renderer | None
    render_details: Renderer | None


_registry: dict[str, _Entry] = {}


def register(
    name: str,
    *,
    native_types: tuple[str, ...],
    render: Renderer | None = None,
    render_details: Renderer | None = None,
) -> None:
    """Register a renderer for the given types. A later `register` under the same
    name replaces the earlier one.

    Args:
        name: The registry key. It is stored on each view the renderer makes.
        native_types: Dotted paths of the types to render, compared as text.
            A subclass of a registered type is rendered too. The type is the
            one the value had in the test, before a converter ran.
        render: Takes the value as the run stores it, so plain data, and
            returns its `View`. It runs after the converter for the type. When
            it raises, or returns anything but a `View`, the value gets no
            view, and a warning is logged.
        render_details: Renders the details of an attempt whose output is of
            the type. It takes the details as the run stores them and fails
            like `render`. Use it with a converter that returns a `Converted`,
            to show the part it stored in the details.

    Raises:
        ValueError: when `native_types` is empty, when another name already
            claims one of them, or when neither renderer is given.
    """
    if not native_types:
        raise ValueError(
            f"the {name!r} renderer names no native_types, so no value can "
            "match it. Give it a tuple of dotted type paths, for example "
            '("myapp.models.Ticket",). To render one field of one test, '
            "whatever its type, use the marker's views=."
        )
    if render is None and render_details is None:
        raise ValueError(
            f"the {name!r} renderer has neither render= nor render_details=, "
            "so it would render nothing"
        )
    # Two renderers for one type make the view depend on import order.
    for other, entry in _registry.items():
        if other == name:
            continue
        clash = sorted(set(native_types) & set(entry.native_types))
        if clash:
            raise ValueError(
                f"the {name!r} renderer claims {clash[0]}, which the "
                f"{other!r} renderer already claims. To replace {other!r}, "
                "register under that name."
            )
    _registry[name] = _Entry(
        native_types=native_types, render=render, render_details=render_details
    )


class EvaluatorRenderer(Protocol):
    """Renders one result of an evaluator. Experimental."""

    def __call__(self, result: Any, *, attempt: Any) -> View:
        """The view of `result`, from the result and the attempt it judges,
        both as a run stores them."""
        ...


_evaluator_registry: dict[str, tuple[tuple[str, ...], EvaluatorRenderer]] = {}


def register_evaluator(
    name: str, *, evaluators: tuple[str, ...], render: EvaluatorRenderer
) -> None:
    """Register a renderer for the results of the given evaluators. A later
    `register_evaluator` under the same name replaces the earlier one.

    Args:
        name: The registry key. It is stored on each view the renderer makes.
        evaluators: The names of the evaluators whose results to render, as
            the run stores them in `evaluator.name`. For pydantic-evals that is
            the name of the evaluator's class.
        render: Called as `render(result, attempt=attempt)`, and returns the
            `View` of the result. `result` is one result as the run stores
            it, a dict with `value`, `reason`, `evaluator` and `details`.
            `attempt` is the attempt the result judges, a dict with
            `case_id`, `inputs`, `expected_output`, `metadata`, `output` and
            `details`, so that a view can show what the evaluator compared
            whichever eval runner made the result. It fails like a renderer
            of a value: the result gets no view, and a warning is logged.

    Raises:
        ValueError: when `evaluators` is empty, or when another name already
            claims one of them.
    """
    if not evaluators:
        raise ValueError(
            f"the {name!r} renderer names no evaluators, so no result can "
            'match it. Give it a tuple of evaluator names, for example ("LLMJudge",).'
        )
    for other, (claimed, _) in _evaluator_registry.items():
        if other == name:
            continue
        clash = sorted(set(evaluators) & set(claimed))
        if clash:
            raise ValueError(
                f"the {name!r} renderer claims the evaluator {clash[0]}, which "
                f"the {other!r} renderer already claims. To replace {other!r}, "
                "register under that name."
            )
    _evaluator_registry[name] = (evaluators, render)


def render_evaluator_result(
    result: Any, *, evaluator: str, attempt: Callable[[], Any]
) -> View | None:
    """The view the renderer registered for `evaluator` gives `result`, one
    result as a run stores it. None when no renderer claims the evaluator, or
    when it failed. `attempt` gives the attempt as a run stores it, and is
    called only when a renderer claims the evaluator."""
    for name, (claimed, render) in _evaluator_registry.items():
        if evaluator in claimed:
            # The loop ends at the return below, so `render` is not rebound.
            render_result = partial(render, attempt=attempt())
            view = render_view(
                result, render=render_result, described=f"the {name!r} renderer"
            )
            return None if view is None else view.model_copy(update={"renderer": name})
    return None


def find_registered_renderers(values: Mapping[str, Any]) -> dict[str, str]:
    """The name of the renderer registered for each field's type, keyed by field.
    `values` holds the fields as the test produced them, before conversion. The
    renderer of the output's type is also the one for `details`, when it
    renders details."""
    if not _registry:
        return {}
    found: dict[str, str] = {}
    for field in _TYPE_MATCHED_FIELDS:
        value = values.get(field)
        if value is None:
            continue
        name = _find_renderer_name(value)
        if name is None:
            continue
        entry = _registry[name]
        if entry.render is not None:
            found[field] = name
        if field == "output" and entry.render_details is not None:
            found["details"] = name
    return found


def _find_renderer_name(value: Any) -> str | None:
    for qualified in qualified_names(value):
        for name, entry in _registry.items():
            if qualified in entry.native_types:
                return name
    return None


def render_registered(value: Any, *, name: str, field: str) -> View | None:
    """The view the renderer registered as `name` gives `value`, the value of
    `field` as it was validated into a record. None when the renderer is gone
    or failed."""
    entry = _registry.get(name)
    render = None
    if entry is not None:
        render = entry.render_details if field == "details" else entry.render
    if render is None:
        return None
    view = render_view(value, render=render, described=f"the {name!r} renderer")
    return None if view is None else view.model_copy(update={"renderer": name})


def render_view(value: Any, *, render: Renderer, described: str) -> View | None:
    """The view `render` gives `value`, or None when it fails. `described` names
    the renderer in the warning."""
    # Logged, not warned, because a warning fails a suite that runs under
    # `filterwarnings = error`. A renderer must never fail an eval.
    try:
        view = render(to_stored_form(value))
    except Exception:
        _logger.warning(
            "%s raised, so the value is stored without a view",
            described,
            exc_info=True,
        )
        return None
    # The type says a renderer returns a View. A user's function may not.
    if not isinstance(view, View):  # pyright: ignore[reportUnnecessaryIsInstance]
        _logger.warning(
            "%s returned %s, not an evaltrack.views.View, so the value is "
            "stored without a view",
            described,
            type(view).__qualname__,
        )
        return None
    return view
