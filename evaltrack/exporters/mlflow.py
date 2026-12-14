"""Copies a stored run into MLflow's GenAI evaluation format. Experimental.

One evaltrack run becomes one MLflow run, which carries the run file, the
outcome of every test as tags and the pass rates as metrics. Each attempt of
each test becomes a trace linked to that run, with the attempt's results as
feedback on it.

The trace is a container for the attempt's results. It is not a trace of the
system under test.

Needs the `evaltrack[mlflow]` extra.
"""

import itertools
import json
import os
import posixpath
import re
import tempfile
from collections import Counter
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit

import mlflow
from mlflow import MlflowClient
from mlflow.entities import (
    AssessmentError,
    AssessmentSource,
    AssessmentSourceType,
    Metric,
    NoOpSpan,
    Run,
    RunStatus,
    SpanStatus,
    SpanStatusCode,
)
from mlflow.exceptions import MlflowException
from mlflow.tracing.constant import AssessmentMetadataKey

from evaltrack.core.run_record import (
    FAILING_OUTCOMES,
    AttemptRecord,
    CaseRecord,
    RecordedTest,
    RunRecord,
    dump_run_json,
)
from evaltrack.exporters.protocol import ExportError, ExportResult, RunSource

RUN_ID_TAG = "evaltrack.run_id"

_TRACKING_URI_ENV = "MLFLOW_TRACKING_URI"
_ASYNC_TRACES_ENV = "MLFLOW_ENABLE_ASYNC_TRACE_LOGGING"
_QUIET_LINKS_ENV = "MLFLOW_SUPPRESS_PRINTING_URL_TO_STDOUT"
_MANAGED_ENV = (_TRACKING_URI_ENV, _ASYNC_TRACES_ENV)

# MLflow's limits on a tag. Its own truncation depends on an environment
# variable, so the cut is made here.
_MAX_KEY_LENGTH = 250
_MAX_TAG_VALUE_LENGTH = 8000

# What MLflow accepts in a run tag key and a metric name.
_UNSAFE_KEY_CHARACTERS = re.compile(r"[^\w.\- /]")

# `link_traces_to_run` and `delete_traces` take at most this many ids a call.
_TRACE_BATCH = 100

# `log_batch` takes at most this many metrics a call.
_METRIC_BATCH = 1000

_PAGE = 500

_Page = TypeVar("_Page")


