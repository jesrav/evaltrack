"""Copies of a stored run on other platforms. Experimental.

The evaltrack repository stays the source of truth. A platform gets a copy to
look at, and nothing is read back from it.

Each platform's exporter is its own module, imported only when it is used, so
its SDK stays optional.
"""

from evaltrack.exporters.protocol import Exporter as Exporter
from evaltrack.exporters.protocol import ExportError as ExportError
from evaltrack.exporters.protocol import ExportResult as ExportResult
from evaltrack.exporters.protocol import Platform as Platform
from evaltrack.exporters.protocol import RunSource as RunSource
