"""The contract a platform's exporter fills in."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from evaltrack.core.errors import EvaltrackError
from evaltrack.core.run_record import RunRecord

Platform = Literal["mlflow"]


class ExportError(EvaltrackError):
    """The platform did not take the run. The message names the step that
    failed. No platform SDK exception type escapes an exporter."""


class RunSource(BaseModel):
    """What the exporter is told about a run that the run record does not hold.

    Attributes:
        ref: The ref that named the run, when one did.
        pr: The PR number that ref's latest move recorded, when it recorded one.
        report_html: The run's single-file report, to store beside the copy.
    """

    model_config = ConfigDict(frozen=True)

    ref: str | None = None
    pr: int | None = None
    report_html: str | None = None


class ExportResult(BaseModel):
    """What one export did.

    Attributes:
        platform: Where the run went.
        platform_run_id: The platform's own id for the copy of the run.
        url: Where to open the copy in a browser, when the platform has a page
            for it. Never carries a credential.
        created: False when the platform already held the run, so nothing was
            written.
        attempts: The attempts this call wrote. 0 when `created` is False.
        warnings: What was changed on the way, such as a value cut to the
            platform's length limit.
    """

    model_config = ConfigDict(frozen=True)

    platform: Platform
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
