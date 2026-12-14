# Exporting to MLflow

!!! warning "Experimental"

    The command, and the tags and names it writes to MLflow, can change in any release.

> Requires the `[mlflow]` extra: `uv add "evaltrack[mlflow]"`.

`evaltrack export --to mlflow` copies a recorded run into an MLflow experiment, in MLflow's GenAI
evaluation format. Use it to look at a run in MLflow, next to the rest of your team's work there.

The evaltrack repository stays the source of truth. MLflow gets a copy. The refs, the `baseline` and
the history over the mainline exist only in the repository, and evaltrack reads nothing back from
MLflow.

!!! note "The copy includes your data"

    The export copies the inputs, the expected output and every output of each case to the tracking
    server. Do not export a run to a server that must not hold that data.

## Try it with a local MLflow

A sqlite file is enough. It needs no server.

```bash
uv add "evaltrack[mlflow]" sqlalchemy alembic

pytest --evaltrack-run-file run.json
evaltrack export --to mlflow --run-file run.json \
    --tracking-uri sqlite:///mlflow.db --experiment evals/my-project
```

The command prints one line that names the experiment and the MLflow run. With a sqlite file, MLflow
writes the artifacts to `./mlruns`. To look at the result, install `mlflow` and run
`mlflow ui --backend-store-uri sqlite:///mlflow.db`.

To write to a tracking server, pass its URL as `--tracking-uri`, or set `MLFLOW_TRACKING_URI`.
MLflow reads the credentials from its own environment variables.

A run can also come from a repository, by its id or by a ref:

```bash
evaltrack export --to mlflow --ref pr/482 --remote --experiment evals/my-project
```

## What it writes

| evaltrack          | MLflow                                                                        |
| ------------------ | ----------------------------------------------------------------------------- |
| The run            | A run named after the run id, with the commit, the labels and the ref as tags |
| A test             | A child run named after the test function, with the test's metrics            |
| An attempt         | A trace linked to the test's run, with the case's inputs and the output       |
| A result           | Feedback on the trace, with the reason as its rationale                       |
| An expected output | An `expected_output` expectation on the trace                                 |

The run file is stored on the parent run as the artifact `evaltrack/run.json`. The run's
[HTML report](./cli.md#evaltrack-report) is stored beside it as `evaltrack/report.html`, unless you
pass `--no-report`.

Every tag starts with `evaltrack.`. The parent run has `evaltrack.run_id`, and each test's run has
`evaltrack.nodeid`, `evaltrack.outcome` and the marker's settings.

A trace here is a container for the results of one attempt. It is not a trace of your application. A
case with three attempts has three traces, numbered by the `evaltrack.attempt` tag. This includes
the failed attempt of a case that passed on a [flake rerun](./flakiness.md).

Feedback on a trace:

- Each result, under its own name, with the evaluator as the source.
- `<name>.passed` for a score that has a bar, which says whether the score reached it.
- `evaltrack.attempt_passed`, the verdict on the attempt.
- An evaluator that raised, as feedback with an error and no value, so that it stays out of MLflow's
  averages. A task that raised sets the status of the trace to error.

Metrics on a test's run: `cases`, `cases_passed`, `case_pass_rate`, `attempts`, `attempts_passed`,
`attempt_pass_rate`, and `<name>/mean` for each result. evaltrack calculates them from the run. A
boolean result counts as 0 or 1.

## Exporting a run again

The run id is the run's identity in MLflow. If the experiment already holds the run, the command
writes nothing and says so. If an earlier export stopped before the end, the next export deletes
what it left and writes the run again.

---

**Related:** [CLI](./cli.md#evaltrack-export) · [Stored outputs](./outputs.md) ·
[Repositories and storage](./repositories.md)
