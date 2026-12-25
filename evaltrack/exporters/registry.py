"""Finds the exporter plugins that are installed."""

import importlib.metadata
from collections.abc import Callable, Iterable
from typing import Any, Protocol

from evaltrack.exporters.protocol import (
    ENTRY_POINT_GROUP,
    ExporterFactory,
    ExporterUnavailableError,
)


class ExporterEntryPoint(Protocol):
    """What the registry reads of an entry point. `importlib.metadata.EntryPoint`
    is one."""

    @property
    def name(self) -> str: ...

    @property
    def value(self) -> str: ...

    def load(self) -> Any: ...


EntryPointSource = Callable[[], Iterable[ExporterEntryPoint]]
"""Gives the entry points of the exporter group."""


def installed_entry_points() -> Iterable[ExporterEntryPoint]:
    """The exporter entry points of the distributions installed beside
    evaltrack."""
    return importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)


def list_exporters(
    *, entry_points: EntryPointSource = installed_entry_points
) -> list[str]:
    """The names of the installed exporters, sorted. Loads none of them."""
    return sorted({entry_point.name for entry_point in entry_points()})


def load_exporter(
    name: str, *, entry_points: EntryPointSource = installed_entry_points
) -> ExporterFactory:
    """The factory of the installed exporter called `name`.

    Raises:
        ExporterUnavailableError: when no installed plugin has the name, or
            when the plugin that has it does not load.
    """
    found = [entry_point for entry_point in entry_points() if entry_point.name == name]
    if not found:
        installed = list_exporters(entry_points=entry_points)
        raise ExporterUnavailableError(
            f"no exporter named {name!r} is installed. Installed exporters: "
            f"{', '.join(installed) or 'none'}. An exporter is a plugin package, "
            "installed beside evaltrack."
        )
    entry_point = found[0]
    try:
        return entry_point.load()
    except Exception as exc:
        # A plugin is someone else's code, and whatever it raises on import
        # must name the plugin rather than read as a bug in evaltrack.
        raise ExporterUnavailableError(
            f"the exporter {name!r} from {_describe_origin(entry_point)} could "
            f"not be loaded: {type(exc).__name__}: {exc}"
        ) from exc


def _describe_origin(entry_point: ExporterEntryPoint) -> str:
    dist = getattr(entry_point, "dist", None)
    if dist is None:
        return f"`{entry_point.value}`"
    return f"the package {dist.name} {dist.version} (`{entry_point.value}`)"
