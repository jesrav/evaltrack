"""A single-file HTML report of a recorded run. The run is embedded in the page,
so it opens anywhere with no server and no network."""

import base64
import importlib.metadata
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, BaseModel

from evaltrack.config import PrUrlTemplate
from evaltrack.core.errors import CorruptRecordError, RepositoryUnavailableError
from evaltrack.core.files import INLINE_IMAGE_TYPES, iter_fingerprints, sniff_media_type
from evaltrack.core.refs import BASELINE_REF, Ref
from evaltrack.core.run_record import RunRecord, dump_plain, dump_plain_json
from evaltrack.core.run_views import RunViews
from evaltrack.readback.mainline import (
    NoRemote,
    baseline_run_for,
    mainline_entry_for,
    run_history_over,
)
from evaltrack.readback.models import MainlineEntry, RunHistory
from evaltrack.readback.refs import refs_pointing_at
from evaltrack.readback.run_view import INLINE_VALUE_BYTES, build_run_view
from evaltrack.repositories import RunRepository
from evaltrack.repositories.files import FileReader
from evaltrack.repositories.views import load_readable_views

_logger = logging.getLogger(__name__)

# The frontend build writes this file.
TEMPLATE_PATH = Path(__file__).parent / "static" / "report.html"

# The empty script element in the template, as the build writes it. The report
# puts its JSON between these two tags, and the page reads the element by id.
_SLOT_OPEN = '<script type="application/json" id="evaltrack-data">'
_SLOT_CLOSE = "</script>"

EMBEDDED_IMAGE_BYTES: int = 256 * 1024
"""The largest image a report embeds unless it is asked for every file."""


class ReportData(BaseModel):
    """What a report embeds. It is the run, and what the mainline says about it.

    `via_ref` is the ref that named the run, when a ref did. `refs` are the refs that
    point at the run in its own repository. `history`, `mainline` and `baseline` come
    from the mainline. `baseline` is the run that the `baseline` ref points at, or None
    when there is no such run or it is the run itself. When the mainline was not read,
    `mainline_error` says why in a few fixed words, and those three are empty.

    `run_views` and `baseline_views` are the views of the two runs. The page gets
    them inside each run, not as fields of their own.
    """

    run: RunRecord
    run_views: RunViews | None = None
    via_ref: str | None = None
    baseline: RunRecord | None = None
    baseline_views: RunViews | None = None
    refs: list[Ref] = []
    history: RunHistory = RunHistory()
    mainline: MainlineEntry | None = None
    mainline_error: str | None = None
    pr_url_template: PrUrlTemplate | None = None
    generated_at: AwareDatetime
    generated_by: str


# What the page says when it has no mainline. Shown on a page that is handed
# around, so fixed words with no host, path or error text.
_WHY_NO_MAINLINE = {
    NoRemote.NOT_CONFIGURED: "no remote is configured",
    NoRemote.DID_NOT_OPEN: "the remote did not open",
}
_REMOTE_NOT_REACHED = "the remote was not reached"
_REFLOG_DID_NOT_PARSE = "the baseline reflog did not parse"


@dataclass(frozen=True)
class _MainlineView:
    """What the mainline says about one run, or in `error` why it said nothing."""

    history: RunHistory = field(default_factory=RunHistory)
    entry: MainlineEntry | None = None
    baseline: RunRecord | None = None
    baseline_views: RunViews | None = None
    error: str | None = None


def _read_mainline(remote: RunRepository | NoRemote, run: RunRecord) -> _MainlineView:
    if isinstance(remote, NoRemote):
        return _MainlineView(error=_WHY_NO_MAINLINE[remote])
    try:
        # One read of the reflog serves all three. On a blob store each read
        # is a round trip.
        reflog = list(remote.get_reflog(BASELINE_REF))
        baseline = baseline_run_for(remote, reflog, run_id=run.id)
        return _MainlineView(
            history=run_history_over(remote, reflog, viewed_run=run),
            entry=mainline_entry_for(reflog, run.id),
            baseline=baseline,
            baseline_views=(
                load_readable_views(remote, baseline) if baseline is not None else None
            ),
        )
    except RepositoryUnavailableError as exc:
        # The detail stays out of the page, which is handed around.
        _logger.warning("the mainline was not read: %s", exc)
        return _MainlineView(error=_REMOTE_NOT_REACHED)
    except CorruptRecordError as exc:
        _logger.warning("the mainline was not read: %s", exc)
        return _MainlineView(error=_REFLOG_DID_NOT_PARSE)


