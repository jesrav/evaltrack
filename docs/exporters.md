# Writing an exporter

!!! warning "Experimental"

    The plugin API on this page can change in any release.

An exporter copies a recorded run to another platform. [`evaltrack export --to <exporter>`] runs the
exporter with that name. An exporter is a plugin: a Python package that evaltrack finds when it is
installed. evaltrack does not ship any, so you need to write one for the platform you use.

## The parts

A plugin has three parts:

1. An exporter: an object with an `export` method, which writes one run to the platform and returns
   an `ExportResult`.
2. A factory: a function that makes the exporter from its settings (set in `pyproject.toml` or
   passed with `--set`).
3. An entry point in the group `evaltrack.exporters`, which names the factory. Its name is what a
   user gives to `--to`.

In the example, `myplatform_sdk` and the calls are made up. You should replace the pseudo code with
your platform's SDK.

```toml
# pyproject.toml of the plugin package
[project]
name = "evaltrack-myplatform"
dependencies = ["evaltrack", "myplatform-sdk"]

[project.entry-points."evaltrack.exporters"]
myplatform = "evaltrack_myplatform:create"
```

```python
# evaltrack_myplatform/__init__.py
from collections.abc import Mapping

import myplatform_sdk

from evaltrack import RunRecord
from evaltrack.exporters import (
    ExportError,
    ExportResult,
    ExportSettingsError,
    RunSource,
)


class MyPlatformExporter:
    def __init__(self, project: str) -> None:
        self._project = project

    def export(self, run: RunRecord, *, source: RunSource) -> ExportResult:
        try:
            client = myplatform_sdk.Client()  # reads its key from the environment
            if client.find(self._project, run.id) is not None:
                return ExportResult(platform_run_id=run.id, created=False)
            attempts = 0
            for nodeid, test in run.tests.items():
                for case_id, case in test.cases.items():
                    for attempt in case.attempts:
                        client.write(self._project, run.id, nodeid, case_id, attempt)
                        attempts += 1
        except myplatform_sdk.Error as exc:
            raise ExportError(f"myplatform export failed: {exc}") from None
        return ExportResult(
            platform_run_id=run.id,
            created=True,
            attempts=attempts,
        )


def create(settings: Mapping[str, str]) -> MyPlatformExporter:
    # evaltrack passes the settings unchecked, so the factory should validate them.
    unknown = sorted(set(settings) - {"project"})
    if unknown:
        raise ExportSettingsError(f"unknown setting {', '.join(unknown)}")
    if not settings.get("project"):
        raise ExportSettingsError("the setting project is missing")
    return MyPlatformExporter(settings["project"])
```

With the package installed, the command finds it:

```bash
evaltrack export --to myplatform --run-file run.json --set project=evals
```

## The factory

The settings are the plugin's table in `pyproject.toml`, `[tool.evaltrack.export.<name>]`, with the
command's `--set KEY=VALUE` pairs on top. Every value is a string.

- Raise `ExportSettingsError` for a missing, unknown or invalid setting. The command exits `2`.
- Don't take credentials as settings, because `pyproject.toml` is committed. Read them from the
  environment, or let the platform's SDK find them.
- Don't write to the platform in the factory. Do that in `export`.

## The exporter

`export` gets the run and a `RunSource`, which contains things that the run does not: the ref that
named the run, that ref's PR number, and the run's HTML report as one string. Each can be `None`.

- If the platform already holds the run, write nothing and return `created=False`. An export is then
  safe to repeat.
- Raise `ExportError` when the platform refuses. Don't use the platform SDK's exceptions. The
  command prints the message and exits `1`.
- Keep credentials out of every message and out of `url`. The command prints both.
- If you cut or renamed a value to fit the platform, say so in `warnings`.

Import only from `evaltrack` and `evaltrack.exporters`. The modules under them can change without
notice.

## Reference

::: evaltrack.exporters.protocol.ExporterFactory

::: evaltrack.exporters.protocol.Exporter

::: evaltrack.exporters.protocol.RunSource

::: evaltrack.exporters.protocol.ExportResult

::: evaltrack.exporters.protocol.ExportError

::: evaltrack.exporters.protocol.ExportSettingsError

::: evaltrack.exporters.protocol.ExporterUnavailableError

---

**Related:** [CLI](./cli.md#evaltrack-export) · [Reading runs from Python]

[`evaltrack export --to <exporter>`]: ./cli.md#evaltrack-export
