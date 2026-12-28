"""The registry finds the exporter plugins that are installed."""

import importlib.metadata
from collections.abc import Iterable

from evaltrack.exporters.protocol import (
    ENTRY_POINT_GROUP,
    ExporterFactory,
    ExporterUnavailableError,
)


def _installed_entry_points() -> Iterable[importlib.metadata.EntryPoint]:
    """The entry points of the installed exporter plugins. A function of its
    own, so a test can swap them out."""
    return importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)


def list_exporters() -> list[str]:
    """List the installed exporters without loading any of them.

    Returns:
        The names of the exporters, sorted.
    """
    return sorted({entry_point.name for entry_point in _installed_entry_points()})


def load_exporter(name: str) -> ExporterFactory:
    """Load the installed exporter called `name`.

    Args:
        name: The name of the exporter's entry point.

    Returns:
        The exporter's factory.

    Raises:
        ExporterUnavailableError: when no installed plugin has the name, when
            more than one has it, or when the plugin that has it does not load.
    """
    found = [
        entry_point
        for entry_point in _installed_entry_points()
        if entry_point.name == name
    ]
    if not found:
        installed = list_exporters()
        raise ExporterUnavailableError(
            f"no exporter named {name!r} is installed. Installed exporters: "
            f"{', '.join(installed) or 'none'}. An exporter is a plugin package, "
            "installed beside evaltrack."
        )
    # One package found twice on the path gives the same origin, and is no clash.
    origins = sorted({_describe_origin(entry_point) for entry_point in found})
    if len(origins) > 1:
        raise ExporterUnavailableError(
            f"more than one installed plugin has an exporter named {name!r}: "
            f"{' and '.join(origins)}. Uninstall all but one of them."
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


def _describe_origin(entry_point: importlib.metadata.EntryPoint) -> str:
    dist = entry_point.dist
    if dist is None:
        return f"`{entry_point.value}`"
    return f"the package {dist.name} {dist.version} (`{entry_point.value}`)"
