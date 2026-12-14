"""Shared by the tests that read an export back out of MLflow."""

from dataclasses import dataclass
from pathlib import Path

from mlflow import MlflowClient
from mlflow.entities import Expectation, Feedback, Run, Trace


@dataclass(frozen=True)
class ExportedRun:
    """One evaltrack run as an MLflow experiment holds it."""

    client: MlflowClient
    experiment_id: str
    run: Run

    @property
    def evaltrack_tags(self) -> dict[str, str]:
        """The tags the export wrote, without MLflow's own."""
        tags = self.run.data.tags
        return {key: tags[key] for key in tags if key.startswith("evaltrack.")}

    def read_artifact_names(self) -> list[str]:
        listed = self.client.list_artifacts(self.run.info.run_id, "evaltrack")
        return sorted(entry.path for entry in listed)

    def read_artifact(self, path: str, *, into: Path) -> bytes:
        local = self.client.download_artifacts(self.run.info.run_id, path, str(into))
        return Path(local).read_bytes()

    def read_traces(self) -> list[Trace]:
        """The traces linked to the run, in the order of their start times."""
        traces = self.client.search_traces(
            locations=[self.experiment_id],
            run_id=self.run.info.run_id,
            # The default page is 100, and one test exports more.
            max_results=500,
        )
        return sorted(traces, key=lambda trace: trace.info.timestamp_ms)


def read_runs(tracking_uri: str, experiment: str) -> list[Run]:
    """Every run the experiment holds, deleted ones left out."""
    client = MlflowClient(tracking_uri=tracking_uri)
    found = client.get_experiment_by_name(experiment)
    assert found is not None, f"MLflow holds no experiment named {experiment!r}"
    return list(client.search_runs([found.experiment_id]))


def read_export(tracking_uri: str, experiment: str) -> ExportedRun:
    """The one exported run the experiment holds."""
    runs = read_runs(tracking_uri, experiment)
    assert len(runs) == 1, "the experiment holds exactly one run"
    assert "mlflow.parentRunId" not in runs[0].data.tags
    return ExportedRun(
        client=MlflowClient(tracking_uri=tracking_uri),
        experiment_id=runs[0].info.experiment_id,
        run=runs[0],
    )


def read_trace_tags(trace: Trace) -> dict[str, str]:
    """The tags the export wrote on a trace, without MLflow's own."""
    tags = trace.info.tags
    return {key: tags[key] for key in tags if key.startswith("evaltrack.")}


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
