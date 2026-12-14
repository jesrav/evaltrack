"""The MLflow exporter, against a real MLflow over a sqlite file.

Every test exports a run and reads back what MLflow holds, through MLflow's
own client.
"""

import os
from datetime import UTC, datetime
from pathlib import Path

import mlflow
import pytest
from mlflow import MlflowClient

from evaltrack.core.eval_round import AttemptErrorRecord
from evaltrack.core.run_context import RunContext
from evaltrack.core.run_record import (
    MarkerSettings,
    RunRecord,
    dump_run_json,
    parse_run_json,
)
from evaltrack.exporters import ExportError, RunSource
from evaltrack.exporters.mlflow import MlflowExporter

from ..factories import make_attempt, make_repeat_round, make_round, record_run
from ..mlflow_support import (
    ExportedRun,
    read_expectations,
    read_export,
    read_feedback,
    read_runs,
)

NODEID = "tests/test_eval.py::test_answers"


@pytest.fixture
def experiment(request: pytest.FixtureRequest) -> str:
    """An experiment name of the test's own, since the database is shared."""
    return f"evals/{request.node.name}"


@pytest.fixture
def exporter(mlflow_tracking_uri: str, experiment: str) -> MlflowExporter:
    return MlflowExporter(mlflow_tracking_uri, experiment=experiment)


@pytest.fixture
def exported(mlflow_tracking_uri: str, experiment: str) -> "ReadBack":
    return ReadBack(mlflow_tracking_uri, experiment)


class ReadBack:
    """Reads the test's experiment once the test has exported into it."""

    def __init__(self, tracking_uri: str, experiment: str) -> None:
        self._tracking_uri = tracking_uri
        self._experiment = experiment

    def __call__(self) -> ExportedRun:
        return read_export(self._tracking_uri, self._experiment)


def _one_test_run(**attempt: object) -> RunRecord:
    """A run of one test with one case, whose one attempt is built from
    `attempt`."""
    return record_run({NODEID: [make_round(attempts=[make_attempt("c", **attempt)])]})  # pyright: ignore[reportArgumentType]


# the run