class MlflowExporter:
    """Writes runs to one experiment of one MLflow tracking server.

    Not safe to use from two threads at once, or while the process traces its
    own work with MLflow: writing a trace needs MLflow's process-wide tracking
    URI, which an export sets and puts back.
    """

    def __init__(self, tracking_uri: str, *, experiment: str) -> None:
        """`tracking_uri` is anything MLflow takes as one. `experiment` is the
        experiment's name, created on the first export when it is missing.

        Raises:
            ExportError: when MLflow cannot open `tracking_uri`.
        """
        self._tracking_uri = tracking_uri
        self._experiment = experiment
        with self._step("opening the tracking URI"):
            self._client = MlflowClient(tracking_uri=tracking_uri)

    def export(self, run: RunRecord, *, source: RunSource) -> ExportResult:
        """Write `run` to the experiment, unless the experiment already holds it.

        The run's id is its identity in MLflow. A complete earlier export is
        left as it is, and what an interrupted one left is deleted first.

        Raises:
            ExportError: when MLflow refuses a write. What was written until
                then stays, unfinished, and the next export replaces it.
        """
        # MLflow prints two lines of links to stdout for each run it finishes on
        # a server. The caller gets the one link that matters in the result.
        links_before = os.environ.get(_QUIET_LINKS_ENV)
        os.environ[_QUIET_LINKS_ENV] = "true"
        try:
            return self._export(run, source=source)
        finally:
            _restore_env(_QUIET_LINKS_ENV, links_before)

    def _export(self, run: RunRecord, *, source: RunSource) -> ExportResult:
        with self._step("opening the experiment"):
            experiment_id = self._open_experiment()
        with self._step("looking for an earlier export"):
            earlier = self._find_exports(experiment_id, evaltrack_run_id=run.id)
        finished = [found for found in earlier if _is_finished(found)]
        if finished:
            return self._build_result(finished[0], created=False)
        with self._step("deleting an unfinished earlier export"):
            for unfinished in earlier:
                self._delete_export(unfinished, evaltrack_run_id=run.id)

        notes = _Notes()
        started_ms = int(run.created_at.timestamp() * 1000)
        tests = _plan_tests(run, notes=notes)
        with self._step("creating the run"):
            created = self._client.create_run(
                experiment_id,
                start_time=started_ms,
                run_name=run.id,
                tags=_build_run_tags(run, tests=tests, source=source, notes=notes),
            )
        target = _Target(
            experiment_id=experiment_id,
            mlflow_run_id=created.info.run_id,
            evaltrack_run_id=run.id,
            started_ms=started_ms,
        )
        with self._step("storing the run file"):
            # Through a file, since that is the way to store the run's exact bytes.
            with tempfile.TemporaryDirectory() as directory:
                Path(directory, "run.json").write_bytes(dump_run_json(run))
                if source.report_html is not None:
                    Path(directory, "report.html").write_text(
                        source.report_html, encoding="utf-8"
                    )
                self._client.log_artifacts(target.mlflow_run_id, directory, "evaltrack")

        attempts = 0
        # One count over the whole run, so the tests keep their order too.
        positions = itertools.count()
        with self._tracing_to_this_server():
            for test in tests:
                attempts += self._export_attempts(
                    list(_walk_attempts(test, positions=positions)), target=target
                )
        with self._step("logging the metrics"):
            metrics = [
                Metric(notes.safe_key(name, what="metric name"), value, started_ms, 0)
                for name, value in _compute_metrics(tests).items()
            ]
            for start in range(0, len(metrics), _METRIC_BATCH):
                self._client.log_batch(
                    target.mlflow_run_id,
                    metrics=metrics[start : start + _METRIC_BATCH],
                    synchronous=True,
                )

        # Last, because a finished run is what says the export is whole.
        with self._step("finishing the run"):
            self._client.set_terminated(
                target.mlflow_run_id,
                RunStatus.to_string(RunStatus.FINISHED),
                started_ms,
            )
        return self._build_result(
            created, created=True, attempts=attempts, warnings=notes.warnings
        )

    def _open_experiment(self) -> str:
        found = self._client.get_experiment_by_name(self._experiment)
        if found is not None:
            return found.experiment_id
        return self._client.create_experiment(self._experiment)

    def _export_attempts(self, attempts: "list[_Attempt]", *, target: "_Target") -> int:
        """Write one test's attempts as traces with their feedback, linked to
        the run. Return how many there were."""
        if not attempts:
            return 0
        what = f"test {attempts[0].test.nodeid!r}"
        with self._step(f"writing the traces of {what}"):
            trace_ids = [self._write_trace(a, target=target) for a in attempts]
        with self._step(f"logging the feedback of {what}"):
            for trace_id, attempt in zip(trace_ids, attempts, strict=True):
                _log_assessments(trace_id, attempt, mlflow_run_id=target.mlflow_run_id)
        with self._step(f"linking the traces of {what}"):
            for batch in _batched(trace_ids):
                self._client.link_traces_to_run(batch, target.mlflow_run_id)
        return len(attempts)

    def _write_trace(self, attempt: "_Attempt", *, target: "_Target") -> str:
        # The record holds no start time for an attempt. A millisecond apart,
        # in the order the record has them, so that MLflow, which sorts by
        # time, keeps a case's attempts together and in order.
        start_ns = (target.started_ms + attempt.position) * 1_000_000
        duration = attempt.record.task_duration
        task_errors = [
            str(error.message)
            for error in attempt.record.errors
            if error.evaluator is None
        ]
        span = self._client.start_trace(
            name=attempt.case_id,
            inputs=attempt.stored_inputs,
            tags=_build_trace_tags(attempt, evaltrack_run_id=target.evaltrack_run_id),
            experiment_id=target.experiment_id,
            start_time_ns=start_ns,
        )
        if isinstance(span, NoOpSpan):
            raise ExportError(
                "MLflow tracing is disabled or sampled out in this process, so "
                "the attempts cannot be written. Enable it and export again."
            )
        self._client.end_trace(
            span.trace_id,
            outputs=attempt.stored_output,
            status=(
                SpanStatus(SpanStatusCode.ERROR, "; ".join(task_errors))
                if task_errors
                else SpanStatus(SpanStatusCode.OK)
            ),
            # With no duration the trace ends where it starts. MLflow's default
            # is now, which would time the attempt from the run to the export.
            end_time_ns=start_ns + int((duration or 0.0) * 1_000_000_000),
        )
        return span.trace_id

    def _delete_export(self, unfinished: Run, *, evaltrack_run_id: str) -> None:
        """Delete what an interrupted export left. The traces are found by their
        own tag, since the export may have stopped before linking them."""
        experiment_id = unfinished.info.experiment_id
        trace_ids = _read_all_pages(
            lambda token: self._client.search_traces(
                locations=[experiment_id],
                filter_string=f"tags.`{RUN_ID_TAG}` = '{evaltrack_run_id}'",
                max_results=_PAGE,
                include_spans=False,
                page_token=token,
            ),
            read=lambda trace: trace.info.trace_id,
        )
        for batch in _batched(trace_ids):
            self._client.delete_traces(experiment_id, trace_ids=batch)
        self._client.delete_run(unfinished.info.run_id)

    def _find_exports(self, experiment_id: str, *, evaltrack_run_id: str) -> list[Run]:
        return _read_all_pages(
            lambda token: self._client.search_runs(
                [experiment_id],
                filter_string=f"tags.`{RUN_ID_TAG}` = '{evaltrack_run_id}'",
                max_results=_PAGE,
                page_token=token,
            ),
            read=lambda run: run,
        )

    def _build_result(
        self,
        exported: Run,
        *,
        created: bool,
        attempts: int = 0,
        warnings: Sequence[str] = (),
    ) -> ExportResult:
        return ExportResult(
            platform="mlflow",
            platform_run_id=exported.info.run_id,
            url=_build_run_url(self._tracking_uri, exported),
            created=created,
            attempts=attempts,
            warnings=list(warnings),
        )

    @contextmanager
    def _step(self, doing: str) -> Generator[None]:
        """Turn MLflow's refusal of a write into an `ExportError` that names the
        step."""
        try:
            yield
        except MlflowException as exc:
            reason = _leave_out_uri(exc.message, self._tracking_uri)
            raise ExportError(f"MLflow export failed while {doing}: {reason}") from None

    @contextmanager
    def _tracing_to_this_server(self) -> Generator[None]:
        """Point MLflow's process-wide tracing at this exporter's server, and
        put back what was there.

        Starting a trace and logging an assessment have no form that takes a
        client: both read the process-wide tracking URI. Setting that URI also
        writes it into the environment.

        Traces are written in the foreground meanwhile. MLflow's default is a
        background queue, and feedback on a trace that is not stored yet is
        refused. The environment is the one switch for it, read when the URI
        changes.
        """
        env_before = {name: os.environ.get(name) for name in _MANAGED_ENV}
        uri_before = mlflow.get_tracking_uri() if mlflow.is_tracking_uri_set() else None
        if uri_before == env_before[_TRACKING_URI_ENV]:
            # MLflow does not say whether the URI was set in code or only read
            # from the environment, and it resolves both to the same place.
            # Putting it back through the environment alone keeps a later
            # change of the variable effective.
            uri_before = None
        os.environ[_ASYNC_TRACES_ENV] = "false"
        # MLflow rebuilds its tracing only on a change of URI, so a URI that is
        # already this one would keep the background queue. None unsets the
        # URI, which the annotation leaves out.
        mlflow.set_tracking_uri(None)  # pyright: ignore[reportArgumentType]
        mlflow.set_tracking_uri(self._tracking_uri)
        try:
            yield
        finally:
            _restore_env(_ASYNC_TRACES_ENV, env_before[_ASYNC_TRACES_ENV])
            mlflow.set_tracking_uri(uri_before)  # pyright: ignore[reportArgumentType]
            _restore_env(_TRACKING_URI_ENV, env_before[_TRACKING_URI_ENV])


