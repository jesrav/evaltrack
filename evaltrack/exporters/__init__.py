"""Copies of a stored run on other platforms. Experimental.

The evaltrack repository stays the source of truth. A platform gets a copy to
look at, and nothing is read back from it.

An exporter is a plugin: it registers a factory in the `evaltrack.exporters`
entry point group, from this package or from one of its own. The names here
are what a plugin is written against.
"""

from evaltrack.exporters.protocol import ENTRY_POINT_GROUP as ENTRY_POINT_GROUP
from evaltrack.exporters.protocol import Exporter as Exporter
from evaltrack.exporters.protocol import ExporterFactory as ExporterFactory
from evaltrack.exporters.protocol import ExportError as ExportError
from evaltrack.exporters.protocol import (
    ExporterUnavailableError as ExporterUnavailableError,
)
from evaltrack.exporters.protocol import ExportResult as ExportResult
from evaltrack.exporters.protocol import ExportSettingsError as ExportSettingsError
from evaltrack.exporters.protocol import RunSource as RunSource
from evaltrack.exporters.registry import list_exporters as list_exporters
from evaltrack.exporters.registry import load_exporter as load_exporter
