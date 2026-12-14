"""Shared by the tests that read an export back out of MLflow."""

from dataclasses import dataclass
from pathlib import Path

from mlflow import MlflowClient
from mlflow.entities import Expectation, Feedback, Run, Trace

PARENT_TAG = "mlflow.parentRunId"


@dataclass(frozen=True)
class ExportedRun:
    """One evaltrack run as an MLflow experiment holds it."""

    client: MlflowClient
    experiment_id: str
    parent: Run
    children: dict[str, Run]
    """The test runs, by run name."""

    def read_artifact_names(self) -> list[str]:
        listed = self.client.list_artifacts(self.parent.info.run_id, "evaltrack")
        return sorted(entry.path for entry in listed)

    def read_artifact(self, path: str, *, into: Path) -> bytes:
        local = self.client.download_artifacts(self.parent.info.run_id, path, str(into))
        return Path(local).read_bytes()

    def read_traces(self, test: str) -> list[Trace]:
        """The traces linked to a test's run, ordered by case and attempt."""
        traces = self.client.search_traces(
            locations=[self.experiment_id],
            run_id=self.children[test].info.run_id,
            # The default page is 100, and one test exports more.
            max_results=500,
        )
        return sorted(
            traces,
            key=lambda trace: (
                trace.info.tags["evaltrack.case_id"],
                int(trace.info.tags["evaltrack.attempt"]),
            ),
        )


def read_runs(tracking_uri: str, experiment: str) -> list[Run]:
    """Every run the experiment holds, deleted ones left out."""
    client = MlflowClient(tracking_uri=tracking_uri)
    found = client.get_experiment_by_name(experiment)
    assert found is not None, f"MLflow holds no experiment named {experiment!r}"
    return list(client.search_runs([found.experiment_id]))


def read_export(tracking_uri: str, experiment: str) -> ExportedRun:
    """The one exported run the experiment holds."""
    runs = read_runs(tracking_uri, experiment)
    parents = [run for run in runs if PARENT_TAG not in run.data.tags]
    assert len(parents) == 1, "the experiment holds exactly one exported run"
    children = [run for run in runs if PARENT_TAG in run.data.tags]
    assert all(
        child.data.tags[PARENT_TAG] == parents[0].info.run_id for child in children
    ), "every test run hangs under the exported run"
    return ExportedRun(
        client=MlflowClient(tracking_uri=tracking_uri),
        experiment_id=parents[0].info.experiment_id,
        parent=parents[0],
        children={child.info.run_name or "": child for child in children},
    )


def read_feedback(trace: Trace) -> dict[str, Feedback]:
    """A trace's feedback by name."""
    found = [a for a in trace.info.assessments if isinstance(a, Feedback)]
    by_name = {feedback.name: feedback for feedback in found}
    assert len(by_name) == len(found), "no two feedback entries share a name"
    return by_name


def read_expectations(trace: Trace) -> dict[str, object]:
    """A trace's expectation values by name."""
    return {
        a.name: a.value for a in trace.info.assessments if isinstance(a, Expectation)
    }