def collect_report_data(
    repository: RunRepository | None,
    run: RunRecord,
    *,
    remote: RunRepository | NoRemote,
    via_ref: str | None = None,
    pr_url_template: PrUrlTemplate | None = None,
    views: RunViews | None = None,
) -> ReportData:
    """The data of a report for `run`, which `repository` holds. With no `repository`,
    the report lists no refs. `views` are the views of `run`, for a caller that has
    them. Without them they are read from `repository`. The report is the run and
    what the mainline on `remote` says about it. That is the history, where the run landed
    on the mainline, and the `baseline` run to compare against. `via_ref` is the ref
    that named the run.

    If the mainline is missing, cannot be reached, or holds a `baseline` reflog that
    does not parse, the report has the run alone and `mainline_error` says why. A
    promoted run this evaltrack cannot read is left out of the history.
    """
    mainline = _read_mainline(remote, run)
    if views is None and repository is not None:
        views = load_readable_views(repository, run)
    return ReportData(
        run=run,
        run_views=views,
        via_ref=via_ref,
        baseline=mainline.baseline,
        baseline_views=mainline.baseline_views,
        refs=[] if repository is None else refs_pointing_at(repository, run.id),
        history=mainline.history,
        mainline=mainline.entry,
        mainline_error=mainline.error,
        pr_url_template=pr_url_template,
        generated_at=datetime.now(UTC),
        generated_by=importlib.metadata.version("evaltrack"),
    )


def escape_json_for_html(json_text: str) -> str:
    """Rewrite `json_text` so that it can sit inside a `<script>` element, whatever it
    holds. The HTML parser ends the element at the first `</script` and knows no
    escaping inside it, so `<` becomes its JSON escape, which decodes back to the same
    character. `>` and `&` get the same, which costs nothing and keeps the text safe
    in a context that does decode entities. The two Unicode line terminators become
    escapes too, because some tools read a page as JavaScript source, where they end
    a line."""
    return (
        json_text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _load_template(path: Path) -> tuple[str, str]:
    """The template, split at its data slot. Read on each call, so a running process
    picks up a new build."""
    try:
        template = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FileNotFoundError(
            f"the report template is not built ({path} is missing). "
            "In a checkout, run `just frontend_build`."
        ) from None
    head, slot, tail = template.partition(_SLOT_OPEN + _SLOT_CLOSE)
    if not slot:
        raise ValueError(
            f"{path} carries no data slot, so it is not the report "
            "template this evaltrack writes. Rebuild it with `just frontend_build`."
        )
    return head, tail


def _embed_files(
    runs: Any, *, read_file: FileReader, embed_all: bool
) -> dict[str, str]:
    """The files of `runs` that the page holds, as `data:` URLs by hash. An image
    a page shows is embedded when it is small, and every stored file when
    `embed_all`. The type is the one the content shows, never the one a run
    claims, so that no file is embedded as a page."""
    embedded: dict[str, str] = {}
    for inner in iter_fingerprints(runs):
        sha256 = inner["sha256"]
        if sha256 in embedded or inner.get("stored") is not True:
            continue
        if not embed_all and inner["size"] > EMBEDDED_IMAGE_BYTES:
            continue
        content = read_file(sha256)
        if content is None:
            continue
        media_type = sniff_media_type(content)
        if media_type not in INLINE_IMAGE_TYPES:
            if not embed_all:
                continue
            media_type = "application/octet-stream"
        encoded = base64.b64encode(content).decode("ascii")
        embedded[sha256] = f"data:{media_type};base64,{encoded}"
    return embedded


def _dump_report_json(
    data: ReportData,
    *,
    inline_limit: int | None,
    read_file: FileReader | None,
    embed_all_files: bool,
) -> str:
    """The report as compact JSON. Each run is embedded as its run view. A value over
    `inline_limit` bytes is replaced by its preview and size, so the report of a large
    run stays small."""
    # The runs are dumped once, as their views, and not also whole.
    runs: dict[str, Any] = {
        "run": build_run_view(data.run, views=data.run_views, limit=inline_limit),
        "baseline": (
            build_run_view(data.baseline, views=data.baseline_views, limit=inline_limit)
            if data.baseline is not None
            else None
        ),
    }
    # Read from the views, so a file inside a value the page leaves out is
    # left out with it.
    files = (
        _embed_files(runs, read_file=read_file, embed_all=embed_all_files)
        if read_file is not None
        else {}
    )
    rest = dump_plain(data, exclude={*runs, "run_views", "baseline_views"})
    return dump_plain_json(runs | rest | {"files": files}).decode()


def render_report(
    data: ReportData,
    *,
    inline_limit: int | None = INLINE_VALUE_BYTES,
    template_path: Path | None = None,
    read_file: FileReader | None = None,
    embed_all_files: bool = False,
) -> str:
    """The report page for `data`, as one self-contained HTML document. A value over
    `inline_limit` bytes is left out. None embeds every value whole. `template_path`
    is the built page the data goes into, the shipped one when None.

    `read_file` gives the content of the files the runs hold. With it, the page
    embeds each stored image up to `EMBEDDED_IMAGE_BYTES`, and every stored file
    when `embed_all_files`. Without it, the page shows a file by its fingerprint.

    Raises:
        FileNotFoundError: when the page template is not built.
        ValueError: when the template has no data slot, so it is not the template
            that this version writes into.
    """
    head, tail = _load_template(template_path or TEMPLATE_PATH)
    payload = escape_json_for_html(
        _dump_report_json(
            data,
            inline_limit=inline_limit,
            read_file=read_file,
            embed_all_files=embed_all_files,
        )
    )
    return f"{head}{_SLOT_OPEN}{payload}{_SLOT_CLOSE}{tail}"