def _leave_out_uri(message: str, tracking_uri: str) -> str:
    """`message` without the tracking URI, which MLflow can quote and which can
    hold a credential."""
    message = message.replace(tracking_uri, "<tracking uri>")
    try:
        password = urlsplit(tracking_uri).password
    except ValueError:
        return message
    return message.replace(password, "***") if password else message


def _restore_env(name: str, value: str | None) -> None:
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


@dataclass(frozen=True)
class _Target:
    """Where one export writes."""

    experiment_id: str
    mlflow_run_id: str
    evaltrack_run_id: str
    started_ms: int


@dataclass(frozen=True)
class _TestExport:
    """One test on its way into the experiment."""

    nodeid: str
    name: str
    """What the test is called in tag keys, metric names and feedback."""
    test: RecordedTest
    stored_cases: dict[str, Any]
    """The test's cases as the run file stores them, so that a user value
    with no JSON form has already been degraded."""


@dataclass(frozen=True)
class _Attempt:
    """One attempt, with its user values as the run file stores them."""

    test: _TestExport
    case_id: str
    case: CaseRecord
    index: int
    position: int
    """Where the attempt comes among all of the run's attempts."""
    record: AttemptRecord
    stored_inputs: Any
    stored_expected_output: Any
    stored_output: Any