def test_the_run_becomes_a_finished_parent_run_that_carries_its_metadata(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run(
        {NODEID: [make_round()]},
        context=RunContext(
            commit="a1b2c3d", worktree_dirty=True, labels={"branch": "main"}
        ),
    )

    result = exporter.export(run, source=RunSource(ref="pr/12", pr=12))

    parent = exported().parent
    assert result.created
    assert result.platform_run_id == parent.info.run_id
    assert parent.info.run_name == run.id
    assert parent.info.status == "FINISHED"
    assert parent.info.start_time == int(run.created_at.timestamp() * 1000)
    evaltrack_tags = {
        key: value
        for key, value in parent.data.tags.items()
        if key.startswith("evaltrack.")
    }
    assert evaltrack_tags == {
        "evaltrack.run_id": run.id,
        "evaltrack.commit": "a1b2c3d",
        "evaltrack.worktree_dirty": "true",
        "evaltrack.label.branch": "main",
        "evaltrack.ref": "pr/12",
        "evaltrack.pr": "12",
    }


def test_what_the_run_does_not_know_is_not_tagged(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run({NODEID: [make_round()]})

    exporter.export(run, source=RunSource())

    tags = exported().parent.data.tags
    assert {key for key in tags if key.startswith("evaltrack.")} == {"evaltrack.run_id"}


def test_the_run_file_is_stored_as_the_repository_stores_it(
    exporter: MlflowExporter, exported: ReadBack, tmp_path: Path
) -> None:
    run = record_run({NODEID: [make_round()]})

    exporter.export(run, source=RunSource())

    stored = exported().read_artifact("evaltrack/run.json", into=tmp_path)
    assert stored == dump_run_json(run)
    assert parse_run_json(stored) == run


def test_the_report_is_stored_beside_the_run_file_when_given(
    exporter: MlflowExporter, exported: ReadBack, tmp_path: Path
) -> None:
    run = record_run({NODEID: [make_round()]})

    exporter.export(run, source=RunSource(report_html="<html>the report</html>"))

    export = exported()
    assert export.read_artifact_names() == [
        "evaltrack/report.html",
        "evaltrack/run.json",
    ]
    report = export.read_artifact("evaltrack/report.html", into=tmp_path)
    assert report.decode() == "<html>the report</html>"


def test_no_report_is_stored_when_none_is_given(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    exporter.export(record_run({NODEID: [make_round()]}), source=RunSource())

    assert exported().read_artifact_names() == ["evaltrack/run.json"]


def test_a_value_over_the_tag_limit_is_cut_and_reported(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run(
        {NODEID: [make_round()]}, context=RunContext(labels={"notes": "x" * 9000})
    )

    result = exporter.export(run, source=RunSource())

    assert exported().parent.data.tags["evaltrack.label.notes"] == "x" * 8000
    assert len(result.warnings) == 1
    assert "evaltrack.label.notes" in result.warnings[0]


# the tests


def test_each_test_becomes_a_child_run_named_after_its_function(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    marker = MarkerSettings(
        score_bars={"quality": 0.7},
        repeats=2,
        flake_reruns=1,
        reliability_target=0.9,
        eval_version="v3",
    )
    run = record_run(
        {NODEID: [make_repeat_round([True, True], scores={"quality": 0.8})]},
        settings={NODEID: marker},
        outcomes={NODEID: "passed", "tests/test_other.py::test_skipped": "skipped"},
    )

    exporter.export(run, source=RunSource())

    children = exported().children
    assert set(children) == {"test_answers", "test_skipped"}, (
        "a test that recorded no case still has a run"
    )
    tags = children["test_answers"].data.tags
    assert children["test_answers"].info.status == "FINISHED"
    assert {k: v for k, v in tags.items() if k.startswith("evaltrack.")} == {
        "evaltrack.nodeid": NODEID,
        "evaltrack.outcome": "passed",
        "evaltrack.test_file": "tests/test_eval.py",
        "evaltrack.repeats": "2",
        "evaltrack.flake_reruns": "1",
        "evaltrack.reliability_target": "0.9",
        "evaltrack.eval_version": "v3",
        "evaltrack.score_bar.quality": "0.7",
    }
    skipped = children["test_skipped"].data.tags
    assert {k: v for k, v in skipped.items() if k.startswith("evaltrack.")} == {
        "evaltrack.nodeid": "tests/test_other.py::test_skipped",
        "evaltrack.outcome": "skipped",
        "evaltrack.test_file": "tests/test_other.py",
    }


def test_a_test_run_carries_its_counts_rates_and_result_means(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    attempts = [
        make_attempt("a", scores={"quality": 1.0}, assertions={"ok": True}),
        make_attempt("b", scores={"quality": 0.5}, assertions={"ok": False}),
        make_attempt("c", assertions={"ok": True}),
        make_attempt("d", assertions={"ok": True}),
    ]
    run = record_run({NODEID: [make_round(attempts=attempts)]})

    exporter.export(run, source=RunSource())

    assert exported().children["test_answers"].data.metrics == {
        "cases": 4,
        "cases_passed": 3,
        "case_pass_rate": 0.75,
        "attempts": 4,
        "attempts_passed": 3,
        "attempt_pass_rate": 0.75,
        "quality/mean": 0.75,
        "ok/mean": 0.75,
    }


def test_a_result_name_mlflow_refuses_as_a_metric_is_rewritten_and_reported(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = _one_test_run(scores={"is it right?": 1.0})

    result = exporter.export(run, source=RunSource())

    export = exported()
    assert export.children["test_answers"].data.metrics["is it right_/mean"] == 1.0
    assert any("is it right?/mean" in warning for warning in result.warnings)
    (trace,) = export.read_traces("test_answers")
    assert "is it right?" in read_feedback(trace), "feedback keeps the name as it is"


def test_a_test_with_no_cases_has_counts_and_no_rates(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run({}, outcomes={NODEID: "skipped"})

    result = exporter.export(run, source=RunSource())

    assert result.attempts == 0
    assert exported().children["test_answers"].data.metrics == {
        "cases": 0,
        "cases_passed": 0,
        "attempts": 0,
        "attempts_passed": 0,
    }


# the attempts


def test_each_attempt_becomes_a_trace_linked_to_its_test_run(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run(
        {
            NODEID: [
                make_round(
                    attempts=[
                        make_attempt(
                            "capital",
                            inputs={"question": "Capital of France?", "hints": [1, 2]},
                            output={"answer": "Paris", "sources": None},
                            assertions={"ok": True},
                            task_duration=1.5,
                        )
                    ]
                )
            ],
            "tests/test_eval.py::test_other": [make_round()],
        }
    )

    result = exporter.export(run, source=RunSource())

    export = exported()
    assert result.attempts == 2
    assert len(export.read_traces("test_other")) == 1
    (trace,) = export.read_traces("test_answers")
    root = trace.data.spans[0]
    assert root.name == "capital"
    assert root.inputs == {"question": "Capital of France?", "hints": [1, 2]}
    assert root.outputs == {"answer": "Paris", "sources": None}
    assert trace.info.state == "OK"
    assert trace.info.request_time == int(run.created_at.timestamp() * 1000)
    assert trace.info.execution_duration == 1500
    assert {k: v for k, v in trace.info.tags.items() if k.startswith("evaltrack.")} == {
        "evaltrack.run_id": run.id,
        "evaltrack.case_id": "capital",
        "evaltrack.attempt": "0",
        "evaltrack.case_outcome": "passed",
        "evaltrack.exported": "true",
    }


def test_a_value_with_no_json_form_is_exported_as_the_run_file_stores_it(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = _one_test_run(
        inputs={"ratio": float("nan"), "raw": b"\x00\x01"},
        output=datetime(2026, 1, 2, tzinfo=UTC),
        assertions={"ok": True},
    )

    exporter.export(run, source=RunSource())

    (trace,) = exported().read_traces("test_answers")
    stored = parse_run_json(dump_run_json(run)).tests[NODEID].cases["c"]
    assert trace.data.spans[0].inputs == stored.inputs
    assert trace.data.spans[0].outputs == stored.attempts[0].output


def test_every_attempt_of_a_rerun_case_is_exported(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """A case that failed and then passed on a flake rerun keeps both attempts,
    so the failure stays visible on the platform."""
    first = make_round(
        attempts=[make_attempt("c", assertions={"ok": False}, output="first")]
    )
    rerun = make_round(
        attempts=[make_attempt("c", assertions={"ok": True}, output="second")]
    )
    run = record_run(
        {NODEID: [first, rerun]}, settings={NODEID: MarkerSettings(flake_reruns=1)}
    )

    exporter.export(run, source=RunSource())

    export = exported()
    traces = export.read_traces("test_answers")
    assert [trace.info.tags["evaltrack.attempt"] for trace in traces] == ["0", "1"]
    assert [trace.data.spans[0].outputs for trace in traces] == ["first", "second"]
    assert [
        read_feedback(trace)["evaltrack.attempt_passed"].value for trace in traces
    ] == [False, True]
    assert {trace.info.tags["evaltrack.case_outcome"] for trace in traces} == {"passed"}
    metrics = export.children["test_answers"].data.metrics
    assert (metrics["attempts"], metrics["attempts_passed"]) == (2, 1)
    assert (metrics["cases"], metrics["cases_passed"]) == (1, 1)


def test_the_attempts_of_a_test_are_timed_in_the_order_of_the_record(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """MLflow lists traces by time, so the times are what keeps a case's
    attempts together and in order there."""
    first = make_round(
        attempts=[
            make_attempt("a", assertions={"ok": False}),
            make_attempt("b", assertions={"ok": False}),
        ]
    )
    rerun = make_round(
        attempts=[
            make_attempt("a", assertions={"ok": True}),
            make_attempt("b", assertions={"ok": True}),
        ]
    )
    run = record_run(
        {NODEID: [first, rerun]}, settings={NODEID: MarkerSettings(flake_reruns=1)}
    )

    exporter.export(run, source=RunSource())

    by_time = sorted(
        exported().read_traces("test_answers"),
        key=lambda trace: trace.info.timestamp_ms,
    )
    assert [
        (trace.info.tags["evaltrack.case_id"], trace.info.tags["evaltrack.attempt"])
        for trace in by_time
    ] == [("a", "0"), ("a", "1"), ("b", "0"), ("b", "1")]
    assert len({trace.info.timestamp_ms for trace in by_time}) == 4


def test_every_repeat_of_a_case_is_exported(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run(
        {NODEID: [make_repeat_round([True, False, True])]},
        settings={NODEID: MarkerSettings(repeats=3)},
    )

    exporter.export(run, source=RunSource())

    traces = exported().read_traces("test_answers")
    assert [trace.data.spans[0].outputs for trace in traces] == [
        "output 1",
        "output 2",
        "output 3",
    ]
    assert {trace.info.tags["evaltrack.case_outcome"] for trace in traces} == {"failed"}


def test_more_attempts_than_one_link_call_takes_are_all_linked(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """MLflow links at most 100 traces to a run in one call."""
    attempts = [make_attempt(f"case-{index:03}") for index in range(101)]
    run = record_run({NODEID: [make_round(attempts=attempts)]})

    exporter.export(run, source=RunSource())

    assert len(exported().read_traces("test_answers")) == 101


# the results


def test_each_result_becomes_feedback_from_its_evaluator(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = _one_test_run(
        scores={"quality": 0.85},
        assertions={"polite": False},
        reasons={"quality": "mostly right", "polite": None},
    )

    exporter.export(run, source=RunSource())

    export = exported()
    (trace,) = export.read_traces("test_answers")
    feedback = read_feedback(trace)
    assert set(feedback) == {"quality", "polite", "evaltrack.attempt_passed"}, (
        "a score with no bar has no verdict to export"
    )
    assert (feedback["quality"].value, feedback["quality"].rationale) == (
        0.85,
        "mostly right",
    )
    assert (feedback["polite"].value, feedback["polite"].rationale) == (False, None)
    assert feedback["quality"].source.source_type == "CODE"
    assert feedback["quality"].source.source_id == "test_evaluator"
    assert feedback["evaltrack.attempt_passed"].value is False
    assert feedback["evaltrack.attempt_passed"].source.source_id == "evaltrack"
    child_id = export.children["test_answers"].info.run_id
    source_runs = {
        (f.metadata or {}).get("mlflow.assessment.sourceRunId")
        for f in feedback.values()
    }
    assert source_runs == {child_id}, (
        "the feedback belongs to the test's run, which is how MLflow shows it there"
    )


@pytest.mark.parametrize(
    ("score", "passed"), [(0.8, True), (0.4, False)], ids=["over", "under"]
)
def test_a_score_with_a_bar_also_exports_its_verdict(
    exporter: MlflowExporter, exported: ReadBack, score: float, passed: bool
) -> None:
    run = _one_test_run(scores={"quality": score}, thresholds={"quality": 0.5})

    exporter.export(run, source=RunSource())

    (trace,) = exported().read_traces("test_answers")
    feedback = read_feedback(trace)
    assert feedback["quality"].value == score
    assert feedback["quality.passed"].value is passed
    assert "0.5" in (feedback["quality.passed"].rationale or ""), (
        "the rationale names the bar"
    )


def test_an_evaluator_that_raised_becomes_feedback_with_an_error_and_no_value(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """A value would enter MLflow's averages. An error does not."""
    run = _one_test_run(
        assertions={"ok": True},
        errors=[
            AttemptErrorRecord(message="TimeoutError: judge down", evaluator="Judge")
        ],
    )

    exporter.export(run, source=RunSource())

    (trace,) = exported().read_traces("test_answers")
    feedback = read_feedback(trace)
    assert feedback["Judge"].value is None
    error = feedback["Judge"].error
    assert error is not None and error.error_message == "TimeoutError: judge down"
    assert feedback["Judge"].source.source_id == "Judge"
    assert feedback["evaltrack.attempt_passed"].value is False
    assert trace.info.state == "OK", "the task itself did not fail"


def test_a_task_that_raised_marks_its_trace_as_an_error(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = _one_test_run(
        output=None,
        task_duration=None,
        errors=[AttemptErrorRecord(message="RuntimeError: boom")],
    )

    exporter.export(run, source=RunSource())

    (trace,) = exported().read_traces("test_answers")
    assert trace.info.state == "ERROR"
    assert trace.data.spans[0].status.description == "RuntimeError: boom"
    assert trace.info.tags["evaltrack.case_outcome"] == "errored"
    assert set(read_feedback(trace)) == {"evaltrack.attempt_passed"}


def test_an_expected_output_becomes_an_expectation_on_each_attempt(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    expected = {"answer": "Paris", "aliases": ["paris"]}
    attempts = [
        make_attempt("with", expected_output=expected),
        make_attempt("with", expected_output=expected),
        make_attempt("without"),
    ]
    run = record_run(
        {NODEID: [make_round(attempts=attempts)]},
        settings={NODEID: MarkerSettings(repeats=2)},
    )

    exporter.export(run, source=RunSource())

    traces = exported().read_traces("test_answers")
    assert [read_expectations(trace) for trace in traces] == [
        {"expected_output": expected},
        {"expected_output": expected},
        {},
    ]


# exporting again


def test_a_second_export_of_a_run_writes_nothing(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run({NODEID: [make_round()]})
    first = exporter.export(run, source=RunSource())

    second = exporter.export(run, source=RunSource())

    export = exported()
    assert not second.created
    assert second.attempts == 0
    assert second.platform_run_id == first.platform_run_id
    assert len(export.children) == 1
    assert len(export.read_traces("test_answers")) == 1


def test_two_runs_share_an_experiment(
    exporter: MlflowExporter, mlflow_tracking_uri: str, experiment: str
) -> None:
    first = exporter.export(record_run({NODEID: [make_round()]}), source=RunSource())
    second = exporter.export(record_run({NODEID: [make_round()]}), source=RunSource())

    assert first.created and second.created
    assert len(read_runs(mlflow_tracking_uri, experiment)) == 4


def test_an_unfinished_earlier_export_is_replaced(
    exporter: MlflowExporter,
    exported: ReadBack,
    mlflow_tracking_uri: str,
    experiment: str,
) -> None:
    """An export that died half-way leaves a parent run that never finished.
    The next export must not take it for the run, and must not leave its parts
    beside the new copy."""
    run = record_run({NODEID: [make_round()]})
    client = MlflowClient(tracking_uri=mlflow_tracking_uri)
    experiment_id = client.create_experiment(experiment)
    left_parent = client.create_run(experiment_id, tags={"evaltrack.run_id": run.id})
    left_child = client.create_run(
        experiment_id, tags={"mlflow.parentRunId": left_parent.info.run_id}
    )
    # Through an earlier export of its own, so that the trace is one the
    # exporter wrote. Only the tag ties it to the unfinished run.
    other = record_run({NODEID: [make_round()]})
    exporter.export(other, source=RunSource())
    (left_trace,) = client.search_traces(
        locations=[experiment_id],
        filter_string=f"tags.`evaltrack.run_id` = '{other.id}'",
    )
    client.set_trace_tag(left_trace.info.trace_id, "evaltrack.run_id", run.id)

    result = exporter.export(run, source=RunSource())

    assert result.created
    runs = {found.info.run_id for found in read_runs(mlflow_tracking_uri, experiment)}
    assert not runs & {left_parent.info.run_id, left_child.info.run_id}
    assert result.platform_run_id in runs
    of_run = client.search_traces(
        locations=[experiment_id],
        filter_string=f"tags.`evaltrack.run_id` = '{run.id}'",
    )
    assert left_trace.info.trace_id not in {trace.info.trace_id for trace in of_run}
    assert len(of_run) == 1
    finished = client.get_run(result.platform_run_id)
    assert finished.info.status == "FINISHED"


# the process around an export


def test_an_export_leaves_the_process_wide_mlflow_settings_as_they_were(
    exporter: MlflowExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Writing a trace needs MLflow's global tracking URI. A caller that uses
    MLflow for its own work must find it where it left it."""
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://elsewhere.invalid")
    monkeypatch.delenv("MLFLOW_ENABLE_ASYNC_TRACE_LOGGING", raising=False)

    exporter.export(record_run({NODEID: [make_round()]}), source=RunSource())

    assert os.environ["MLFLOW_TRACKING_URI"] == "http://elsewhere.invalid"
    assert "MLFLOW_ENABLE_ASYNC_TRACE_LOGGING" not in os.environ
    assert mlflow.get_tracking_uri() == "http://elsewhere.invalid"


def test_a_tracking_uri_mlflow_cannot_open_is_an_export_error_without_the_uri() -> None:
    """A URI can hold a credential, so the error must not repeat it."""
    with pytest.raises(ExportError) as excinfo:
        MlflowExporter("nosuchstore://user:hunter2@host/db", experiment="e")

    assert "tracking URI" in str(excinfo.value)
    assert "hunter2" not in str(excinfo.value)
