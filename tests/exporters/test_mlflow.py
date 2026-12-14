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

from evaltrack.core.eval_round import AttemptErrorRecord, RoundErrorRecord
from evaltrack.core.run_context import RunContext
from evaltrack.core.run_record import (
    MarkerSettings,
    RunRecord,
    TestOutcome,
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
    read_trace_tags,
)

NODEID = "tests/test_eval.py::test_answers"
OTHER = "tests/test_eval.py::test_other"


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


def test_the_run_becomes_one_finished_mlflow_run_that_carries_its_metadata(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run(
        {NODEID: [make_round()], OTHER: [make_round()]},
        outcomes={NODEID: "passed", OTHER: "passed"},
        context=RunContext(
            commit="a1b2c3d", worktree_dirty=True, labels={"branch": "main"}
        ),
    )

    result = exporter.export(run, source=RunSource(ref="pr/12", pr=12))

    export = exported()
    assert result.created
    assert result.platform_run_id == export.run.info.run_id
    assert export.run.info.run_name == run.id
    assert export.run.info.status == "FINISHED"
    assert export.run.info.start_time == int(run.created_at.timestamp() * 1000)
    assert export.evaltrack_tags == {
        "evaltrack.run_id": run.id,
        "evaltrack.outcome": "passed",
        "evaltrack.commit": "a1b2c3d",
        "evaltrack.worktree_dirty": "true",
        "evaltrack.label.branch": "main",
        "evaltrack.ref": "pr/12",
        "evaltrack.pr": "12",
        "evaltrack.test.test_answers.outcome": "passed",
        "evaltrack.test.test_other.outcome": "passed",
    }


def test_what_the_run_does_not_know_is_not_tagged(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run({NODEID: [make_round()]})

    exporter.export(run, source=RunSource())

    assert set(exported().evaltrack_tags) == {"evaltrack.run_id", "evaltrack.outcome"}


@pytest.mark.parametrize("outcome", ["failed", "errored"])
def test_one_failing_test_makes_the_run_failed(
    exporter: MlflowExporter, exported: ReadBack, outcome: TestOutcome
) -> None:
    run = record_run(
        {NODEID: [make_round()], OTHER: [make_round()]},
        outcomes={NODEID: "passed", OTHER: outcome},
    )

    exporter.export(run, source=RunSource())

    tags = exported().evaltrack_tags
    assert tags["evaltrack.outcome"] == "failed"
    assert tags["evaltrack.test.test_other.outcome"] == outcome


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

    assert exported().evaltrack_tags["evaltrack.label.notes"] == "x" * 8000
    assert len(result.warnings) == 1
    assert "evaltrack.label.notes" in result.warnings[0]


# the tests


def test_a_test_with_no_cases_shows_on_the_run_by_its_outcome(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """It has no attempt, so no trace. The run's tags and metrics are the only
    place left for it."""
    run = record_run({}, outcomes={NODEID: "skipped"})

    result = exporter.export(run, source=RunSource())

    export = exported()
    assert result.attempts == 0
    assert export.read_traces() == []
    assert export.evaltrack_tags["evaltrack.test.test_answers.outcome"] == "skipped"
    assert export.run.data.metrics == {
        "tests": 1,
        "tests_passed": 0,
        "test_pass_rate": 0.0,
        "cases": 0,
        "cases_passed": 0,
        "attempts": 0,
        "attempts_passed": 0,
        "test_answers/passed": 0.0,
    }


def test_what_failed_outside_any_case_is_a_tag_on_the_run(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """A round error belongs to no attempt, so no trace can carry it."""
    errors = [
        RoundErrorRecord(name="report", message="ValueError: no cases"),
        RoundErrorRecord(name="teardown", message="OSError: disk full"),
    ]
    run = record_run(
        {NODEID: [make_round(errors=errors)], OTHER: [make_round()]},
        outcomes={NODEID: "errored", OTHER: "passed"},
    )

    exporter.export(run, source=RunSource())

    tags = exported().evaltrack_tags
    assert tags["evaltrack.test.test_answers.errors"] == (
        "report: ValueError: no cases\nteardown: OSError: disk full"
    )
    assert "evaltrack.test.test_other.errors" not in tags


def test_round_errors_over_the_tag_limit_are_cut_and_reported(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    errors = [RoundErrorRecord(name="report", message="x" * 9000)]
    run = record_run({NODEID: [make_round(errors=errors)]})

    result = exporter.export(run, source=RunSource())

    assert len(exported().evaltrack_tags["evaltrack.test.test_answers.errors"]) == 8000
    assert any("test_answers.errors" in warning for warning in result.warnings)


def test_the_run_carries_its_counts_and_rates_and_each_tests_rates_and_means(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    attempts = [
        make_attempt("a", scores={"quality": 1.0}, assertions={"ok": True}),
        make_attempt("b", scores={"quality": 0.5}, assertions={"ok": False}),
        make_attempt("c", assertions={"ok": True}),
        make_attempt("d", assertions={"ok": True}),
    ]
    run = record_run(
        {
            NODEID: [make_round(attempts=attempts)],
            OTHER: [make_round(attempts=[make_attempt("e", assertions={"ok": True})])],
        },
        outcomes={NODEID: "failed", OTHER: "passed"},
    )

    exporter.export(run, source=RunSource())

    assert exported().run.data.metrics == {
        "tests": 2,
        "tests_passed": 1,
        "test_pass_rate": 0.5,
        "cases": 5,
        "cases_passed": 4,
        "case_pass_rate": 0.8,
        "attempts": 5,
        "attempts_passed": 4,
        "attempt_pass_rate": 0.8,
        "test_answers/passed": 0.0,
        "test_answers/case_pass_rate": 0.75,
        "test_answers/attempt_pass_rate": 0.75,
        "test_answers/quality/mean": 0.75,
        "test_answers/ok/mean": 0.75,
        "test_other/passed": 1.0,
        "test_other/case_pass_rate": 1.0,
        "test_other/attempt_pass_rate": 1.0,
        "test_other/ok/mean": 1.0,
    }


def test_tests_that_share_a_function_name_go_by_their_nodeids(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """The function name alone would merge the two tests' tags and metrics."""
    one, two = "tests/test_a.py::test_answers", "tests/test_b.py::test_answers"
    run = record_run(
        {one: [make_round()], two: [make_round()], OTHER: [make_round()]},
        outcomes={one: "passed", two: "failed", OTHER: "passed"},
    )

    exporter.export(run, source=RunSource())

    export = exported()
    tags = export.evaltrack_tags
    assert tags["evaltrack.test.tests/test_a.py/test_answers.outcome"] == "passed"
    assert tags["evaltrack.test.tests/test_b.py/test_answers.outcome"] == "failed"
    assert tags["evaltrack.test.test_other.outcome"] == "passed", (
        "a test whose function name is its own keeps the short name"
    )
    metrics = export.run.data.metrics
    assert metrics["tests/test_a.py/test_answers/passed"] == 1.0
    assert metrics["tests/test_b.py/test_answers/passed"] == 0.0
    assert [read_trace_tags(t)["evaltrack.test"] for t in export.read_traces()] == [
        "tests/test_a.py/test_answers",
        "tests/test_b.py/test_answers",
        "test_other",
    ]


def test_a_name_mlflow_refuses_in_a_key_is_rewritten_and_reported(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    nodeid = "tests/test_eval.py::test_answers[fr-FR]"
    run = record_run(
        {nodeid: [make_round(attempts=[make_attempt(scores={"is it right?": 1.0})])]},
        outcomes={nodeid: "passed"},
    )

    result = exporter.export(run, source=RunSource())

    export = exported()
    assert export.run.data.metrics["test_answers_fr-FR_/is it right_/mean"] == 1.0
    assert export.evaltrack_tags["evaltrack.test.test_answers_fr-FR_.outcome"] == (
        "passed"
    )
    assert any("test_answers[fr-FR]" in warning for warning in result.warnings)
    assert any("is it right?" in warning for warning in result.warnings)
    (trace,) = export.read_traces()
    assert "is it right?" in read_feedback(trace), "feedback keeps the name as it is"
    assert read_trace_tags(trace)["evaltrack.nodeid"] == nodeid


# the attempts


def test_each_attempt_of_every_test_becomes_a_trace_linked_to_the_run(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    marker = MarkerSettings(
        score_bars={"quality": 0.7},
        repeats=1,
        flake_reruns=2,
        reliability_target=0.9,
        eval_version="v3",
    )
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
            OTHER: [make_round()],
        },
        settings={NODEID: marker},
        outcomes={NODEID: "passed"},
    )

    result = exporter.export(run, source=RunSource())

    assert result.attempts == 2
    trace, other = exported().read_traces()
    root = trace.data.spans[0]
    assert root.name == "capital"
    assert root.inputs == {"question": "Capital of France?", "hints": [1, 2]}
    assert root.outputs == {"answer": "Paris", "sources": None}
    assert trace.info.state == "OK"
    assert trace.info.request_time == int(run.created_at.timestamp() * 1000)
    assert trace.info.execution_duration == 1500
    assert read_trace_tags(trace) == {
        "evaltrack.run_id": run.id,
        "evaltrack.nodeid": NODEID,
        "evaltrack.test": "test_answers",
        "evaltrack.test_outcome": "passed",
        "evaltrack.case_id": "capital",
        "evaltrack.attempt": "0",
        "evaltrack.case_outcome": "passed",
        "evaltrack.exported": "true",
        "evaltrack.repeats": "1",
        "evaltrack.flake_reruns": "2",
        "evaltrack.reliability_target": "0.9",
        "evaltrack.eval_version": "v3",
    }
    assert read_trace_tags(other)["evaltrack.test"] == "test_other"


def test_a_value_with_no_json_form_is_exported_as_the_run_file_stores_it(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = _one_test_run(
        inputs={"ratio": float("nan"), "raw": b"\x00\x01"},
        output=datetime(2026, 1, 2, tzinfo=UTC),
        assertions={"ok": True},
    )

    exporter.export(run, source=RunSource())

    (trace,) = exported().read_traces()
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
    traces = export.read_traces()
    assert [trace.info.tags["evaltrack.attempt"] for trace in traces] == ["0", "1"]
    assert [trace.data.spans[0].outputs for trace in traces] == ["first", "second"]
    assert [
        read_feedback(trace)["evaltrack.attempt_passed"].value for trace in traces
    ] == [False, True]
    assert {trace.info.tags["evaltrack.case_outcome"] for trace in traces} == {"passed"}
    metrics = export.run.data.metrics
    assert (metrics["attempts"], metrics["attempts_passed"]) == (2, 1)
    assert (metrics["cases"], metrics["cases_passed"]) == (1, 1)


def test_the_attempts_of_a_run_are_timed_in_the_order_of_the_record(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """MLflow lists traces by time, so the times are what keeps the tests in
    order there, and a case's attempts together."""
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
        {NODEID: [first, rerun], OTHER: [make_round(attempts=[make_attempt("a")])]},
        settings={NODEID: MarkerSettings(flake_reruns=1)},
    )

    exporter.export(run, source=RunSource())

    by_time = exported().read_traces()
    assert [
        (
            trace.info.tags["evaltrack.test"],
            trace.info.tags["evaltrack.case_id"],
            trace.info.tags["evaltrack.attempt"],
        )
        for trace in by_time
    ] == [
        ("test_answers", "a", "0"),
        ("test_answers", "a", "1"),
        ("test_answers", "b", "0"),
        ("test_answers", "b", "1"),
        ("test_other", "a", "0"),
    ]
    assert len({trace.info.timestamp_ms for trace in by_time}) == 5


def test_every_repeat_of_a_case_is_exported(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    run = record_run(
        {NODEID: [make_repeat_round([True, False, True])]},
        settings={NODEID: MarkerSettings(repeats=3)},
    )

    exporter.export(run, source=RunSource())

    traces = exported().read_traces()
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

    assert len(exported().read_traces()) == 101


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
    (trace,) = export.read_traces()
    feedback = read_feedback(trace)
    assert set(feedback) == {
        "quality",
        "polite",
        "evaltrack.attempt_passed",
        "evaltrack.test",
        "evaltrack.case",
        "evaltrack.attempt",
    }, "a score with no bar has no verdict to export"
    assert (feedback["quality"].value, feedback["quality"].rationale) == (
        0.85,
        "mostly right",
    )
    assert (feedback["polite"].value, feedback["polite"].rationale) == (False, None)
    assert feedback["quality"].source.source_type == "CODE"
    assert feedback["quality"].source.source_id == "test_evaluator"
    assert feedback["evaltrack.attempt_passed"].value is False
    assert feedback["evaltrack.attempt_passed"].source.source_id == "evaltrack"
    source_runs = {
        (f.metadata or {}).get("mlflow.assessment.sourceRunId")
        for f in feedback.values()
    }
    assert source_runs == {export.run.info.run_id}, (
        "the feedback belongs to the run, which is how MLflow shows it there"
    )


def test_each_attempt_says_which_test_case_and_attempt_it_is_as_feedback(
    exporter: MlflowExporter, exported: ReadBack
) -> None:
    """MLflow's table of a run's traces has columns for feedback and none for
    tags, so these are what tell its rows apart. The attempt counts from 1
    there, and from 0 in the tag, as the record does."""
    run = record_run(
        {NODEID: [make_repeat_round([True, True], case_id="capital")]},
        settings={NODEID: MarkerSettings(repeats=2)},
    )

    exporter.export(run, source=RunSource())

    rows = [read_feedback(trace) for trace in exported().read_traces()]
    assert [
        (
            row["evaltrack.test"].value,
            row["evaltrack.case"].value,
            row["evaltrack.attempt"].value,
        )
        for row in rows
    ] == [("test_answers", "capital", "1"), ("test_answers", "capital", "2")]
    assert {row["evaltrack.attempt"].source.source_id for row in rows} == {"evaltrack"}


@pytest.mark.parametrize(
    ("score", "passed"), [(0.8, True), (0.4, False)], ids=["over", "under"]
)
def test_a_score_with_a_bar_also_exports_its_verdict(
    exporter: MlflowExporter, exported: ReadBack, score: float, passed: bool
) -> None:
    run = _one_test_run(scores={"quality": score}, thresholds={"quality": 0.5})

    exporter.export(run, source=RunSource())

    (trace,) = exported().read_traces()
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

    (trace,) = exported().read_traces()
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

    (trace,) = exported().read_traces()
    assert trace.info.state == "ERROR"
    assert trace.data.spans[0].status.description == "RuntimeError: boom"
    assert trace.info.tags["evaltrack.case_outcome"] == "errored"
    assert not [name for name in read_feedback(trace) if "." not in name], (
        "no evaluator ran, so the only feedback is evaltrack's own"
    )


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

    traces = exported().read_traces()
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

    assert not second.created
    assert second.attempts == 0
    assert second.platform_run_id == first.platform_run_id
    assert len(exported().read_traces()) == 1


def test_two_runs_share_an_experiment(
    exporter: MlflowExporter, mlflow_tracking_uri: str, experiment: str
) -> None:
    first = exporter.export(record_run({NODEID: [make_round()]}), source=RunSource())
    second = exporter.export(record_run({NODEID: [make_round()]}), source=RunSource())

    assert first.created and second.created
    assert {
        found.info.run_id for found in read_runs(mlflow_tracking_uri, experiment)
    } == {
        first.platform_run_id,
        second.platform_run_id,
    }


def test_an_unfinished_earlier_export_is_replaced(
    exporter: MlflowExporter,
    exported: ReadBack,
    mlflow_tracking_uri: str,
    experiment: str,
) -> None:
    """An export that died half-way leaves a run that never finished. The next
    export must not take it for the run, and must not leave its traces beside
    the new copy."""
    run = record_run({NODEID: [make_round()]})
    client = MlflowClient(tracking_uri=mlflow_tracking_uri)
    experiment_id = client.create_experiment(experiment)
    # Through an export of another run, so that the run and its trace are what
    # the exporter writes. Retagged and set back to running, they are what an
    # export of `run` leaves when it stops before the end.
    other = record_run({NODEID: [make_round()]})
    left_run_id = exporter.export(other, source=RunSource()).platform_run_id
    (left_trace,) = client.search_traces(
        locations=[experiment_id],
        filter_string=f"tags.`evaltrack.run_id` = '{other.id}'",
    )
    client.set_trace_tag(left_trace.info.trace_id, "evaltrack.run_id", run.id)
    client.set_tag(left_run_id, "evaltrack.run_id", run.id)
    client.update_run(left_run_id, status="RUNNING")

    result = exporter.export(run, source=RunSource())

    assert result.created
    export = exported()
    assert export.run.info.run_id == result.platform_run_id != left_run_id
    assert export.run.info.status == "FINISHED"
    of_run = client.search_traces(
        locations=[experiment_id],
        filter_string=f"tags.`evaltrack.run_id` = '{run.id}'",
    )
    assert left_trace.info.trace_id not in {trace.info.trace_id for trace in of_run}
    assert len(of_run) == 1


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