class _Notes:
    """Collects what the export changed on the way, each change once."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def _add(self, warning: str) -> None:
        if warning not in self.warnings:
            self.warnings.append(warning)

    def safe_key(self, key: str, *, what: str) -> str:
        """`key` as MLflow accepts a run tag key or a metric name."""
        safe = _UNSAFE_KEY_CHARACTERS.sub("_", key)[:_MAX_KEY_LENGTH]
        if posixpath.normpath(safe) != safe or safe.startswith("/"):
            # MLflow reads a key as a path, and refuses one that does not
            # normalize to itself.
            safe = safe.replace("/", "_")
        if safe != key:
            self._add(f"{what} {key!r} was written as {safe!r}")
        return safe

    def cut_value(self, value: str, *, key: str) -> str:
        if len(value) <= _MAX_TAG_VALUE_LENGTH:
            return value
        self._add(
            f"the value of tag {key!r} was cut from {len(value)} to "
            f"{_MAX_TAG_VALUE_LENGTH} characters"
        )
        return value[:_MAX_TAG_VALUE_LENGTH]

    def build_tags(self, values: dict[str, object | None]) -> dict[str, str]:
        """Run tags from `values`, leaving out what is None."""
        tags: dict[str, str] = {}
        for key, value in values.items():
            if value is None:
                continue
            safe = self.safe_key(key, what="tag")
            text = str(value).lower() if isinstance(value, bool) else str(value)
            tags[safe] = self.cut_value(text, key=safe)
        return tags


def _plan_tests(run: RunRecord, *, notes: _Notes) -> list[_TestExport]:
    """The run's tests, each with the name it goes by in MLflow: the test
    function when no other test of the run shares it, else the whole nodeid."""
    stored_tests = json.loads(dump_run_json(run))["tests"]
    functions = {
        nodeid: notes.safe_key(nodeid.rsplit("::", 1)[-1], what="test name")
        for nodeid in run.tests
    }
    shared = Counter(functions.values())
    return [
        _TestExport(
            nodeid=nodeid,
            name=(
                functions[nodeid]
                if shared[functions[nodeid]] == 1
                else notes.safe_key(nodeid.replace("::", "/"), what="test name")
            ),
            test=test,
            stored_cases=stored_tests[nodeid].get("cases", {}),
        )
        for nodeid, test in run.tests.items()
    ]


def _build_run_tags(
    run: RunRecord, *, tests: list[_TestExport], source: RunSource, notes: _Notes
) -> dict[str, str]:
    failed = any(test.outcome in FAILING_OUTCOMES for test in run.tests.values())
    values: dict[str, object | None] = {
        RUN_ID_TAG: run.id,
        "evaltrack.outcome": "failed" if failed else "passed",
        "evaltrack.commit": run.commit,
        "evaltrack.worktree_dirty": run.worktree_dirty,
        "evaltrack.ref": source.ref,
        "evaltrack.pr": source.pr,
        **{f"evaltrack.label.{key}": value for key, value in run.labels.items()},
    }
    # A test with no attempts has no trace, so the run is where it shows.
    for export in tests:
        values[f"evaltrack.test.{export.name}.outcome"] = export.test.outcome
        if export.test.errors:
            values[f"evaltrack.test.{export.name}.errors"] = "\n".join(
                f"{error.name}: {error.message}" for error in export.test.errors
            )
    return notes.build_tags(values)


def _build_trace_tags(attempt: _Attempt, *, evaltrack_run_id: str) -> dict[str, str]:
    test = attempt.test.test
    values: dict[str, object | None] = {
        RUN_ID_TAG: evaltrack_run_id,
        "evaltrack.nodeid": attempt.test.nodeid,
        "evaltrack.test": attempt.test.name,
        "evaltrack.test_outcome": test.outcome,
        "evaltrack.case_id": attempt.case_id,
        # 0-based, as the record numbers a case's attempts.
        "evaltrack.attempt": attempt.index,
        "evaltrack.case_outcome": attempt.case.outcome,
        "evaltrack.exported": "true",
    }
    if test.marker is not None:
        values |= {
            "evaltrack.repeats": test.marker.repeats,
            "evaltrack.flake_reruns": test.marker.flake_reruns,
            "evaltrack.eval_version": test.marker.eval_version,
            "evaltrack.reliability_target": test.marker.reliability_target,
        }
    # MLflow takes any key on a trace, so only the length is kept to.
    return {
        key: str(value)[:_MAX_TAG_VALUE_LENGTH]
        for key, value in values.items()
        if value is not None
    }


def _walk_attempts(
    test: _TestExport, *, positions: Iterator[int]
) -> Iterator[_Attempt]:
    for case_id, case in test.test.cases.items():
        stored_case = test.stored_cases[case_id]
        for index, record in enumerate(case.attempts):
            yield _Attempt(
                test=test,
                case_id=case_id,
                case=case,
                index=index,
                position=next(positions),
                record=record,
                stored_inputs=stored_case.get("inputs"),
                stored_expected_output=stored_case.get("expected_output"),
                stored_output=stored_case["attempts"][index].get("output"),
            )


def _log_assessments(trace_id: str, attempt: _Attempt, *, mlflow_run_id: str) -> None:
    """Log one attempt's results on its trace. The run id in the metadata is
    what makes MLflow show them as that run's evaluation."""
    metadata = {AssessmentMetadataKey.SOURCE_RUN_ID: mlflow_run_id}

    def source(source_id: str) -> AssessmentSource:
        return AssessmentSource(
            source_type=AssessmentSourceType.CODE, source_id=source_id
        )

    for name, result in attempt.record.results.items():
        evaluator = source(result.evaluator.name)
        mlflow.log_feedback(
            trace_id=trace_id,
            name=name,
            value=result.value,
            rationale=None if result.reason is None else str(result.reason),
            source=evaluator,
            metadata=metadata,
        )
        if result.verdict is not None and result.is_score:
            mlflow.log_feedback(
                trace_id=trace_id,
                name=f"{name}.passed",
                value=result.verdict,
                rationale=f"{result.value} against a bar of {result.bar}",
                source=evaluator,
                metadata=metadata,
            )
    for error in attempt.record.errors:
        if error.evaluator is None:
            continue
        # An error rather than a value, so that MLflow's averages leave it out.
        mlflow.log_feedback(
            trace_id=trace_id,
            name=error.evaluator,
            error=AssessmentError(
                error_code="EVALUATOR_ERROR", error_message=str(error.message)
            ),
            source=source(error.evaluator),
            metadata=metadata,
        )
    # MLflow's table of a run's traces has a column for each feedback name and
    # none for a tag, so what tells one row from another is feedback too.
    own: dict[str, bool | str] = {
        "evaltrack.attempt_passed": attempt.record.outcome == "passed",
        "evaltrack.test": attempt.test.name,
        "evaltrack.case": attempt.case_id,
        # 1-based, as a reader counts.
        "evaltrack.attempt": str(attempt.index + 1),
    }
    for name, value in own.items():
        mlflow.log_feedback(
            trace_id=trace_id,
            name=name,
            value=value,
            source=source("evaltrack"),
            metadata=metadata,
        )
    if attempt.stored_expected_output is not None:
        mlflow.log_expectation(
            trace_id=trace_id,
            name="expected_output",
            value=attempt.stored_expected_output,
            source=source("evaltrack"),
            metadata=metadata,
        )


