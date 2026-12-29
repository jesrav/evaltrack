"""A run as a page first receives it, and a single case whole.

A run can hold values of hundreds of kilobytes, and a browser that receives them all at
once freezes. So the run view replaces each large input, expected output, metadata,
attempt output and attempt details with an envelope, `{"$deferred": {...}}`. A page that
can fetch gets the whole case when a pane needs it.

An envelope holds a preview for the table cell, the size, a hash, and the address of the
value. The hash covers the same part of a value that is compared for a small value, so
two runs diff the same way whatever the size.

The views of a run are stored beside it. A page gets them inside the run view, each next
to what it shows: a case and an attempt have `views`, keyed by field, and a result has
`view`. Views that name a test, a case, an attempt or a result the run does not have are
left out.

A large view of a value is replaced in the same way as a value. Its envelope says
`"view": true`, and its preview is the view's summary, which is all a table cell shows of a
view.
"""

import hashlib
import json
from typing import Any

from evaltrack.core.run_record import (
    CaseRecord,
    RunRecord,
    dump_plain,
    dump_plain_json,
)
from evaltrack.core.run_views import CaseViews, RunViews, views_for_run

INLINE_VALUE_BYTES: int = 16 * 1024
"""The stored size above which a value is deferred. A model's answer stays
inline, so the common case needs no second request."""

DEFERRED_KEY = "$deferred"

PREVIEW_CHARS = 200

# The case fields that a table cell shows.
_CASE_FIELDS = ("inputs", "expected_output", "metadata")

# The keys the frontend unwraps to find the answer in a wrapped result. Keep
# them the same as `getPrimaryView` in the frontend, so that a preview shows
# what a cell shows.
_RESULT_KEYS = frozenset({"output", "result", "answer", "content"})


def _primary_view(value: Any, depth: int = 0) -> Any:
    if depth >= 4 or not isinstance(value, dict):
        return value
    public = [k for k in value if not str(k).startswith("_")]
    if len(public) == 1 and public[0] in _RESULT_KEYS:
        return _primary_view(value[public[0]], depth + 1)
    return value


def _build_preview(value: Any, data: bytes) -> str:
    primary = _primary_view(value)
    if isinstance(primary, str):
        return primary[:PREVIEW_CHARS]
    text = data if primary is value else dump_plain_json(primary)
    return text.decode()[:PREVIEW_CHARS]


def _hash_primary_view(value: Any) -> str:
    """The hash of the primary view, with keys sorted, so that key order is no
    change."""
    plain = json.loads(dump_plain_json(_primary_view(value)))
    text = json.dumps(plain, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _defer(value: Any, *, limit: int, address: dict[str, Any]) -> Any:
    """`value` itself when it stores small, else its envelope."""
    if value is None:
        return value
    data = dump_plain_json(value)
    if len(data) <= limit:
        return value
    return {
        DEFERRED_KEY: {
            "preview": _build_preview(value, data),
            "size": len(data),
            "sha256": _hash_primary_view(value),
            **address,
        }
    }


def _defer_views(views: dict[str, Any], *, limit: int, address: dict[str, Any]) -> None:
    """Replace each large view in `views` with its envelope, in place."""
    for field, view in views.items():
        data = dump_plain_json(view)
        if len(data) <= limit:
            continue
        views[field] = {
            DEFERRED_KEY: {
                "preview": view.get("summary") or "",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                **address,
                "field": field,
                "view": True,
            }
        }


def _merge_case_views(case: dict[str, Any], views: CaseViews) -> None:
    """Put the views of one case into its plain form, in place."""
    plain = dump_plain(views)
    if plain["views"]:
        case["views"] = plain["views"]
    # `zip` stops at the shorter, so views of an attempt the case does not
    # have are left out.
    for attempt, attempt_views in zip(
        case["attempts"], plain["attempts"], strict=False
    ):
        if attempt_views["views"]:
            attempt["views"] = attempt_views["views"]
        for name, view in attempt_views["results"].items():
            if name in attempt["results"]:
                attempt["results"][name]["view"] = view


def build_run_view(
    run: RunRecord,
    *,
    views: RunViews | None = None,
    limit: int | None = INLINE_VALUE_BYTES,
) -> Any:
    """The run view as plain data, with `views`, the views of the run, merged in.
    Every value and view over `limit` bytes is replaced by its envelope. None
    keeps every one."""
    plain = dump_plain(run)
    views = views_for_run(views, run=run)
    for nodeid, test in plain["tests"].items():
        # A run saved before 0.3.0 can hold `raw_results`, the runner's own
        # reports. They are large, and no page shows them.
        test.pop("raw_results", None)
        test_views = views.tests.get(nodeid) if views is not None else None
        if test_views is None:
            continue
        for case_id, case_views in test_views.cases.items():
            if case_id in test["cases"]:
                _merge_case_views(test["cases"][case_id], case_views)
    if limit is None:
        return plain
    for nodeid, test in plain["tests"].items():
        for case_id, case in test["cases"].items():
            address = {"run": run.id, "test": nodeid, "case": case_id}
            for field in _CASE_FIELDS:
                case[field] = _defer(
                    case[field], limit=limit, address={**address, "field": field}
                )
            _defer_views(case.get("views", {}), limit=limit, address=address)
            for index, attempt in enumerate(case["attempts"]):
                attempt["output"] = _defer(
                    attempt["output"],
                    limit=limit,
                    address={**address, "field": "output", "attempt": index},
                )
                # A converter can set a large part of the output apart into the
                # details, so they are deferred like the output.
                if attempt.get("details"):
                    attempt["details"] = _defer(
                        attempt["details"],
                        limit=limit,
                        address={**address, "field": "details", "attempt": index},
                    )
                _defer_views(
                    attempt.get("views", {}),
                    limit=limit,
                    address={**address, "attempt": index},
                )
    return plain


def dump_run_view_json(
    run: RunRecord,
    *,
    views: RunViews | None = None,
    limit: int = INLINE_VALUE_BYTES,
) -> bytes:
    """`build_run_view` as JSON."""
    return dump_plain_json(build_run_view(run, views=views, limit=limit))


def dump_case_json(case: CaseRecord, *, views: CaseViews | None = None) -> bytes:
    """One case whole, with its `views` merged in, for the values and the views
    the run view deferred."""
    plain = dump_plain(case)
    if views is not None:
        _merge_case_views(plain, views)
    return dump_plain_json(plain)
