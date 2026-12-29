"""Reading the views of a run for a page, and keeping them beside a run file.

A view only changes how a value is shown, so views that cannot be read never
cost the run: the run is shown without them.
"""

import logging
import os
import uuid
from pathlib import Path

from pydantic import ValidationError

from evaltrack.core.errors import CorruptRecordError, UnsupportedSchemaError
from evaltrack.core.run_record import RunRecord
from evaltrack.core.run_views import (
    RunViews,
    dump_run_views_json,
    parse_run_views_json,
    views_for_run,
)
from evaltrack.repositories.repository import RunRepository

_logger = logging.getLogger(__name__)


def load_readable_views(repo: RunRepository, run: RunRecord) -> RunViews | None:
    """The views `repo` holds for `run`, or None when it holds none or this
    evaltrack cannot read them. The failure is logged.

    Raises:
        RepositoryUnavailableError: when the storage cannot serve the read.
    """
    try:
        return views_for_run(repo.load_views(run.id), run=run)
    except (CorruptRecordError, UnsupportedSchemaError) as exc:
        _logger.warning("run %s is shown without its views: %s", run.id, exc)
        return None


def views_file_of(run_file: Path) -> Path:
    """Where the views of the run in `run_file` are kept: a file beside it."""
    return run_file.with_name(run_file.name + ".views.json")


def write_views_file(views: RunViews | None, *, run_file: Path) -> None:
    """Write `views` beside `run_file`. None removes the file, so that the views
    of an earlier run at the same path do not stay behind."""
    path = views_file_of(run_file)
    if views is None:
        path.unlink(missing_ok=True)
        return
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        # Views show the values of a run, so the file is owner-only like it.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as staged:
            staged.write(dump_run_views_json(views))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_views_file(run: RunRecord, *, run_file: Path) -> RunViews | None:
    """The views beside `run_file`, or None when there are none, when they are
    those of another run, or when this evaltrack cannot read them. The failure
    is logged."""
    path = views_file_of(run_file)
    try:
        return views_for_run(parse_run_views_json(path.read_bytes()), run=run)
    except FileNotFoundError:
        return None
    except (OSError, ValidationError, UnsupportedSchemaError) as exc:
        _logger.warning("the run in %s is shown without its views: %s", run_file, exc)
        return None
