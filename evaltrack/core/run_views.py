"""The views of a run, which are stored beside the run and never in it.

A run is the record of what an eval produced. A view is how a renderer chose to
show part of it, so it is kept apart: the run stays the same whatever renderer
ran, and a run with no view stores nothing here.

The tree follows the run's. A test is found by its nodeid, a case by its id,
and an attempt by its place among the case's attempts.

Experimental, like the block format.
"""

from typing import Final

from pydantic import BaseModel, ConfigDict, StrictInt

from evaltrack.core.errors import UnsupportedSchemaError
from evaltrack.core.run_record import RunId, RunRecord, dump_plain, dump_plain_json
from evaltrack.core.views import View

RUN_VIEWS_SCHEMA_VERSION: Final = 1
"""The shape of the stored views of a run. Bump it when an older reader would
misread them."""


class AttemptViews(BaseModel):
    """The views of one attempt.

    Attributes:
        views: How to show `output` and `details`, keyed by the field's name.
        results: How to show a result, keyed by the result's name.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True, extra="allow")

    views: dict[str, View] = {}
    results: dict[str, View] = {}

    @property
    def empty(self) -> bool:
        return not self.views and not self.results


class CaseViews(BaseModel):
    """The views of one case.

    Attributes:
        views: How to show `inputs`, `expected_output` and `metadata`, keyed by
            the field's name.
        attempts: The views of each attempt, in the order of the case's
            attempts. An attempt with no view still has its place.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True, extra="allow")

    views: dict[str, View] = {}
    attempts: list[AttemptViews] = []

    @property
    def empty(self) -> bool:
        return not self.views and all(attempt.empty for attempt in self.attempts)


class TestViews(BaseModel):
    """The views of one test, keyed by case id. A case with no view has no
    entry."""

    # Not a test class, whatever pytest makes of the name.
    __test__ = False

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True, extra="allow")

    cases: dict[str, CaseViews] = {}


class RunViews(BaseModel):
    """The views of one run.

    Attributes:
        views_schema_version: `RUN_VIEWS_SCHEMA_VERSION` when they were stored.
        run_id: The run they show.
        tests: The views of each test, keyed by nodeid. A test with no view
            has no entry.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True, extra="allow")

    views_schema_version: int = RUN_VIEWS_SCHEMA_VERSION
    run_id: RunId
    tests: dict[str, TestViews] = {}


class _SchemaStamp(BaseModel):
    views_schema_version: StrictInt


def parse_run_views_json(data: bytes) -> RunViews:
    """Parse the stored views of a run.

    Raises:
        UnsupportedSchemaError: when they were stored under another schema.
        pydantic.ValidationError: when the bytes do not parse as the views of
            a run.
    """
    stamp = _SchemaStamp.model_validate_json(data)
    if stamp.views_schema_version != RUN_VIEWS_SCHEMA_VERSION:
        raise UnsupportedSchemaError(
            f"these views were stored under views schema "
            f"{stamp.views_schema_version}, and this evaltrack reads "
            f"{RUN_VIEWS_SCHEMA_VERSION}. Use the evaltrack that reads it."
        )
    return RunViews.model_validate_json(data)


def dump_run_views_json(views: RunViews) -> bytes:
    """Serialize the views of a run to compact JSON, as a run is serialized."""
    return dump_plain_json(dump_plain(views))


def views_for_run(views: RunViews | None, *, run: RunRecord) -> RunViews | None:
    """`views` when they are the views of `run`, else None. Views filed under one
    run must never show on another."""
    if views is None or views.run_id != run.id:
        return None
    return views
