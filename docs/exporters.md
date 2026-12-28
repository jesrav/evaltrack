# Writing an exporter

!!! warning "Experimental"

    The plugin API on this page can change in any release.

An exporter copies a recorded run to another platform.
[`evaltrack export --to <myexporter>`][export] runs the exporter with the name `myexporter`. An
exporter is a plugin: a Python package that evaltrack finds when it is installed. evaltrack does not
ship any exporters, so you need to write one for the platform you use.

## The parts

A plugin has three parts:

1. An exporter: an object with an `export` method, which writes one run to the platform and returns
   an `ExportResult`.
2. A factory: a function that makes the exporter from its settings (set in `pyproject.toml` or
   passed with `--set`).
3. An entry point in the group `evaltrack.exporters`, which names the factory. Its name is what a
   user gives to `--to`.

In the example below, `myplatform_sdk` and the calls are made up. You should replace the pseudo code
with your platform's SDK.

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

    def export(self, run: RunRecord, source: RunSource) -> ExportResult:
        try:
            client = myplatform_sdk.Client()  # reads its key from the environment
            if client.find(self._project, run.id) is not None:
                return ExportResult(platform_run_id=run.id, created=False)
            for nodeid, test in run.tests.items():
                for case_id, case in test.cases.items():
                    for attempt in case.attempts:
                        client.write(self._project, run.id, nodeid, case_id, attempt)
            if source.ref is not None:
                client.tag(self._project, run.id, "ref", source.ref)
        except myplatform_sdk.Error as exc:
            raise ExportError(f"myplatform export failed: {exc}") from None
        return ExportResult(platform_run_id=run.id, created=True)


def create(settings: Mapping[str, str]) -> MyPlatformExporter:
    # evaltrack passes the settings unchecked, so the factory should validate them.
    unknown = sorted(set(settings) - {"project"})
    if unknown:
        raise ExportSettingsError(f"unknown setting {', '.join(unknown)}")
    if not settings.get("project"):
        raise ExportSettingsError("the setting project is missing")
    return MyPlatformExporter(settings["project"])
```

With the package installed, you can run:

```bash
evaltrack export --to myplatform --run-file run.json --set project=evals
```

## The exporter

`export` gets the run and a `RunSource`, which contains the ref that named the run and that ref's PR
number. Each can be `None`.

- If the platform already has the exported run, don't write anything and return `created=False`. An
  export is then safe to repeat.
- Raise `ExportError` when the operation is refused by the platform. The command prints the message
  and exits `1`.
- Wrap what the platform's SDK raises in `ExportError`. The command reports any other exception as a
  bug in the plugin: it prints the traceback and exits `1`. This also applies to the factory.
- Keep credentials out of every message and out of `url`. The command prints both.
- If you cut or renamed a value to fit the platform, say so in `warnings`.

Import only from `evaltrack` and `evaltrack.exporters`. The modules under them can change without
notice.

## The factory

A user sets the settings in `pyproject.toml`, under `[tool.evaltrack.export.<name>]`, or on the
command line with `--set KEY=VALUE`. The command line wins. Every value is a string.

- Raise `ExportSettingsError` for a missing, unknown or invalid setting. The command exits `2`.
- Don't take credentials as settings, because `pyproject.toml` is committed. Read them from the
  environment, or let the platform's SDK find them.
- Don't write to the platform in the factory. Do that in `export`.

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

[export]: ./cli.md#evaltrack-export
[reading runs from python]: ./repositories.md#reading-runs-from-python
