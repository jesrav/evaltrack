# Writing an exporter

!!! warning "Experimental"

    The plugin API on this page can change in any release.

An exporter copies a recorded run to another platform. [`evaltrack export --to`] runs the exporter
you name. An exporter is a plugin: a Python package of its own that evaltrack finds when it is
installed. evaltrack ships none, so write one for the platform you use.

The evaltrack repository stays the source of truth. An exporter writes a copy and reads nothing
back.

## The parts

A plugin has three parts:

1. An exporter: an object with an `export` method, which writes one run to the platform and returns
   an `ExportResult`.
2. A factory: a function that makes the exporter from its settings.
3. An entry point in the group `evaltrack.exporters`, which names the factory.

The name of the entry point is the name a user gives to `--to`.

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


def create(settings: Mapping[str, str]) -> "MyPlatformExporter":
    # evaltrack passes the settings on unchecked, so the factory validates
    # them. The first check catches a mistyped name, as in `--set projct=evals`.
    unknown = sorted(set(settings) - {"project"})
    if unknown:
        raise ExportSettingsError(f"unknown setting {', '.join(unknown)}")
    if not settings.get("project"):
        raise ExportSettingsError("the setting project is missing")
    return MyPlatformExporter(settings["project"])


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
```

With the package installed, the command finds it:

```bash
evaltrack export --to myplatform --run-file run.json --set project=evals
```

## The factory

The factory takes the settings and returns the exporter. The settings are the plugin's table in
`pyproject.toml`, `[tool.evaltrack.export.<name>]`, with the command's `--set KEY=VALUE` pairs on
top. Every value is a string.

- Raise `ExportSettingsError` for a setting that is missing, unknown or not usable. The command then
  ends as a usage error, with exit code `2`. Refuse an unknown key, so that a misspelled one is not
  silently ignored.
- Don't take credentials as settings, because `pyproject.toml` is committed. Read them from the
  environment, or let the platform's SDK find them.
- Create nothing on the platform in the factory, such as a project. The command calls the factory
  before it looks up the run, so the run may turn out not to exist. Do all writing in `export`.

## The exporter

`export` gets the run and a `RunSource`, which holds what the run record does not: the ref that
named the run, that ref's PR number, and the run's HTML report as one string. Each of them can be
`None`.

- **The run id is the identity.** If the platform already holds the run, write nothing and return
  `created=False`. A user can then repeat an export safely.
- **Raise `ExportError` when the platform refuses.** The command prints the message and exits `1`.
  Let no exception type of the platform's SDK out.
- **Keep credentials out of every message,** and out of `url`. The command prints it.
- **Report what you changed.** If a value was cut or a name rewritten to fit the platform, say so in
  `warnings`. The command prints each one.

Read the run through `evaltrack`'s exported names. `dump_run_json` gives the run as the repository
stores it, where a value with no JSON form is already replaced by its `repr()`. `FAILING_OUTCOMES`
holds the test outcomes that fail a run. Write the plugin against `evaltrack` and
`evaltrack.exporters` only: the modules under them can change without notice.

## Testing a plugin

Test the exporter against the platform, or a fake of it, by exporting a run and reading the copy
back. To test it through the command, install the plugin in the test environment and call
`evaltrack export --to <name>`.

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

[`evaltrack export --to`]: ./cli.md#evaltrack-export
