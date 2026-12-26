"""The contract between evaltrack and an exporter plugin. Experimental."""

from collections.abc import Callable, Mapping
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from evaltrack.core.errors import EvaltrackError
from evaltrack.core.run_record import RunRecord

ENTRY_POINT_GROUP = "evaltrack.exporters"
"""The entry point group a plugin registers its factory in. The name of the
entry point is the name a user gives to `evaltrack export --to`."""


class ExportError(EvaltrackError):
    """The platform did not take the run. The message names the step that
    failed, and carries no credential. No platform SDK exception type escapes
    an exporter."""


class ExportSettingsError(EvaltrackError):
    """The settings do not make an exporter: one is missing, unknown or has a
    value the platform cannot use. The message names the setting, and never
    quotes a value that can hold a credential."""


class ExporterUnavailableError(EvaltrackError):
    """No installed plugin has the name asked for, or the one that has it
    could not be loaded."""


class RunSource(BaseModel):
    """What the exporter is told about a run that the run record does not hold.

    Attributes:
        ref: The ref that named the run, when one did.
        pr: The PR number that ref's latest move recorded, when it recorded one.
        report_html: The run's single-file report, to store beside the copy
            when the platform stores files.
    """

    model_config = ConfigDict(frozen=True)

    ref: str | None = None
    pr: int | None = None
    report_html: str | None = None


class ExportResult(BaseModel):
    """The result of one export.

    Attributes:
        platform_run_id: The platform's own id for the copy of the run.
        url: Where to open the copy in a browser, when the platform has a page
            for it. Never carries a credential.
        created: False when the platform already held the run, so nothing was
            written.
        attempts: The attempts this call wrote. 0 when `created` is False.
        warnings: The values the exporter changed to fit the platform, such as
            a value cut to the platform's length limit.
    """

    model_config = ConfigDict(frozen=True)

    platform_run_id: str
    url: str | None = None
    created: bool
    attempts: int = 0
    warnings: list[str] = []


class Exporter(Protocol):
    """Copies one stored run to one platform."""

    def export(self, run: RunRecord, *, source: RunSource) -> ExportResult:
        """Write `run` to the platform, unless the platform already holds it.

        The run's id is its identity there, so a repeat writes nothing.

        Raises:
            ExportError: when the platform refuses a write.
        """
        ...


ExporterFactory = Callable[[Mapping[str, str]], Exporter]
"""What a plugin's entry point names: a callable that makes an exporter from
its settings.

The settings are the `[tool.evaltrack.export.<name>]` table with the command's
`--set KEY=VALUE` pairs on top, all as text. Anything else the platform needs,
such as a credential from the environment, the factory reads itself.

It raises `ExportSettingsError` for settings it cannot use, and `ExportError`
when the platform cannot be reached. It writes nothing to the platform.
"""