def _compute_metrics(tests: list[_TestExport]) -> dict[str, float]:
    """The run's counts and rates, and each test's rates and per-result means
    under the test's name. A rate with nothing to divide by is left out."""
    metrics: dict[str, float] = {}

    def add_rate(name: str, *, passed: int, of: int) -> None:
        if of:
            metrics[name] = passed / of

    totals: Counter[str] = Counter()
    for export in tests:
        cases = list(export.test.cases.values())
        attempts = [attempt for case in cases for attempt in case.attempts]
        counts = {
            "tests": 1,
            "tests_passed": int(export.test.outcome == "passed"),
            "cases": len(cases),
            "cases_passed": sum(case.outcome == "passed" for case in cases),
            "attempts": len(attempts),
            "attempts_passed": sum(a.outcome == "passed" for a in attempts),
        }
        totals.update(counts)
        metrics[f"{export.name}/passed"] = float(counts["tests_passed"])
        add_rate(
            f"{export.name}/case_pass_rate",
            passed=counts["cases_passed"],
            of=counts["cases"],
        )
        add_rate(
            f"{export.name}/attempt_pass_rate",
            passed=counts["attempts_passed"],
            of=counts["attempts"],
        )
        values: dict[str, list[float]] = {}
        for attempt in attempts:
            for name, result in attempt.results.items():
                values.setdefault(name, []).append(float(result.value))
        for name, of_result in values.items():
            metrics[f"{export.name}/{name}/mean"] = sum(of_result) / len(of_result)
    for what in ("tests", "cases", "attempts"):
        metrics[what] = totals[what]
        metrics[f"{what}_passed"] = totals[f"{what}_passed"]
        add_rate(
            f"{what[:-1]}_pass_rate", passed=totals[f"{what}_passed"], of=totals[what]
        )
    return metrics


def _is_finished(run: Run) -> bool:
    return run.info.status == RunStatus.to_string(RunStatus.FINISHED)


def _batched(ids: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(ids), _TRACE_BATCH):
        yield ids[start : start + _TRACE_BATCH]


def _read_all_pages(
    search: Callable[[str | None], Any], *, read: Callable[[Any], _Page]
) -> list[_Page]:
    """Every result of a paged MLflow search. `search` takes the page token."""
    found: list[_Page] = []
    token: str | None = None
    while True:
        page = search(token)
        found.extend(read(item) for item in page)
        token = page.token
        if not token:
            return found


def _build_run_url(tracking_uri: str, run: Run) -> str | None:
    """The run's page on a tracking server, without the URI's credentials. None
    for a URI that is not a server's, such as a database."""
    try:
        parts = urlsplit(tracking_uri)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or host is None:
        return None
    base = f"{parts.scheme}://{host}{'' if port is None else f':{port}'}"
    base += parts.path.rstrip("/")
    return f"{base}/#/experiments/{run.info.experiment_id}/runs/{run.info.run_id}"
